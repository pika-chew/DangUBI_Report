"""Slack 메시지, HTML 판정 문장, 요약 문장. LLM 없이 숫자로만 문장을 만든다."""

from .dates import label, short
from .model import Report

# 이 값을 넘으면 ⚠️를 붙인다. 디스크 알람(PVC 여유 15% 미만 = 85% 초과)보다 먼저 보이게 80%로 둔다.
DISK_WARN_PCT = 80.0
# PVC 여유 15% 미만 알람과 같은 값
DISK_ALARM_PCT = 85.0

STATUS_TEXT = {
    "COMPLETED": "✅ 성공",
    "FAILED": "❌ 실패",
    "STARTED": "⏳ 실행 중",
    "STARTING": "⏳ 실행 중",
    "STOPPED": "⏹️ 중지",
    "ABANDONED": "⏭️ 건너뜀",
    "NOT_RUN": "⚪ 실행 기록 없음",
}
# 이모지 없는 상태 글자(HTML 배지·판정 배너용)
STATUS_WORD = {key: value.split(" ", 1)[1] for key, value in STATUS_TEXT.items()}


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


def pipeline_span(report: Report) -> str:
    """daily-pipeline 실행 시각. 다시 띄웠으면 첫 실행과 마지막 실행을 나눠 쓴다.

    03:00–03:11 / 03:00–03:59 실패 · 재실행 11:21–11:38
    """
    p = report.pipeline

    def span(started, ended) -> str:
        return f"{started:%H:%M}–{ended:%H:%M}" if started and ended else (f"{started:%H:%M}–" if started else "-")

    if len(p.runs) > 1:
        first, last = p.runs[0], p.runs[-1]
        again = "재실행" if len(p.runs) == 2 else f"재실행 {len(p.runs) - 1}회, 마지막"
        word = STATUS_WORD.get(first.status, first.status)
        return f"{span(first.started, first.ended)} {word} · {again} {span(last.started, last.ended)}"
    return span(p.started, p.ended)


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


def summary_sentences(report: Report) -> list[str]:
    """항목마다 한 문장으로 된 요약. HTML에는 넣지 않고, 나중에 Slack 본문 등에 쓰려고 남겨 둔다(dry-run은 summary.txt로 쓴다)."""
    out: list[str] = []
    p, t, m, d = report.pipeline, report.throughput, report.microtrip, report.disk

    if p.status == "COMPLETED":
        if len(p.runs) > 1:
            out.append(f"daily-pipeline이 다시 실행돼 끝났습니다({pipeline_span(report)}, 합계 {minutes(p.seconds)}).")
        else:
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
        out.append(f"Firehose로 보낸 레코드 대비 DB 저장은 {signed(count, 0)}건({signed(ratio)}%)입니다.")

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


PIPELINE_DOWN = ("FAILED", "STOPPED", "ABANDONED", "NOT_RUN")

# 판정 이유: (무슨 일인지, 그래서 어떤지). 보는 사람이 내부 이름을 몰라도 영향을 알 수 있게 쓴다.
Reason = tuple[str, str]

# 새벽 배치가 멈춘 단계별 영향
_STEP_EFFECT = {
    "reconcile": "S3에서 빠진 파일을 다시 가져오지 못했다. 적재는 Swift에 있는 파일로 진행된다",
    "ingest": "그날 데이터가 DB에 다 들어가지 않았을 수 있다",
    "microtrip-check": "유실 검사를 못 해 점수가 24시간 대기 뒤에 매겨진다",
    "score": "그날 점수가 계산되지 않았다",
    "purge": "오래된 microtrip이 지워지지 않아 디스크를 더 쓴다",
}
_PIPELINE_WORD = {"FAILED": "실패", "STOPPED": "중지", "ABANDONED": "건너뜀", "NOT_RUN": "실행되지 않음"}


def _pipeline_reason(report: Report) -> Reason:
    p = report.pipeline
    if p.status == "NOT_RUN":
        return "새벽 배치가 실행되지 않음", "그날 데이터 적재와 점수 계산이 모두 빠졌다"
    step = failed_step(report)
    word = _PIPELINE_WORD.get(p.status, STATUS_WORD.get(p.status, p.status))
    if step is None:
        return f"새벽 배치 {word}", "어느 단계에서 멈췄는지 기록이 없다. 배치 로그를 확인한다"
    return f"새벽 배치가 {step} 단계에서 {word}", _STEP_EFFECT.get(step, "뒤 단계가 돌지 않았을 수 있다")


def verdict(report: Report) -> tuple[str, str, list[Reason]]:
    """HTML 판정 배너. (ok|warn|bad, 판정, 이유 목록). 이유는 (무슨 일인지, 그래서 어떤지)다.

    장애: daily-pipeline이 실패·중지했거나 실행 기록이 없다.
    주의: microtrip 유실 1건 이상, 전날 유실 미해결, 점수 미산출(대기 초과) trip, DB 디스크 80% 이상,
          아직 실행 중, 판정에 쓰는 값을 읽지 못함.
    HTML KPI 카드가 주황·빨강이면 그 이유가 여기에도 반드시 들어간다(카드 색과 배너가 어긋나지 않게).
    점수 대기 trip은 24시간 대기 때문에 평소에도 있어서 판정에 넣지 않는다.
    DB 저장이 Firehose보다 적은 것도 넣지 않는다. 차이는 이미 저장된 레코드를 건너뛴 것이라 평소에도 생긴다.
    """
    p, m, d, s = report.pipeline, report.microtrip, report.disk, report.score
    unread = "리포트를 만들 때 조회에 실패해 판단을 보류했다"
    bad: list[Reason] = []
    warn: list[Reason] = []
    if p.error:
        warn.append(("새벽 배치 상태를 읽지 못함", unread))
    elif p.status in PIPELINE_DOWN:
        bad.append(_pipeline_reason(report))
    elif p.status != "COMPLETED":
        warn.append(("새벽 배치가 아직 끝나지 않음", "리포트를 만든 시각까지 진행 중이라 아래 숫자가 늘 수 있다"))
    if m.error:
        warn.append(("microtrip 유실 검사 결과를 읽지 못함", unread))
    elif m.gap_count:
        warn.append(
            (
                f"trip {m.gap_count}건에서 주행 기록 일부 유실",
                "늦게 도착한 기록이면 다음 날 재검사에서 해결된다",
            )
        )
    left = sum(1 for x in (m.previous or []) if not x.resolved)
    if left:
        warn.append((f"전날 유실 {left}건 미해결", "재검사에서도 공백 구간이 남아 확인이 필요하다"))
    if s.overdue_trips:
        warn.append(
            (
                f"대기 초과 trip {s.overdue_trips}건 점수 미산출",
                "오늘 새벽 배치 시점에 적재 후 24시간이 지났는데 점수가 매겨지지 않았다. 점수 단계 로그를 확인한다",
            )
        )
    if d.error:
        warn.append(("DB 디스크 사용량을 읽지 못함", unread))
    elif d.data_pct is not None and d.data_pct >= DISK_WARN_PCT:
        if d.data_pct >= DISK_ALARM_PCT:
            effect = f"PVC 알람 기준({DISK_ALARM_PCT:.0f}%)을 넘었다. 볼륨을 늘리거나 정리한다"
        else:
            effect = f"{DISK_ALARM_PCT:.0f}%를 넘으면 PVC 알람이 울린다"
        warn.append((f"DB 디스크 {d.data_pct:.0f}% 사용", effect))
    if bad:
        return "bad", "장애", bad + warn
    if warn:
        return "warn", "주의", warn
    return "ok", "정상", [("모든 단계 정상 완료", "새벽 배치, 유실 검사, 점수 산출, 디스크 모두 이상 없다")]


def _cronjob_line(report: Report) -> str:
    p = report.pipeline
    if p.error:
        return f"⚠️ 확인 못 함 ({p.error})"
    if p.status == "COMPLETED":
        return f"✅ 성공 ({pipeline_span(report)}, {minutes(p.seconds)})"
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
