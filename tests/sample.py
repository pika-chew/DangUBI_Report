"""테스트와 로컬 미리보기용 예시 리포트. 숫자는 예시다."""

from datetime import date, datetime, timedelta

from dangubi_report.dates import KST
from dangubi_report.model import Disk, GapTrip, Microtrip, Pipeline, Report, Score, Step, Throughput, Vehicles

DAY = date(2026, 12, 14)


def _at(h: int, m: int, s: int = 0) -> datetime:
    return datetime(2026, 12, 15, h, m, s, tzinfo=KST)


def report(**overrides) -> Report:
    steps = [
        Step("reconcile", "COMPLETED", _at(3, 0, 1), _at(3, 0, 43)),
        Step("ingest", "COMPLETED", _at(3, 0, 43), _at(3, 7, 58)),
        Step("microtrip-check", "COMPLETED", _at(3, 7, 58), _at(3, 9, 1)),
        Step("score", "COMPLETED", _at(3, 9, 1), _at(3, 10, 41)),
        Step("purge", "COMPLETED", _at(3, 10, 41), _at(3, 11, 2)),
    ]
    history = {
        DAY - timedelta(days=i): {
            "reconcile": 40 + i,
            "ingest": 430 + 7 * i,
            "microtrip-check": 60 + i,
            "score": 95 + i,
            "purge": 20,
        }
        for i in range(7)
    }
    gaps = [
        GapTrip(
            trip_id=880112,
            vehicle_id="SIM-0042",
            tid=17,
            gap_count=1,
            max_gap_ms=8000,
            status="MISMATCHED",
            started=datetime(2026, 12, 14, 12, 23, tzinfo=KST),
            ended=datetime(2026, 12, 14, 12, 59, tzinfo=KST),
        ),
        GapTrip(
            trip_id=880356,
            vehicle_id="SIM-0711",
            tid=9,
            gap_count=2,
            max_gap_ms=6000,
            status="MISMATCHED",
            started=datetime(2026, 12, 14, 12, 50, tzinfo=KST),
            ended=datetime(2026, 12, 14, 12, 59, tzinfo=KST),
        ),
    ]
    previous = [
        GapTrip(
            trip_id=870001,
            vehicle_id="SIM-0003",
            tid=4,
            gap_count=1,
            max_gap_ms=5000,
            status="MISMATCHED",
            started=datetime(2026, 12, 13, 8, 10, tzinfo=KST),
            ended=datetime(2026, 12, 13, 8, 42, 30, tzinfo=KST),
            now_gap_count=0,
            now_status="VERIFIED",
        ),
        GapTrip(
            trip_id=870044,
            vehicle_id="SIM-0120",
            tid=11,
            gap_count=3,
            max_gap_ms=12000,
            status="MISMATCHED",
            started=datetime(2026, 12, 12, 23, 51, tzinfo=KST),
            ended=datetime(2026, 12, 13, 0, 24, tzinfo=KST),
            now_gap_count=3,
            now_status="MISMATCHED",
        ),
    ]
    values = dict(
        day=DAY,
        generated_at=_at(9, 0, 4),
        pipeline=Pipeline(status="COMPLETED", started=_at(3, 0, 1), ended=_at(3, 11, 2), steps=steps, history=history),
        throughput=Throughput(
            iot_received=9_812_340,
            lambda_invoked=9_812_340,
            firehose_incoming=9_812_301,
            firehose_to_s3=9_812_301,
            db_microtrips=9_799_580,
            db_trip_summaries=12_370,
            s3_files=1_440,
            sqs_sent=1_440,
            swift_files=1_440,
        ),
        vehicles=Vehicles(vehicles=1_000, trips=12_370),
        microtrip=Microtrip(
            checked=12_370, gap_trips=gaps, unverifiable=3, previous_date=DAY - timedelta(days=1), previous=previous
        ),
        score=Score(scored_trips=12_301, reported_vehicles=998, waiting_trips=69, overdue_trips=0),
        disk=Disk(
            data_pct=78.2,
            data_pct_prev=77.1,
            wal_pct=31.6,
            history=[(date(2026, 12, 9) + timedelta(days=i), 72.0 + i) for i in range(7)],
        ),
    )
    values.update(overrides)
    return Report(**values)
