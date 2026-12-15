"""Slack 메시지와 HTML 요약 문장. LLM 없이 숫자로만 문장을 만든다."""

from .dates import label, short
from .model import Report

# 이 값을 넘으면 ⚠️를 붙인다. 디스크 알람(PVC 여유 15% 미만 = 85% 초과)보다 먼저 보이게 80%로 둔다.
DISK_WARN_PCT = 80.0

STATUS_TEXT = {
    "COMPLETED": "✅ 성공",
    "FAILED": "❌ 실패",
    "STARTED": "⏳ 실행 중",
    "STARTING": "⏳ 실행 중",
    "STOPPED": "⏹️ 중지",
    "ABANDONED": "⏭️ 건너뜀",
    "NOT_RUN": "⚪ 실행 기록 없음",
}


def num(value: int | None) -> str:
    return "-" if value is None else f"{value:,}"


def pct(value: float | None, digits: int = 2) -> str:
    return "-" if value is None else f"{value:.{digits}f}%"


def duration(seconds: float | None) -> str:
    """725 → 12:05, 3700 → 1:01:40"""
    if seconds is None:
        return "-"
    s = int(round(seconds))
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def minutes(seconds: float | None) -> str:
    if seconds is None:
        return "-"
    return f"{max(1, round(seconds / 60))}분"


def diff(sent: int | None, stored: int | None) -> tuple[int, float] | None:
    """(적재 - 전송, 비율%)"""
    if not sent or stored is None:
        return None
    return stored - sent, 100.0 * (stored - sent) / sent


def signed(value: float, digits: int = 3) -> str:
    return f"{value:+,.{digits}f}"


def failed_step(report: Report) -> str | None:
    for step in report.pipeline.steps:
        if step.status not in ("COMPLETED", "NOT_RUN"):
            return step.name
    return None


def pipeline_line(report: Report) -> str:
    p = report.pipeline
    if p.error:
        return f"⚠️ daily-pipeline 상태를 읽지 못했습니다 ({p.error})"
    text = STATUS_TEXT.get(p.status, p.status)
    if p.status == "COMPLETED":
        return f"daily-pipeline {text} · {p.started:%H:%M}–{p.ended:%H:%M} ({minutes(p.seconds)})"
    if p.status == "NOT_RUN":
        return f"daily-pipeline {text}"
    step = failed_step(report)
    return f"daily-pipeline {text}" + (f" ({step} 단계)" if step else "")


def summary_sentences(report: Report) -> list[str]:
    """HTML 맨 위 요약. 항목마다 한 문장."""
    out: list[str] = []
    p, t, m, d = report.pipeline, report.throughput, report.microtrip, report.disk

    if p.status == "COMPLETED":
        out.append(f"daily-pipeline이 {p.started:%H:%M}에 시작해 {minutes(p.seconds)} 만에 끝났습니다.")
    elif p.status == "NOT_RUN":
        out.append("daily-pipeline이 이 날짜로 실행된 기록이 없습니다. 아래 DB 숫자는 비어 있거나 일부일 수 있습니다.")
    elif not p.error:
        step = failed_step(report)
        out.append(
            f"daily-pipeline이 {step or '중간'} 단계에서 멈췄습니다({STATUS_TEXT.get(p.status, p.status)}). "
            "이후 단계 숫자는 처리되지 않은 값입니다."
        )

    gap = diff(t.firehose_incoming, t.db_records)
    if gap is not None:
        count, ratio = gap
        out.append(f"Firehose로 보낸 레코드 대비 DB 적재는 {signed(count, 0)}건({signed(ratio)}%)입니다.")

    if m.checked is not None:
        if m.gap_count:
            out.append(
                f"microtrip 검사 {num(m.checked)}건 중 유실 trip이 {m.gap_count}건({pct(m.gap_pct)})이고, "
                f"최대 공백은 {m.max_gap_s:.0f}초입니다."
            )
        else:
            out.append(f"microtrip 검사 {num(m.checked)}건에서 유실이 없습니다.")
    if m.previous is not None and m.previous_date is not None:
        if m.previous:
            solved = sum(1 for x in m.previous if x.resolved)
            out.append(
                f"{short(m.previous_date)} 유실 {len(m.previous)}건 중 {solved}건이 재검사에서 해결됐고, "
                f"{len(m.previous) - solved}건이 남았습니다."
            )
        else:
            out.append(f"{short(m.previous_date)}에는 유실 trip이 없었습니다.")

    if d.data_pct is not None:
        sentence = f"DB 데이터 볼륨은 {d.data_pct:.0f}%"
        if d.data_pct_prev is not None:
            change = d.data_pct - d.data_pct_prev
            sentence += f"로 전날보다 {abs(change):.0f}%p {'늘었' if change >= 0 else '줄었'}습니다."
        else:
            sentence += "입니다."
        if d.data_pct >= DISK_WARN_PCT:
            sentence = "⚠️ " + sentence + f" {DISK_WARN_PCT:.0f}%를 넘었습니다."
        out.append(sentence)
    return out


def _cronjob_line(report: Report) -> str:
    p = report.pipeline
    if p.error:
        return f"⚠️ 확인 못 함 ({p.error})"
    if p.status == "COMPLETED":
        return f"✅ 성공 ({p.started:%H:%M}–{p.ended:%H:%M}, {minutes(p.seconds)})"
    text = STATUS_TEXT.get(p.status, p.status)
    if p.status == "NOT_RUN":
        return text
    step = failed_step(report)
    return text + (f" ({step} 단계)" if step else "")


def _loss_line(report: Report) -> str:
    m = report.microtrip
    if m.error:
        return f"⚠️ 확인 못 함 ({m.error})"
    if m.checked is None:
        return "⚪ 검사 기록 없음"
    if m.gap_count:
        return f"❗ 있음 (trip {m.gap_count}건, {pct(m.gap_pct)} · 최대 공백 {m.max_gap_s:.0f}초)"
    return f"✅ 없음 (trip {num(m.checked)}건 검사)"


def message(report: Report) -> str:
    """채널 메시지. HTML 파일과 한 메시지로 올라간다. 자세한 숫자는 HTML에 둔다."""
    return "\n".join(
        [
            f"*{label(report.day)} 데이터 파이프라인 리포트입니다.*",
            f"- CronJob : {_cronjob_line(report)}",
            f"- 유실 : {_loss_line(report)}",
            "",
            "자세한 내용은 아래 HTML을 확인해 주세요.",
        ]
    )
