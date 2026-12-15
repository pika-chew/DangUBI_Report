"""날짜 기준. 하루는 KST 00:00~24:00이다(daily-pipeline의 targetDate와 같다).

DB 업무 테이블 시각은 UTC(TIMESTAMP, 시간대 없음)이고, Spring Batch 메타 테이블(batch_*) 시각은 KST(시간대 없음)다.
"""

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
WEEKDAYS = "월화수목금토일"


def default_target(now: datetime) -> date:
    """리포트 대상 날짜: 실행 시각(KST) 기준 어제."""
    return now.astimezone(KST).date() - timedelta(days=1)


def day_window(day: date) -> tuple[datetime, datetime]:
    """그날 KST 00:00부터 다음 날 00:00까지(끝은 포함하지 않음). 시간대가 붙은 값이다."""
    start = datetime.combine(day, time(), KST)
    return start, start + timedelta(days=1)


def utc_naive(value: datetime) -> datetime:
    """업무 테이블과 비교할 값: UTC로 바꾸고 시간대를 뗀다."""
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def from_batch(value: datetime | None) -> datetime | None:
    """batch_* 테이블의 KST(시간대 없음) 시각에 KST를 붙인다."""
    if value is None:
        return None
    return value.replace(tzinfo=KST) if value.tzinfo is None else value.astimezone(KST)


def label(day: date) -> str:
    """12/14(일)"""
    return f"{day:%m/%d}({WEEKDAYS[day.weekday()]})"


def short(day: date) -> str:
    """12/14"""
    return f"{day:%m/%d}"
