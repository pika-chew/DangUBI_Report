"""HTML 첨부 파일. 템플릿(templates/report.html.j2)에 값을 채운다. 외부 리소스 없이 파일 하나로 열린다.

차트 좌표·막대 길이·눈금·기준선 위치는 모두 여기서 리포트 값으로 계산한다.
"""

import math
from datetime import timedelta
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from . import text
from .dates import KST, label, short
from .model import Disk, Report
from .sources.postgres import STEP_GROUPS

_ENV = Environment(
    loader=FileSystemLoader(Path(__file__).parent / "templates"),
    autoescape=select_autoescape(["html", "j2"]),
    trim_blocks=True,
    lstrip_blocks=True,
)

# 상태 글자 → 색
_BADGE = {
    "COMPLETED": "ok",
    "VERIFIED": "ok",
    "해결": "ok",
    "FAILED": "bad",
    "STOPPED": "bad",
    # 주의 원인은 주황. 빨강은 장애(배치 실패·중지)에만 쓴다
    "MISMATCHED": "warn",
    "미해결": "warn",
    "STARTED": "warn",
    "STARTING": "warn",
    "ABANDONED": "warn",
    "UNVERIFIABLE": "warn",
}


def _badge(status: str | None) -> str:
    return _BADGE.get(status or "", "mute")


def _total(row: dict[str, float | None] | None) -> float | None:
    values = [v for v in (row or {}).values() if v is not None]
    return sum(values) if values else None


def filename(report: Report) -> str:
    return f"dangubi-data-pipeline-report-{report.day.isoformat()}.html"


def _flow(items: list[tuple[str, int | None]], expected_last: bool = False) -> list[dict]:
    """스텝 카드. 두 번째부터 이전 단계 대비 증감 배지를 단다(줄면 주황).

    expected_last면 마지막 단계의 감소는 예상된 차이(중복 제외)라 회색으로 둔다.
    """
    out, prev = [], None
    for i, (name, value) in enumerate(items):
        badge = None
        if i:
            if value is None or prev is None:
                badge = ("mute", "-")
            elif value == prev:
                badge = ("mute", "0")
            elif value < prev and expected_last and i == len(items) - 1:
                badge = ("expected", f"중복 제외 {value - prev:,}")
            elif value < prev:
                badge = ("warn", f"{value - prev:,}")
            else:
                badge = ("mute", f"+{value - prev:,}")
        out.append({"name": name, "value": value, "badge": badge})
        prev = value
    return out


def _clock(seconds: float | None, unit: tuple[str, str, str], sep: str) -> str:
    if seconds is None:
        return "-"
    h, rem = divmod(int(round(seconds)), 3600)
    m, s = divmod(rem, 60)
    parts = ([f"{h}{unit[0]}"] if h else []) + ([f"{m}{unit[1]}"] if h or m else []) + [f"{s}{unit[2]}"]
    return sep.join(parts)


def bar_time(seconds: float | None) -> str:
    """막대 라벨: 10분 45초"""
    return _clock(seconds, ("시간", "분", "초"), " ")


def table_time(seconds: float | None) -> str:
    """표: 10m 45s"""
    return _clock(seconds, ("h", "m", "s"), " ")


def trip_span(trip, day) -> str:
    """trip 수집 구간(KST): 12:23:00 ~ 12:59:00. 대상 날짜와 다른 날은 앞에 날짜를 붙인다."""
    if trip.started is None or trip.ended is None:
        return "-"

    def at(value) -> str:
        value = value.astimezone(KST)
        return f"{value:%H:%M:%S}" if value.date() == day else f"{value:%m/%d %H:%M:%S}"

    return f"{at(trip.started)} ~ {at(trip.ended)}"


def _seconds(value: float) -> str:
    value = abs(value)
    return f"{value:.0f}초" if value < 60 else text.duration(value)


def _change(value: float | None, prev: float | None, fmt) -> dict:
    """전일 대비. pill은 증감 글자(없으면 None), text는 옆 설명, dir은 색을 정할 방향(up·down).

    세 KPI(소요 시간·유실·디스크) 모두 늘면 나쁜 값이라 up은 주황, down은 초록으로 칠한다.
    """
    if value is None or prev is None:
        return {"pill": None, "text": "전일 비교 없음", "dir": None}
    change = value - prev
    shown = fmt(change)
    if shown in ("0초", "0건", "0%p"):
        return {"pill": None, "text": "전일 동일", "dir": None}
    up = change > 0
    return {"pill": f"{'▲' if up else '▼'} {shown}", "text": "전일 대비", "dir": "up" if up else "down"}


def _disk_level(value: float | None) -> str:
    if value is None:
        return "mute"
    if value >= text.DISK_ALARM_PCT:
        return "bad"
    return "warn" if value >= text.DISK_WARN_PCT else "ok"


def _kpis(report: Report) -> list[dict]:
    p, m, d = report.pipeline, report.microtrip, report.disk

    down = p.status in text.PIPELINE_DOWN
    run = {"label": "파이프라인 소요 시간"}
    # 색은 판정 배너(text.verdict)와 같은 기준: 실패·미실행 빨강, 확인 못 함·실행 중 주황
    level = "warn" if p.error else ("ok" if p.status == "COMPLETED" else ("bad" if down else "warn"))
    if p.error or p.seconds is None:
        run.update(value="-", unit="", level=level)
    else:
        run.update(value=str(max(1, round(p.seconds / 60))), unit="분", level=level)
    run["change"] = _change(
        _total(p.history.get(report.day)),
        _total(p.history.get(report.day - timedelta(days=1))),
        _seconds,
    )

    loss = {"label": "microtrip 유실", "unit": "건"}
    if m.error or m.checked is None:
        loss.update(value="-", unit="", level="warn" if m.error else "mute", change=_change(None, None, str))
    else:
        prev = None if m.previous is None else len(m.previous)
        loss.update(
            value=str(m.gap_count),
            level="warn" if m.gap_count else "ok",
            change=_change(m.gap_count, prev, lambda c: f"{abs(c):.0f}건"),
        )

    # 디스크는 85%를 넘어도 판정은 주의라 점은 주황까지만 쓴다(빨강은 장애에만)
    disk_level = _disk_level(d.data_pct)
    disk = {"label": "DB 디스크", "unit": "%", "level": "warn" if disk_level == "bad" else disk_level}
    if d.error or d.data_pct is None:
        disk.update(value="-", unit="", level="warn" if d.error else "mute", change=_change(None, None, str))
    else:
        disk.update(
            value=f"{d.data_pct:.0f}",
            change=_change(d.data_pct, d.data_pct_prev, lambda c: f"{abs(c):.0f}%p"),
        )
    return [run, loss, disk]


def _disk_chart(d: Disk, width: int = 660, height: int = 170) -> dict | None:
    """최근 7일 영역 차트. y축 아래끝은 60%(값이 더 낮으면 그 아래 10 단위), 위끝은 100%.

    넓은 카드용(660x170)과 좁은 화면용(400x210) 두 벌을 그려 CSS로 하나만 보인다.
    viewBox 하나를 늘리고 줄이면 글자 크기가 화면 폭에 따라 너무 커지거나 작아진다.
    """
    if not d.history:
        return None
    values = [v for _, v in d.history]
    low = max(0, min(60, math.floor((min(values) - 5) / 10) * 10))
    high = 100
    left, right, top, bottom = 36, 34, 10, 22
    plot_w, plot_h = width - left - right, height - top - bottom

    def y(value: float) -> float:
        value = min(max(value, low), high)
        return round(top + plot_h * (high - value) / (high - low), 1)

    count = len(d.history)
    points = []
    for i, (day, value) in enumerate(d.history):
        x = left + (plot_w / 2 if count == 1 else plot_w * i / (count - 1))
        points.append(
            {"x": round(x, 1), "y": y(value), "level": _disk_level(value), "value": f"{value:.1f}", "day": short(day)}
        )
    base = y(low)
    line = "M " + " L ".join(f"{p['x']},{p['y']}" for p in points)
    area = f"{line} L {points[-1]['x']},{base} L {points[0]['x']},{base} Z"
    return {
        "width": width,
        "height": height,
        "left": left,
        "right": width - right,
        "top": top,
        "base": base,
        "label_y": height - 6,
        "line": line,
        "area": area,
        "ticks": [{"y": y(v), "label": f"{v}%"} for v in range(low, high + 1, 10)],
        "lines": [
            {"y": y(text.DISK_WARN_PCT), "level": "warn", "label": f"{text.DISK_WARN_PCT:.0f}%"},
            {"y": y(text.DISK_ALARM_PCT), "level": "bad", "label": f"{text.DISK_ALARM_PCT:.0f}%"},
        ],
        "points": points,
    }


def _total_chart(report: Report) -> dict | None:
    """CronJob 최근 7일 합계 세로 막대(오래된 날 → 오늘). 눈금은 4칸 안에 들어가는 분 단위.

    높이는 모두 %로 준다. 막대를 HTML로 그려서 카드 높이가 바뀌면 차트가 그만큼 늘어난다.
    """
    rows = sorted(report.pipeline.history.items())
    totals = [(day, _total(row)) for day, row in rows]
    top_value = max((v or 0 for _, v in totals), default=0)
    if not top_value:
        return None
    step = next((s for s in (1, 2, 3, 5, 10, 15, 20, 30, 60, 120) if math.ceil(top_value / 60 / s) <= 4), 240)
    # 위끝은 가장 긴 막대보다 10% 이상 높인다(분 단위 올림). 막대 위 숫자가 들어갈 여백이다.
    # 눈금은 step 간격으로 위끝 아래까지만 긋는다. 위끝 자리에는 선과 라벨을 두지 않는다.
    high = math.ceil(top_value * 1.1 / 60) * 60

    def pct(seconds: float) -> float:
        return round(100 * seconds / high, 1)

    bars, focus = [], None
    for day, value in totals:
        bar = {"pct": pct(value or 0), "day": short(day), "today": day == report.day, "time": bar_time(value)}
        bars.append(bar)
        if bar["today"]:
            prev = dict(totals).get(day - timedelta(days=1))
            change = _change(value, prev, _seconds)
            words = bar_time(value) + (f" · {change['pill']}" if change["pill"] else f" · {change['text']}")
            focus = {"text": words}
    return {
        "ticks": [
            {"pct": pct(m * 60), "label": f"{m}분" if m else "0"}
            for m in range(0, high // 60 + 1, step)
            if m * 60 < high
        ],
        "bars": bars,
        "focus": focus,
    }


def _run_chart(report: Report, names: list[str]) -> list[dict]:
    """날짜별 가로 누적 막대. 가장 오래 걸린 날의 합계를 막대 전체 길이로 둔다."""
    rows = sorted(report.pipeline.history.items(), reverse=True)
    longest = max((_total(row) or 0 for _, row in rows), default=0)
    out = []
    for day, row in rows:
        segments = []
        for i, name in enumerate(names):
            value = row.get(name)
            if value and longest:
                segments.append(
                    {"name": name, "color": i, "w": round(100.0 * value / longest, 2), "time": bar_time(value)}
                )
        out.append({"day": short(day), "today": day == report.day, "segments": segments, "total": _total(row)})
    return out


def _pipeline_foot(report: Report) -> str:
    """판정 카드 아래 글: "daily-pipeline 03:00–03:11"."""
    p = report.pipeline
    if p.started and p.ended:
        return f"daily-pipeline {text.pipeline_span(report)}"
    return f"daily-pipeline {text.STATUS_WORD.get(p.status, p.status)}"


def render(report: Report) -> str:
    t, m, d, p = report.throughput, report.microtrip, report.disk, report.pipeline
    # S3 → DB 감소가 중복 제외뿐인지: DB는 새로 저장한 행만 세므로, 그 날짜 파일을 모두(Swift = S3) 적재 단계가
    # 끝까지(COMPLETED) 넣었다면 남는 차이는 이미 저장된 레코드를 건너뛴 것뿐이다. 아니면 실제 손실일 수 있다.
    ingest = next((x for x in p.steps if x.name == "ingest"), None)
    db_expected = (
        ingest is not None and ingest.status == "COMPLETED" and t.s3_files is not None and t.swift_files == t.s3_files
    )
    record_flow = _flow(
        [
            ("IoT 수신", t.iot_received),
            ("Lambda 호출", t.lambda_invoked),
            ("Firehose 수신", t.firehose_incoming),
            ("Firehose → S3", t.firehose_to_s3),
            ("DB 저장 (중복 제외)", t.db_records),
        ],
        expected_last=db_expected,
    )
    file_flow = _flow([("S3 파일", t.s3_files), ("SQS 메시지", t.sqs_sent), ("Swift 파일", t.swift_files)])
    step_names = [name for name, _ in STEP_GROUPS]
    history = [(short(day), row) for day, row in sorted(p.history.items(), reverse=True)]
    solved = sum(1 for x in (m.previous or []) if x.resolved)
    disk_change = None if d.data_pct is None or d.data_pct_prev is None else d.data_pct - d.data_pct_prev
    level, verdict, reasons = text.verdict(report)
    run, loss, disk = _kpis(report)
    prev_day = m.previous_date or report.day - timedelta(days=1)

    return _ENV.get_template("report.html.j2").render(
        day_label=label(report.day),
        day_short=short(report.day),
        prev_short=short(m.previous_date) if m.previous_date else short(report.day - timedelta(days=1)),
        generated=report.generated_at.astimezone(KST).strftime("%m/%d %H:%M"),
        verdict_level=level,
        verdict=verdict,
        verdict_reasons=reasons,
        pipeline_foot=_pipeline_foot(report),
        run=run,
        loss=loss,
        disk=disk,
        t=t,
        v=report.vehicles,
        m=m,
        s=report.score,
        d=d,
        p=p,
        record_flow=record_flow,
        record_gap=text.diff(t.firehose_incoming, t.db_records),
        file_flow=file_flow,
        step_names=step_names,
        history=history,
        total_chart=_total_chart(report),
        run_chart=_run_chart(report, step_names),
        disk_charts=[
            (kind, chart) for kind, chart in (("wide", _disk_chart(d)), ("narrow", _disk_chart(d, 400, 210))) if chart
        ],
        solved=solved,
        disk_change=disk_change,
        disk_warn=text.DISK_WARN_PCT,
        disk_alarm=text.DISK_ALARM_PCT,
        num=text.num,
        pct=text.pct,
        signed=text.signed,
        duration=text.duration,
        bar_time=bar_time,
        table_time=table_time,
        status_word=lambda s: text.STATUS_WORD.get(s, s),
        badge=_badge,
        row_total=_total,
        trip_span=lambda trip, previous=False: trip_span(trip, prev_day if previous else report.day),
    )
