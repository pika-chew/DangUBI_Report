"""진입점. python -m dangubi_report [--date YYYY-MM-DD] [--force] [--dry-run OUT_DIR]

- 기본 대상 날짜는 어제(KST)다. 매일 KST 09:00 K8s CronJob으로 실행한다.
- 이미 보낸 날짜는 다시 보내지 않는다. --force를 주면 다시 보내고 기록을 덮어쓴다.
- --dry-run은 Slack으로 보내지 않고 OUT_DIR에 메시지와 HTML을 쓴다. report 스키마에도 쓰지 않는다.

종료 코드: Slack 전송이나 기록 저장에 실패하면 1(Job 실패 → 알람). 일부 항목 조회 실패는 리포트에 적고 0.
"""

import argparse
import logging
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from . import html, store, text
from .collect import collect
from .config import Config
from .dates import default_target
from .slack import Slack
from .sources import postgres

log = logging.getLogger("dangubi_report")


def _args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="dangubi_report", description="데이터 파이프라인 일일 리포트")
    parser.add_argument("--date", type=date.fromisoformat, help="대상 날짜(KST). 기본값: 어제")
    parser.add_argument("--force", action="store_true", help="이미 보낸 날짜도 다시 보낸다")
    parser.add_argument("--dry-run", metavar="OUT_DIR", type=Path, help="보내지 않고 파일로 쓴다")
    return parser.parse_args(argv)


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

    try:
        report = collect(cfg, conn, day, now)
        channel_text = text.channel_message(report)
        thread_text = text.thread_message(report)
        page = html.render(report)

        if args.dry_run is not None:
            args.dry_run.mkdir(parents=True, exist_ok=True)
            (args.dry_run / "channel.txt").write_text(channel_text, encoding="utf-8")
            (args.dry_run / "thread.txt").write_text(thread_text, encoding="utf-8")
            (args.dry_run / html.filename(report)).write_text(page, encoding="utf-8")
            log.info("dry-run 결과를 %s에 썼습니다", args.dry_run)
            return 0

        slack = Slack(cfg.slack_bot_token, cfg.slack_channel_id)
        ts = slack.post(channel_text)
        slack.post(thread_text, thread_ts=ts)
        try:
            slack.upload(html.filename(report), page.encode("utf-8"), ts, title=html.filename(report))
        except Exception:  # noqa: BLE001 - 본문은 이미 갔으므로 HTML만 빠졌다고 알린다
            log.exception("HTML 업로드 실패")
            slack.post("⚠️ HTML 첨부를 올리지 못했습니다. 본문 숫자는 위와 같습니다.", thread_ts=ts)

        if conn is None:
            log.error("DB에 연결하지 못해 발송 기록과 유실 trip 목록을 남기지 못했습니다")
            return 1
        gap_trips = None if report.microtrip.checked is None else report.microtrip.gap_trips
        store.record(conn, day, now, ts, gap_trips)
        log.info("%s 리포트를 보냈습니다 (ts=%s)", day, ts)
        return 0
    except Exception:  # noqa: BLE001
        log.exception("리포트 전송 실패")
        return 1
    finally:
        if conn is not None:
            conn.close()


if __name__ == "__main__":
    sys.exit(main())
