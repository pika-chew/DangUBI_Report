from datetime import date, datetime, timezone

from dangubi_report import html, text
from dangubi_report.dates import KST, day_window, default_target, utc_naive
from dangubi_report.model import Disk, Microtrip, Pipeline, Step

from sample import DAY, report


def test_default_target_is_yesterday_in_kst():
    # KST 12-15 00:30 = UTC 12-14 15:30 → 대상은 12-14
    assert default_target(datetime(2026, 12, 14, 15, 30, tzinfo=timezone.utc)) == date(2026, 12, 14)
    # KST 12-15 09:00 = UTC 12-15 00:00 → 대상은 12-14
    assert default_target(datetime(2026, 12, 15, 0, 0, tzinfo=timezone.utc)) == date(2026, 12, 14)


def test_day_window_in_utc():
    start, end = day_window(DAY)
    assert utc_naive(start) == datetime(2026, 12, 13, 15, 0)
    assert utc_naive(end) == datetime(2026, 12, 14, 15, 0)


def test_message():
    assert text.message(report()).splitlines() == [
        "*12/14(월) 데이터 파이프라인 리포트입니다.*",
        "- CronJob : ✅ 성공 (03:00–03:11, 11분)",
        "- 유실 : ❗ 있음 (trip 2건, 0.02% · 최대 공백 8초)",
        "",
        "자세한 내용은 아래 HTML을 확인해 주세요.",
    ]


def test_message_without_loss():
    r = report(microtrip=Microtrip(checked=100, gap_trips=[]))
    assert text.message(r).splitlines()[2] == "- 유실 : ✅ 없음 (trip 100건 검사)"


def test_summary_sentences():
    sentences = text.summary_sentences(report())
    assert sentences[0] == "daily-pipeline이 03:00에 시작해 11분 만에 끝났습니다."
    assert "12/13 유실 2건 중 1건이 재검사에서 해결됐고, 1건이 남았습니다." in sentences
    assert sentences[-1] == "DB 데이터 볼륨은 78%로 전날보다 1%p 늘었습니다."


def test_failed_pipeline_and_disk_warning():
    r = report(
        pipeline=Pipeline(status="FAILED", steps=[Step("reconcile", "COMPLETED"), Step("ingest", "FAILED")]),
        disk=Disk(data_pct=83.0, data_pct_prev=82.0, wal_pct=30.0),
    )
    assert "- CronJob : ❌ 실패 (ingest 단계)" in text.message(r)
    sentences = text.summary_sentences(r)
    assert sentences[0].startswith("daily-pipeline이 ingest 단계에서 멈췄습니다")
    assert sentences[-1].startswith("⚠️ DB 데이터 볼륨은 83%")


def test_first_day_has_no_previous_comparison():
    r = report(microtrip=Microtrip(checked=100, gap_trips=[]))
    assert "- 유실 : ✅ 없음 (trip 100건 검사)" in text.message(r)
    assert "microtrip 검사 100건에서 유실이 없습니다." in text.summary_sentences(r)


def test_errors_are_shown_not_raised():
    r = report(microtrip=Microtrip(error="microtrip 검사가 완료되지 않았습니다"), disk=Disk(error="ConnectTimeout"))
    assert "- 유실 : ⚠️ 확인 못 함 (microtrip 검사가 완료되지 않았습니다)" in text.message(r)
    assert "ConnectTimeout" in html.render(r)


def test_html_renders_and_escapes():
    r = report()
    r.microtrip.gap_trips[0].vehicle_id = "<script>x</script>"
    page = html.render(r)
    assert page.startswith("<!DOCTYPE html>")
    assert "&lt;script&gt;x&lt;/script&gt;" in page and "<script>x" not in page
    assert "데이터 파이프라인 일일 리포트 · 12/14(월)" in page
    assert html.filename(r) == "dangubi-data-pipeline-report-2026-12-14.html"


def test_duration_format():
    assert text.duration(725) == "12:05"
    assert text.duration(3700) == "1:01:40"
    assert text.duration(None) == "-"


def test_kst_constant():
    assert datetime(2026, 1, 1, tzinfo=KST).utcoffset().total_seconds() == 9 * 3600
