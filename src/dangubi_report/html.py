"""HTML 첨부 파일. 템플릿(templates/report.html.j2)에 값을 채운다. 외부 리소스 없이 파일 하나로 열린다."""

from datetime import timedelta
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from . import text
from .dates import KST, label, short
from .model import Report
from .sources.postgres import STEP_GROUPS

_ENV = Environment(
    loader=FileSystemLoader(Path(__file__).parent / "templates"),
    autoescape=select_autoescape(["html", "j2"]),
    trim_blocks=True,
    lstrip_blocks=True,
)


def _bar(value: int | float | None, maximum: int | float | None) -> float:
    if not value or not maximum:
        return 0.0
    return round(100.0 * value / maximum, 1)


def _total(row: dict[str, float | None]) -> float | None:
    values = [v for v in row.values() if v is not None]
    return sum(values) if values else None


def filename(report: Report) -> str:
    return f"dangubi-data-pipeline-report-{report.day.isoformat()}.html"


def render(report: Report) -> str:
    t, m, d, p = report.throughput, report.microtrip, report.disk, report.pipeline
    record_flow = [
        ("IoT 수신", t.iot_received),
        ("Lambda 호출", t.lambda_invoked),
        ("Firehose 수신", t.firehose_incoming),
        ("Firehose → S3", t.firehose_to_s3),
        ("DB 적재", t.db_records),
    ]
    file_flow = [("S3 파일", t.s3_files), ("SQS 메시지", t.sqs_sent), ("Swift 파일", t.swift_files)]
    history = [(short(day), row) for day, row in sorted(p.history.items(), reverse=True)]
    totals = [_total(row) for _, row in history]
    solved = sum(1 for x in (m.previous or []) if x.resolved)
    disk_change = None if d.data_pct is None or d.data_pct_prev is None else d.data_pct - d.data_pct_prev

    return _ENV.get_template("report.html.j2").render(
        day=report.day.isoformat(),
        day_label=label(report.day),
        day_short=short(report.day),
        prev_short=short(m.previous_date) if m.previous_date else short(report.day - timedelta(days=1)),
        generated=report.generated_at.astimezone(KST).strftime("%Y-%m-%d %H:%M KST"),
        pipeline_line=text.pipeline_line(report),
        pipeline_bad=p.status not in ("COMPLETED",),
        sentences=text.summary_sentences(report),
        t=t,
        v=report.vehicles,
        m=m,
        s=report.score,
        d=d,
        p=p,
        record_flow=record_flow,
        record_max=max((v for _, v in record_flow if v), default=0),
        record_gap=text.diff(t.firehose_incoming, t.db_records),
        file_flow=file_flow,
        file_max=max((v for _, v in file_flow if v), default=0),
        step_names=[name for name, _ in STEP_GROUPS],
        history=history,
        history_max=max((x for x in totals if x), default=0),
        solved=solved,
        disk_change=disk_change,
        disk_warn=text.DISK_WARN_PCT,
        num=text.num,
        pct=text.pct,
        signed=text.signed,
        duration=text.duration,
        status_text=lambda s: text.STATUS_TEXT.get(s, s),
        bar=_bar,
        row_total=_total,
    )
