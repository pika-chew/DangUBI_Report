from datetime import date, datetime, timezone

from dangubi_report import html, text
from dangubi_report.dates import KST, day_window, default_target, utc_naive
from dangubi_report.model import Disk, Microtrip, Pipeline, Score, Step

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


def test_failed_pipeline_and_disk_warning():
    r = report(
        pipeline=Pipeline(status="FAILED", steps=[Step("reconcile", "COMPLETED"), Step("ingest", "FAILED")]),
        disk=Disk(data_pct=83.0, data_pct_prev=82.0, wal_pct=30.0),
    )
    assert "- CronJob : ❌ 실패 (ingest 단계)" in text.message(r)
    assert text.verdict(r)[2][0] == (
        "새벽 배치가 ingest 단계에서 실패",
        "그날 데이터가 DB에 다 들어가지 않았을 수 있다",
    )


def test_summary_sentences():
    sentences = text.summary_sentences(report())
    assert sentences[0] == "daily-pipeline이 03:00에 시작해 11분 만에 끝났습니다."
    assert "12/13 유실 2건 중 1건이 재검사에서 해결됐고, 1건이 남았습니다." in sentences
    assert sentences[-1] == "DB 데이터 볼륨은 78%로 전날보다 1%p 늘었습니다."


def test_failed_steps_show_each_badge():
    r = report(
        pipeline=Pipeline(
            status="FAILED",
            steps=[Step("reconcile", "COMPLETED"), Step("ingest", "FAILED"), Step("score", "NOT_RUN")],
        )
    )
    page = html.render(r)
    assert '<span class="pill ok">reconcile 성공</span>' in page
    assert '<span class="pill bad">ingest 실패</span>' in page
    assert '<span class="pill mute">score 실행 기록 없음</span>' in page
    assert '<div class="hero lv-bad">' in page and '<div class="word" role="status">장애</div>' in page


def test_kpi_warn_is_always_in_banner():
    for r in [
        report(),
        report(pipeline=Pipeline(status="STARTED")),
        report(pipeline=Pipeline(status="COMPLETED", error="연결 실패")),
        report(disk=Disk(data_pct=90.0)),
        report(microtrip=Microtrip(error="x"), disk=Disk(error="y")),
    ]:
        level, _, reasons = text.verdict(r)
        if any(k["level"] in ("warn", "bad") for k in html._kpis(r)):
            assert level != "ok" and reasons


def test_first_day_has_no_previous_comparison():
    r = report(microtrip=Microtrip(checked=100, gap_trips=[]))
    assert "- 유실 : ✅ 없음 (trip 100건 검사)" in text.message(r)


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
    assert "데이터 파이프라인 리포트 <span>12/14(월)</span>" in page
    assert html.filename(r) == "dangubi-data-pipeline-report-2026-12-14.html"


def test_duration_format():
    assert text.duration(725) == "12:05"
    assert text.duration(3700) == "1:01:40"
    assert text.duration(None) == "-"


def test_kst_constant():
    assert datetime(2026, 1, 1, tzinfo=KST).utcoffset().total_seconds() == 9 * 3600


def test_verdict_levels():
    assert text.verdict(report()) == (
        "warn",
        "주의",
        [
            ("trip 2건에서 주행 기록 일부 유실", "늦게 도착한 기록이면 다음 날 재검사에서 해결된다"),
            ("전날 유실 1건 미해결", "재검사에서도 공백 구간이 남아 확인이 필요하다"),
        ],
    )
    # DB 저장이 Firehose보다 적어도(sample -351) 판정에는 넣지 않는다
    ok = report(microtrip=Microtrip(checked=100, gap_trips=[]))
    assert text.verdict(ok)[:2] == ("ok", "정상")
    down = report(
        pipeline=Pipeline(status="FAILED", steps=[Step("reconcile", "COMPLETED"), Step("ingest", "FAILED")]),
        disk=Disk(data_pct=86.0),
    )
    level, name, reasons = text.verdict(down)
    assert (level, name) == ("bad", "장애")
    assert [title for title, _ in reasons] == [
        "새벽 배치가 ingest 단계에서 실패",
        "trip 2건에서 주행 기록 일부 유실",
        "전날 유실 1건 미해결",
        "DB 디스크 86% 사용",
    ]
    assert reasons[-1][1] == "PVC 알람 기준(85%)을 넘었다. 볼륨을 늘리거나 정리한다"
    assert text.verdict(report(pipeline=Pipeline(status="NOT_RUN")))[0] == "bad"


def test_html_charts_come_from_data():
    page = html.render(report())
    assert '<div class="hero lv-warn">' in page and '<div class="word" role="status">주의</div>' in page
    assert "daily-pipeline 03:00–03:11" in page and "기준 KST" not in page
    assert "11분</span>" not in page
    # 처리량 흐름: Firehose → S3 0, S3 → DB -351(주황 점선)
    assert '<span class="diff mute">0</span>' in page
    # S3 → DB -351은 적재 완료·파일 수 일치라 중복 제외(회색 점선)
    assert '<span class="seg expected"></span><span class="diff expected">중복 제외 -351</span>' in page
    # 적재 단계가 실패했으면 같은 차이도 실제 손실일 수 있어 주황
    failed = report(pipeline=Pipeline(status="FAILED", steps=[Step("ingest", "FAILED")]))
    assert '<span class="seg warn"></span><span class="diff warn">-351</span>' in html.render(failed)
    # Swift 파일이 S3보다 적어도 주황
    short_files = report()
    short_files.throughput.swift_files -= 1
    assert '<span class="diff warn">-351</span>' in html.render(short_files)
    # 큰 숫자와 단위, 전날 대비 방향 색(줄면 초록)
    assert "적재율" not in page
    assert '<span class="big">11<i>분</i></span>' in page
    assert '<div class="chg"><b class="down">▼ 10초</b>전일 대비</div>' in page
    # 오늘 행 강조, 단계 배지
    assert '<tr class="today"><td>12/14</td>' in page
    assert "12/14 단계 5개 모두 성공" in page and "reconcile 성공" not in page
    assert "<details>" in page and "단계별 시간 표 보기" in page
    assert "x축 날짜" not in page and '<g class="tip">' in page
    assert "<h2>요약</h2>" not in page

    chart = html._disk_chart(report().disk)
    assert [t["label"] for t in chart["ticks"]] == ["60%", "70%", "80%", "90%", "100%"]
    assert [p["level"] for p in chart["points"]] == ["ok"] * 7
    assert chart["line"].startswith("M ") and chart["area"].endswith(" Z")
    # 80% 기준선이 60~100 축의 정확히 가운데
    assert chart["lines"][0]["y"] == round((chart["ticks"][0]["y"] + chart["ticks"][-1]["y"]) / 2, 1)

    hot = html._disk_chart(Disk(history=[(DAY, 50.0), (DAY, 82.0), (DAY, 90.0)]))
    assert hot["ticks"][0]["label"] == "40%"
    assert [p["level"] for p in hot["points"]] == ["ok", "warn", "bad"]

    totals = html._total_chart(report())
    # 최대 11:45 → 3분 간격 0~12분, 위끝 13분 자리에는 선을 긋지 않는다
    assert [t["label"] for t in totals["ticks"]] == ["0", "3분", "6분", "9분", "12분"]
    today = totals["bars"][-1]
    # 위끝은 11:45의 1.1배를 분 단위로 올린 13분
    assert today["today"] and today["pct"] == round(100 * (10 * 60 + 45) / (13 * 60), 1)
    assert today["time"] == "10분 45초"
    assert totals["focus"]["text"] == "10분 45초 · ▼ 10초"
    assert html.table_time(645) == "10m 45s" and html.table_time(3700) == "1h 1m 40s" and html.table_time(45) == "45s"


def test_long_gap_tables_start_folded():
    gaps = report().microtrip.gap_trips
    page = html.render(report())
    assert page.count("<details open><summary>trip 2건 표 보기</summary>") == 2
    page = html.render(report(microtrip=Microtrip(checked=100, gap_trips=gaps * 6, previous=gaps * 5)))
    assert "<details><summary>trip 12건 표 보기</summary>" in page
    assert "<details open><summary>trip 10건 표 보기</summary>" in page


def test_kpi_cards():
    run, loss, disk = html._kpis(report())
    assert (run["value"], run["unit"], run["change"]) == (
        "11",
        "분",
        {"pill": "▼ 10초", "text": "전일 대비", "dir": "down"},
    )
    assert (loss["value"], loss["change"]) == ("2", {"pill": None, "text": "전일 동일", "dir": None})
    assert (disk["value"], disk["change"]["pill"], disk["level"]) == ("78", "▲ 1%p", "ok")


def test_waiting_trips_split():
    page = html.render(report())
    assert "24시간 대기 중 <b>69건</b>" in page and "대기 초과 (점수 미산출) <b>0건</b>" in page
    assert "점수 대기 trip" not in page
    late = report(score=Score(scored_trips=10, reported_vehicles=5, waiting_trips=69, overdue_trips=4))
    assert late.score.settling_trips == 65
    assert '대기 초과 (점수 미산출) <b class="warn-t">4건</b>' in html.render(late)
    # 대기 초과는 판정 이유에도 들어간다
    level, _, reasons = text.verdict(late)
    assert level == "warn" and reasons[-1][0] == "대기 초과 trip 4건 점수 미산출"
    # 점수 단계가 안 돌았으면 나누지 않고 합계만 보인다
    unsplit = html.render(report(score=Score(waiting_trips=69)))
    assert "24시간 대기 중" not in unsplit and "점수 대기 trip <b>69건</b>" in unsplit


def test_rerun_span_and_seconds():
    from dangubi_report.model import Run

    runs = [
        Run("FAILED", datetime(2026, 12, 16, 3, 0, tzinfo=KST), datetime(2026, 12, 16, 3, 59, tzinfo=KST)),
        Run("COMPLETED", datetime(2026, 12, 16, 11, 21, tzinfo=KST), datetime(2026, 12, 16, 11, 38, tzinfo=KST)),
    ]
    p = Pipeline(status="COMPLETED", started=runs[0].started, ended=runs[1].ended, runs=runs)
    r = report(pipeline=p)
    assert text.pipeline_span(r) == "03:00–03:59 실패 · 재실행 11:21–11:38"
    # 실행 사이 쉬는 시간은 빼고 더한다(59분 + 17분)
    assert p.seconds == (59 + 17) * 60
    assert "daily-pipeline 03:00–03:59 실패 · 재실행 11:21–11:38" in html.render(r)


def test_after_pipeline_waits_for_signal_and_picks_date(tmp_path, monkeypatch):
    from dangubi_report import __main__ as entry

    signal = tmp_path / "exit"
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 2:
            signal.write_text("1\n", encoding="utf-8")

    # 파일이 생길 때까지 기다리고, 파이프라인이 실패(1)해도 코드만 돌려준다
    assert entry.wait_for_signal(signal, sleep=sleep) == "1"
    assert sleeps == [entry.POLL_SECONDS, entry.POLL_SECONDS]

    now = datetime(2026, 12, 16, 4, 0, tzinfo=KST)
    args = entry._args(["--after-pipeline", str(signal)])
    monkeypatch.delenv(entry.TARGET_ENV, raising=False)
    assert entry.target_day(args, now) == date(2026, 12, 15)
    # 날짜 지정 실행(kubectl set env)은 파이프라인과 같은 날짜로 보낸다
    monkeypatch.setenv(entry.TARGET_ENV, "2026-12-10")
    assert entry.target_day(args, now) == date(2026, 12, 10)
    assert entry.target_day(entry._args(["--after-pipeline", str(signal), "--date", "2026-12-11"]), now) == date(
        2026, 12, 11
    )
    # 따로 실행할 때는 환경 변수를 보지 않는다
    assert entry.target_day(entry._args([]), now) == date(2026, 12, 15)


def test_in_windows_joins_runs_with_or():
    from dangubi_report.sources import postgres

    a, b, c, d = (datetime(2026, 12, 15, h) for h in (18, 19, 2, 3))
    sql, params = postgres._in_windows("created_at", [(a, b), (c, d)])
    assert sql == "((created_at BETWEEN %s AND %s) OR (created_at BETWEEN %s AND %s))"
    assert params == [a, b, c, d]


def test_gap_trip_time_column():
    page = html.render(report())
    assert "<th>시간 (12/14 KST)</th>" in page
    assert '<td class="tm">12:23:00 ~ 12:59:00</td>' in page
    # 시각이 없으면 "-", 대상 날짜와 다른 날은 날짜를 붙인다
    from dangubi_report.model import GapTrip

    other = GapTrip(
        1,
        "v",
        1,
        1,
        1000,
        "MISMATCHED",
        datetime(2026, 12, 13, 23, 50, tzinfo=KST),
        datetime(2026, 12, 14, 0, 20, tzinfo=KST),
    )
    assert html.trip_span(other, DAY) == "12/13 23:50:00 ~ 00:20:00"
    assert html.trip_span(GapTrip(1, "v", 1, 1, 1000, "MISMATCHED"), DAY) == "-"
