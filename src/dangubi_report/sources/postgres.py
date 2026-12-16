"""PostgreSQL 조회. 업무 테이블과 Spring Batch 메타 테이블은 읽기만 한다.

스키마 정본: DangUBI_CronJob src/main/resources/db/trip-schema-postgresql.sql
"""

from datetime import date, datetime, timedelta, timezone

import psycopg

from ..dates import from_batch, utc_naive
from ..model import GapTrip, Microtrip, Pipeline, Run, Score, Step, Vehicles

DAILY_JOB = "dailyJob"

# 리포트에 보여주는 단계와 실제 Step 이름. reconcile 뒤 복사 대기 Step과 점수의 두 Step은 하나로 묶는다.
STEP_GROUPS: list[tuple[str, list[str]]] = [
    ("reconcile", ["reconcileStep", "dailyRequeueWaitStep"]),
    ("ingest", ["ingestFileStep"]),
    ("microtrip-check", ["microtripCheckStep"]),
    ("score", ["scoreMetricStep", "scoreReportStep"]),
    ("purge", ["microtripPurgeStep"]),
]

# Spring Batch 상태 중 묶을 때 우선해서 보여줄 순서(앞일수록 나쁨)
_STATUS_ORDER = ["FAILED", "STARTED", "STARTING", "STOPPING", "STOPPED", "UNKNOWN", "ABANDONED", "COMPLETED"]


def connect(dsn: str, user: str, password: str) -> psycopg.Connection:
    # 리포트 조회가 DB에 부담을 주지 않도록 문장마다 5분 제한을 둔다.
    return psycopg.connect(
        dsn,
        user=user,
        password=password,
        autocommit=True,
        options="-c statement_timeout=300000 -c TimeZone=UTC",
        application_name="dangubi-report",
    )


def _executions(conn: psycopg.Connection, day: date) -> list[tuple]:
    """그 날짜(targetDate)로 실행된 dailyJob 실행 기록. run 파라미터 때문에 실행마다 인스턴스가 다르다."""
    return conn.execute(
        """
        SELECT e.job_execution_id, e.status, e.start_time, e.end_time
        FROM batch_job_execution e
        JOIN batch_job_instance i ON i.job_instance_id = e.job_instance_id
        JOIN batch_job_execution_params p ON p.job_execution_id = e.job_execution_id
        WHERE i.job_name = %s
          AND p.parameter_name = 'targetDate'
          AND left(p.parameter_value, 10) = %s
        ORDER BY e.job_execution_id
        """,
        (DAILY_JOB, day.isoformat()),
    ).fetchall()


def _steps(conn: psycopg.Connection, execution_ids: list[int]) -> dict[str, tuple]:
    """Step 이름별 가장 최근 실행. 실패 후 같은 날짜로 다시 띄우면 실패한 Step부터 새 실행에 기록된다."""
    rows = conn.execute(
        """
        SELECT DISTINCT ON (step_name) step_name, status, start_time, end_time
        FROM batch_step_execution
        WHERE job_execution_id = ANY(%s)
        ORDER BY step_name, step_execution_id DESC
        """,
        (execution_ids,),
    ).fetchall()
    return {r[0]: r for r in rows}


def _group(name: str, step_names: list[str], raw: dict[str, tuple]) -> Step:
    found = [raw[n] for n in step_names if n in raw]
    if not found:
        return Step(name=name, status="NOT_RUN")
    status = min((r[1] for r in found), key=lambda s: _STATUS_ORDER.index(s) if s in _STATUS_ORDER else 0)
    starts = [from_batch(r[2]) for r in found if r[2] is not None]
    ends = [from_batch(r[3]) for r in found if r[3] is not None]
    done = len(ends) == len(found)
    return Step(
        name=name, status=status, started=min(starts) if starts else None, ended=max(ends) if ends and done else None
    )


def pipeline(conn: psycopg.Connection, day: date, history_days: int = 7) -> Pipeline:
    executions = _executions(conn, day)
    if not executions:
        result = Pipeline(status="NOT_RUN")
    else:
        last = executions[-1]
        raw = _steps(conn, [e[0] for e in executions])
        steps = [_group(name, names, raw) for name, names in STEP_GROUPS]
        started = from_batch(executions[0][2])
        runs = [Run(status=e[1], started=from_batch(e[2]), ended=from_batch(e[3])) for e in executions]
        result = Pipeline(status=last[1], started=started, ended=from_batch(last[3]), steps=steps, runs=runs)

    for offset in range(history_days - 1, -1, -1):
        d = day - timedelta(days=offset)
        rows = executions if d == day else _executions(conn, d)
        if not rows:
            result.history[d] = {name: None for name, _ in STEP_GROUPS}
            continue
        raw = _steps(conn, [e[0] for e in rows])
        result.history[d] = {name: _group(name, names, raw).seconds for name, names in STEP_GROUPS}
    return result


def _step_window(conn: psycopg.Connection, day: date, step_name: str) -> tuple[datetime, datetime] | None:
    """그 날짜 dailyJob에서 Step이 마지막으로 완료된 실행 구간(UTC, 시간대 없음). 업무 테이블과 비교할 때 쓴다."""
    executions = _executions(conn, day)
    if not executions:
        return None
    row = conn.execute(
        """
        SELECT start_time, end_time
        FROM batch_step_execution
        WHERE job_execution_id = ANY(%s) AND step_name = %s AND status = 'COMPLETED'
        ORDER BY step_execution_id DESC
        LIMIT 1
        """,
        ([e[0] for e in executions], step_name),
    ).fetchone()
    if row is None or row[1] is None:
        return None
    # 경계에서 밀리초가 잘리는 경우를 위해 앞뒤 1초 여유를 둔다(Grafana microtrip 알람과 같은 기준)
    return (utc_naive(from_batch(row[0])) - timedelta(seconds=1), utc_naive(from_batch(row[1])) + timedelta(seconds=1))


# 아직 끝나지 않은 Spring Batch 상태
RUNNING = ("STARTING", "STARTED", "STOPPING")


def pipeline_finished(conn: psycopg.Connection, day: date) -> bool:
    """그 날짜 dailyJob의 마지막 실행이 끝났는지(성공·실패 상관없음). 실행 기록이 없으면 False."""
    executions = _executions(conn, day)
    return bool(executions) and executions[-1][1] not in RUNNING


def _step_windows(conn: psycopg.Connection, day: date, step_name: str) -> list[tuple[datetime, datetime]]:
    """그 날짜 dailyJob에서 Step이 돈 구간들(UTC, 시간대 없음). 끝난 실행은 상태와 상관없이 모두 넣는다.

    실패 뒤 같은 날짜로 다시 띄우면 Step이 다시 돌아 실행이 여러 개가 된다. 적재·점수는 chunk마다 커밋되므로
    구간마다 센 값을 더해야 그 날짜에 한 일 전체가 된다(마지막 실행만 보면 이미 처리한 뒤라 0건일 수 있다).
    """
    executions = _executions(conn, day)
    if not executions:
        return []
    rows = conn.execute(
        """
        SELECT start_time, end_time
        FROM batch_step_execution
        WHERE job_execution_id = ANY(%s) AND step_name = %s AND end_time IS NOT NULL
        ORDER BY step_execution_id
        """,
        ([e[0] for e in executions], step_name),
    ).fetchall()
    return [
        (utc_naive(from_batch(a)) - timedelta(seconds=1), utc_naive(from_batch(b)) + timedelta(seconds=1))
        for a, b in rows
    ]


def db_throughput(conn: psycopg.Connection, day: date) -> tuple[int | None, int | None]:
    """그 날짜 파일을 적재한 단계가 DB에 새로 넣은 microtrip 행 수와 trip 요약(ty=3) 수. 적재 전이면 (None, None).

    단말기 시각(collected_at, received_at)으로 하루를 자르지 않는다. 시뮬레이터 시각이 실제와 달라
    그날 받은 레코드가 단말기 시각으로는 앞뒤 날짜에 찍힌다. 적재 시각으로 세면 위 단계(CloudWatch, 받은 날 기준)와
    기준이 같아지고, 차이는 중복으로 건너뛴 레코드만 남는다.
    trip 요약은 행을 새로 넣지 않고 갱신하므로, 그 구간에 적재된(last_ingested_at) trip 중 요약을 받은 것을 센다.
    """
    windows = _step_windows(conn, day, "ingestFileStep")
    if not windows:
        return None, None
    microtrips = summaries = 0
    for start, end in windows:
        microtrips += conn.execute(
            "SELECT count(*) FROM trip_microtrip WHERE created_at >= %s AND created_at < %s", (start, end)
        ).fetchone()[0]
        summaries += conn.execute(
            "SELECT count(*) FROM trip WHERE trip_received_at IS NOT NULL"
            " AND last_ingested_at >= %s AND last_ingested_at < %s",
            (start, end),
        ).fetchone()[0]
    return microtrips, summaries


def _in_windows(column: str, windows: list[tuple[datetime, datetime]]) -> tuple[str, list[datetime]]:
    """column이 구간들 중 하나에 들어가는 조건. 실행이 여러 번이면 같은 행을 두 번 세지 않게 OR로 묶는다."""
    sql = " OR ".join(f"({column} BETWEEN %s AND %s)" for _ in windows)
    return f"({sql})", [v for window in windows for v in window]


def vehicles(conn: psycopg.Connection, day: date) -> Vehicles:
    """그 날짜 파일을 적재한 단계가 새 데이터를 넣은 trip과 그 차량 수.

    단말기 시각(first/last_collected_at)으로 하루를 자르지 않는다. 시뮬레이터 시각이 실제와 달라
    그날 받은 trip이 앞뒤 날짜로 갈린다. 적재 단계가 돈 동안 last_ingested_at이 찍힌 trip을 센다.
    리포트는 적재 직후에 만들므로 이 값이 다음 날 적재로 덮이기 전이다(지난 날짜를 다시 만들면 적게 나올 수 있다).
    """
    windows = _step_windows(conn, day, "ingestFileStep")
    if not windows:
        return Vehicles(error="그 날짜 적재 단계 기록이 없습니다")
    where, params = _in_windows("last_ingested_at", windows)
    row = conn.execute(f"SELECT count(DISTINCT vehicle_id), count(*) FROM trip WHERE {where}", params).fetchone()
    return Vehicles(vehicles=row[0], trips=row[1])


def _utc(value: datetime | None) -> datetime | None:
    """업무 테이블의 UTC(시간대 없음) 시각에 UTC를 붙인다."""
    return None if value is None else value.replace(tzinfo=timezone.utc)


def _gap_trips(rows) -> list[GapTrip]:
    """행 앞 8칸: trip_id, vehicle_id, tid, status, gap_count, max_gap_ms, first_collected_at, last_collected_at."""
    return [
        GapTrip(
            trip_id=r[0],
            vehicle_id=r[1],
            tid=r[2],
            status=r[3],
            gap_count=r[4],
            max_gap_ms=r[5] or 0,
            started=_utc(r[6]),
            ended=_utc(r[7]),
        )
        for r in rows
    ]


def microtrip(conn: psycopg.Connection, day: date, previous_day: date) -> Microtrip:
    """그 날짜 dailyJob의 microtrip 검사 결과(Grafana microtrip 알람과 같은 범위)와 전날 유실 trip의 지금 상태."""
    result = Microtrip()
    window = _step_window(conn, day, "microtripCheckStep")
    if window is None:
        result.error = "microtrip 검사가 완료되지 않았습니다"
    else:
        row = conn.execute(
            """
            SELECT count(*), count(*) FILTER (WHERE status = 'UNVERIFIABLE')
            FROM trip_microtrip_check
            WHERE checked_at BETWEEN %s AND %s
            """,
            window,
        ).fetchone()
        result.checked, result.unverifiable = row
        result.gap_trips = _gap_trips(
            conn.execute(
                """
            SELECT c.trip_id, t.vehicle_id, t.tid, c.status, c.gap_count, c.max_gap_ms,
                   t.first_collected_at, t.last_collected_at
            FROM trip_microtrip_check c
            JOIN trip t ON t.id = c.trip_id
            WHERE c.checked_at BETWEEN %s AND %s AND c.gap_count > 0
            ORDER BY c.max_gap_ms DESC, c.trip_id
            """,
                window,
            ).fetchall()
        )

    if _has_run(conn, previous_day):
        result.previous_date = previous_day
        rows = conn.execute(
            """
            SELECT s.trip_id, t.vehicle_id, t.tid, s.status, s.gap_count, s.max_gap_ms,
                   t.first_collected_at, t.last_collected_at, c.gap_count, c.status
            FROM report.microtrip_gap_snapshot s
            JOIN trip t ON t.id = s.trip_id
            LEFT JOIN trip_microtrip_check c ON c.trip_id = s.trip_id
            WHERE s.report_date = %s
            ORDER BY s.max_gap_ms DESC, s.trip_id
            """,
            (previous_day,),
        ).fetchall()
        result.previous = []
        for r in rows:
            trip = _gap_trips([r])[0]
            trip.now_gap_count, trip.now_status = r[8], r[9]
            result.previous.append(trip)
    return result


def _has_run(conn: psycopg.Connection, day: date) -> bool:
    """그 날짜 리포트를 보낸 기록이 있는지(유실 trip 목록을 남겼는지). 첫 실행 전이라 테이블이 없으면 False."""
    if conn.execute("SELECT to_regclass('report.daily_report_run')").fetchone()[0] is None:
        return False
    return conn.execute(
        "SELECT EXISTS (SELECT 1 FROM report.daily_report_run WHERE report_date = %s)", (day,)
    ).fetchone()[0]


def score(conn: psycopg.Connection, day: date) -> Score:
    result = Score()
    windows = _step_windows(conn, day, "scoreMetricStep")
    if windows:
        result.scored_trips = sum(
            conn.execute(
                "SELECT count(*) FROM trip_score_metric WHERE created_at BETWEEN %s AND %s", window
            ).fetchone()[0]
            for window in windows
        )
    # 대기 초과 기준은 마지막으로 끝난 점수 단계 시작 시각
    window = _step_window(conn, day, "scoreMetricStep")
    # report_date는 배치를 돌린 날(대상 날짜 다음 날)이라 쓰지 않는다. 그 날짜 scoreReportStep이 돈 동안 만든 리포트를 센다
    report_windows = _step_windows(conn, day, "scoreReportStep")
    if report_windows:
        where, params = _in_windows("created_at", report_windows)
        result.reported_vehicles = conn.execute(
            f"SELECT count(DISTINCT vehicle_id) FROM vehicle_score_report WHERE {where}", params
        ).fetchone()[0]
    # 종료됐지만 아직 점수가 없는 trip
    waiting = """
        SELECT count(*) FROM trip t
        WHERE t.status = 'COMPLETED'
          AND NOT EXISTS (SELECT 1 FROM trip_score_metric m WHERE m.trip_id = t.id)
    """
    result.waiting_trips = conn.execute(waiting).fetchone()[0]
    # 그중 점수 단계가 시작할 때 이미 마지막 적재 후 settle-delay(24시간)가 지나 있던 trip.
    # 점수 단계는 "시작 시각 - 24시간" 이전에 적재된 trip을 모두 매기므로(CronJob ScoreTripReader), 여기 남으면 빠진 것이다.
    if window is not None:
        result.overdue_trips = conn.execute(
            waiting + " AND t.last_ingested_at <= %s", (window[0] - timedelta(hours=24),)
        ).fetchone()[0]
    if window is None:
        result.error = "점수 계산이 완료되지 않았습니다"
    return result
