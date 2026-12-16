"""진입점. python -m dangubi_report [--date YYYY-MM-DD] [--force] [--wait-until HH:MM] [--dry-run OUT_DIR]

- 기본 대상 날짜는 어제(KST)다. K8s CronJob이 daily-pipeline(03:00) 직후 --wait-until과 함께 띄운다.
- --wait-until을 주면 그 날짜 daily-pipeline이 끝날 때까지(성공·실패 상관없음) 1분마다 확인하며 기다린다.
  그 시각(KST, 실행한 날)까지 안 끝나면 기다리지 않고 그때 상태로 보낸다.
- 이미 보낸 날짜는 다시 보내지 않는다. --force를 주면 다시 보내고 기록을 덮어쓴다.
- --dry-run은 Slack으로 보내지 않고 OUT_DIR에 메시지와 HTML을 쓴다. report 스키마에도 쓰지 않는다.

종료 코드: Slack 전송이나 기록 저장에 실패하면 1(Job 실패 → 알람). 일부 항목 조회 실패는 리포트에 적고 0.
"""

import argparse
import logging
import sys
import time
from datetime import date, datetime, timezone
from datetime import time as clock
from pathlib import Path

from . import html, store, text
from .collect import collect
from .config import Config
from .dates import KST, default_target
from .slack import Slack
from .sources import postgres

log = logging.getLogger("dangubi_report")


def _args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="dangubi_report", description="데이터 파이프라인 일일 리포트")
    parser.add_argument("--date", type=date.fromisoformat, help="대상 날짜(KST). 기본값: 어제")
    parser.add_argument("--force", action="store_true", help="이미 보낸 날짜도 다시 보낸다")
    parser.add_argument("--dry-run", metavar="OUT_DIR", type=Path, help="보내지 않고 파일로 쓴다")
    parser.add_argument(
        "--wait-until",
        metavar="HH:MM",
        type=clock.fromisoformat,
        help="daily-pipeline이 끝날 때까지 기다린다. 이 시각(KST)까지 안 끝나면 그대로 보낸다",
    )
    return parser.parse_args(argv)


POLL_SECONDS = 60


def wait_for_pipeline(conn, day: date, until: clock, now=lambda: datetime.now(timezone.utc), sleep=time.sleep) -> bool:
    """그 날짜 daily-pipeline이 끝날 때까지 기다린다. 끝났으면 True, 시각이 지났거나 확인하지 못하면 False."""
    deadline = datetime.combine(now().astimezone(KST).date(), until, KST)
    while True:
        try:
            if postgres.pipeline_finished(conn, day):
                log.info("%s daily-pipeline이 끝났습니다", day)
                return True
        except Exception:  # noqa: BLE001 - 확인하지 못하면 기다리지 않고 보낸다
            log.exception("daily-pipeline 상태 확인 실패")
            return False
        if now() >= deadline:
            log.warning("%s까지 daily-pipeline이 끝나지 않아 지금 상태로 보냅니다", until)
            return False
        sleep(POLL_SECONDS)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", stream=sys.stdout)
    args = _args(sys.argv[1:] if argv is None else argv)
    now = datetime.now(timezone.utc)
    day = args.date or default_target(now)
    cfg = Config.from_env(need_slack=args.dry_run is None)
    log.info("리포트 대상 %s (dry-run=%s, force=%s)", day, bool(args.dry_run), args.force)

    conn = None
    try:
        conn = postgres.connect(cfg.db_dsn, cfg.db_user, cfg.db_password)
        if args.dry_run is None:
            store.ensure_schema(conn)
            if store.already_sent(conn, day) and not args.force:
                log.info("%s 리포트는 이미 보냈습니다. 다시 보내려면 --force", day)
                return 0
    except Exception:  # noqa: BLE001 - DB 없이도 AWS·디스크 값은 보낸다
        log.exception("PostgreSQL 연결 실패")
        if conn is not None:
            conn.close()
        conn = None

    if args.wait_until is not None and conn is not None:
        wait_for_pipeline(conn, day, args.wait_until)
        now = datetime.now(timezone.utc)  # 기다린 뒤의 값(디스크 사용률, 생성 시각)을 쓴다

    try:
        report = collect(cfg, conn, day, now)
        message = text.message(report)
        page = html.render(report)
        name = html.filename(report)

        if args.dry_run is not None:
            args.dry_run.mkdir(parents=True, exist_ok=True)
            (args.dry_run / "message.txt").write_text(message, encoding="utf-8")
            summary = "\n".join(f"- {x}" for x in text.summary_sentences(report))
            (args.dry_run / "summary.txt").write_text(summary, encoding="utf-8")
            (args.dry_run / name).write_text(page, encoding="utf-8")
            log.info("dry-run 결과를 %s에 썼습니다", args.dry_run)
            return 0

        slack = Slack(cfg.slack_bot_token, cfg.slack_channel_id)
        try:
            ref = slack.upload(name, page.encode("utf-8"), title=name, comment=message)
        except Exception:  # noqa: BLE001 - 파일이 안 올라가도 요약 글은 보낸다
            log.exception("HTML 업로드 실패")
            ref = slack.post(message + "\n_⚠️ HTML 첨부를 올리지 못했습니다._")

        if conn is None:
            log.error("DB에 연결하지 못해 발송 기록과 유실 trip 목록을 남기지 못했습니다")
            return 1
        gap_trips = None if report.microtrip.checked is None else report.microtrip.gap_trips
        store.record(conn, day, now, ref, gap_trips)
        log.info("%s 리포트를 보냈습니다 (%s)", day, ref)
        return 0
    except Exception:  # noqa: BLE001
        log.exception("리포트 전송 실패")
        return 1
    finally:
        if conn is not None:
            conn.close()


if __name__ == "__main__":
    sys.exit(main())
