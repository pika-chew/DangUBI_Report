from datetime import date, datetime

from dangubi_report.dates import KST
from dangubi_report.slack import Slack
from dangubi_report.sources import aws, postgres, prometheus


def test_day_prefix_matches_cronjob_rule():
    assert aws.day_prefix(date(2026, 11, 10)) == "firehose/processed/year=2026/month=11/day=10/"


def test_hourly_file_pattern():
    assert aws.HOURLY_FILE.fullmatch("hour=00/ubi-1.jsonl.gz")
    assert aws.HOURLY_FILE.fullmatch("hour=23/x.gz")
    assert not aws.HOURLY_FILE.fullmatch("hour=24/x.gz")
    assert not aws.HOURLY_FILE.fullmatch("hour=01/sub/x.gz")
    assert not aws.HOURLY_FILE.fullmatch("hour=01/x.json")


def test_step_group_merges_and_keeps_worst_status():
    raw = {
        "reconcileStep": (
            "reconcileStep",
            "COMPLETED",
            datetime(2026, 12, 15, 3, 0, 1),
            datetime(2026, 12, 15, 3, 0, 30),
        ),
        "dailyRequeueWaitStep": (
            "dailyRequeueWaitStep",
            "FAILED",
            datetime(2026, 12, 15, 3, 0, 30),
            datetime(2026, 12, 15, 3, 0, 43),
        ),
    }
    step = postgres._group("reconcile", ["reconcileStep", "dailyRequeueWaitStep"], raw)
    assert step.status == "FAILED"
    assert step.started == datetime(2026, 12, 15, 3, 0, 1, tzinfo=KST)
    assert step.seconds == 42
    assert postgres._group("purge", ["microtripPurgeStep"], raw).status == "NOT_RUN"


def test_step_group_running_has_no_end():
    raw = {"ingestFileStep": ("ingestFileStep", "STARTED", datetime(2026, 12, 15, 3, 1), None)}
    step = postgres._group("ingest", ["ingestFileStep"], raw)
    assert step.status == "STARTED" and step.ended is None and step.seconds is None


def test_disk_kind_split():
    results = [
        {"metric": {"persistentvolumeclaim": "dangubi-postgresql-1"}, "value": [0, "70.5"]},
        {"metric": {"persistentvolumeclaim": "dangubi-postgresql-2"}, "value": [0, "71.0"]},
        {"metric": {"persistentvolumeclaim": "dangubi-postgresql-1-wal"}, "value": [0, "30.0"]},
    ]
    assert prometheus._max_by_kind(results) == {"data": 71.0, "wal": 30.0}


class _Response:
    def __init__(self, body):
        self._body = body

    def raise_for_status(self):
        pass

    def json(self):
        return self._body


class _Session:
    def __init__(self):
        self.headers = {}
        self.calls = []

    def post(self, url, json=None, data=None, timeout=None):
        method = url.rsplit("/", 1)[1]
        self.calls.append((method, json or data))
        if method == "chat.postMessage":
            return _Response({"ok": True, "ts": "1765.0001"})
        if method == "files.getUploadURLExternal":
            return _Response({"ok": True, "upload_url": "https://files.example/upload", "file_id": "F1"})
        return _Response({"ok": True})


def test_slack_upload_with_message(monkeypatch):
    session = _Session()
    uploads = []
    monkeypatch.setattr(
        "dangubi_report.slack.requests.post", lambda url, files, timeout: uploads.append((url, files)) or _Response({})
    )
    slack = Slack("xoxb-test", "C123", session)
    assert slack.upload("r.html", b"<html>", "r.html", comment="요약") == "F1"

    assert session.headers["Authorization"] == "Bearer xoxb-test"
    assert session.calls[0] == ("files.getUploadURLExternal", {"filename": "r.html", "length": "6"})
    assert uploads[0][0] == "https://files.example/upload"
    assert session.calls[1] == (
        "files.completeUploadExternal",
        {"files": [{"id": "F1", "title": "r.html"}], "channel_id": "C123", "initial_comment": "요약"},
    )


def test_slack_post_fallback():
    session = _Session()
    assert Slack("xoxb-test", "C123", session).post("글") == "1765.0001"
    assert session.calls[0] == (
        "chat.postMessage",
        {"channel": "C123", "text": "글", "unfurl_links": False, "unfurl_media": False},
    )
