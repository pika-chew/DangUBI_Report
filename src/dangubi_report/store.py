"""report 스키마. 리포트가 쓰는 곳은 여기뿐이다.

- daily_report_run: 날짜별 발송 기록. 같은 날짜를 두 번 보내지 않게 한다.
- microtrip_gap_snapshot: 리포트를 보낼 때의 유실 trip 목록. trip_microtrip_check는 재검사 때 행을 덮어써서
  "어제는 유실이었다"는 사실이 남지 않으므로, 다음 날 해결 여부를 보려면 여기에 남겨야 한다.
"""

from datetime import date, datetime

import psycopg

from .model import GapTrip

RETENTION_DAYS = 90

# report 스키마는 관리자가 README "필요한 권한"의 SQL(CREATE SCHEMA ... AUTHORIZATION ubi_report)로 만든다.
# 여기서 CREATE SCHEMA IF NOT EXISTS를 쓰면 스키마가 이미 있어도 DB의 CREATE 권한을 먼저 검사해 실패한다.
DDL = """
CREATE TABLE IF NOT EXISTS report.daily_report_run (
    report_date  DATE         PRIMARY KEY,
    sent_at      TIMESTAMPTZ  NOT NULL,
    slack_ref    TEXT         NULL  -- 파일 ID(F…), 업로드 실패 시 메시지 ts
);

CREATE TABLE IF NOT EXISTS report.microtrip_gap_snapshot (
    report_date  DATE         NOT NULL,
    trip_id      BIGINT       NOT NULL,
    status       VARCHAR(16)  NOT NULL,
    gap_count    INT          NOT NULL,
    max_gap_ms   BIGINT       NOT NULL,
    PRIMARY KEY (report_date, trip_id)
);
"""


def ensure_schema(conn: psycopg.Connection) -> None:
    conn.execute(DDL)


def already_sent(conn: psycopg.Connection, day: date) -> bool:
    return conn.execute(
        "SELECT EXISTS (SELECT 1 FROM report.daily_report_run WHERE report_date = %s)", (day,)
    ).fetchone()[0]


def record(
    conn: psycopg.Connection, day: date, sent_at: datetime, slack_ref: str | None, gap_trips: list[GapTrip] | None
) -> None:
    """발송 기록과 유실 trip 목록을 한 트랜잭션으로 남긴다. 같은 날짜를 다시 보내면 덮어쓴다.

    gap_trips가 None이면(검사 결과를 못 읽음) 목록은 건드리지 않는다.
    """
    with conn.transaction():
        conn.execute(
            """
            INSERT INTO report.daily_report_run (report_date, sent_at, slack_ref) VALUES (%s, %s, %s)
            ON CONFLICT (report_date) DO UPDATE SET sent_at = EXCLUDED.sent_at, slack_ref = EXCLUDED.slack_ref
            """,
            (day, sent_at, slack_ref),
        )
        if gap_trips is not None:
            conn.execute("DELETE FROM report.microtrip_gap_snapshot WHERE report_date = %s", (day,))
            with conn.cursor() as cur:
                cur.executemany(
                    """
                    INSERT INTO report.microtrip_gap_snapshot (report_date, trip_id, status, gap_count, max_gap_ms)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    [(day, t.trip_id, t.status, t.gap_count, t.max_gap_ms) for t in gap_trips],
                )
        conn.execute(
            "DELETE FROM report.microtrip_gap_snapshot WHERE report_date < %s - %s::int", (day, RETENTION_DAYS)
        )
        conn.execute("DELETE FROM report.daily_report_run WHERE report_date < %s - %s::int", (day, RETENTION_DAYS))
