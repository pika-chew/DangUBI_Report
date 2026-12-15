"""Slack Web API. 채널에 요약을 올리고, 그 스레드에 본문과 HTML 파일을 단다.

웹훅은 스레드·파일을 지원하지 않아 봇 토큰(chat:write, files:write)을 쓴다.
파일 업로드는 files.getUploadURLExternal → 업로드 → files.completeUploadExternal 순서다(files.upload는 폐지됨).
"""

import requests

API = "https://slack.com/api"
_TIMEOUT = 30


class SlackError(RuntimeError):
    pass


class Slack:
    def __init__(self, token: str, channel: str, session: requests.Session | None = None):
        self._channel = channel
        self._http = session or requests.Session()
        self._http.headers["Authorization"] = f"Bearer {token}"

    def _call(self, method: str, **payload) -> dict:
        response = self._http.post(f"{API}/{method}", json=payload, timeout=_TIMEOUT)
        response.raise_for_status()
        body = response.json()
        if not body.get("ok"):
            raise SlackError(f"{method}: {body.get('error')}")
        return body

    def _form(self, method: str, **params) -> dict:
        # getUploadURLExternal은 JSON 본문을 받지 않는다
        response = self._http.post(f"{API}/{method}", data=params, timeout=_TIMEOUT)
        response.raise_for_status()
        body = response.json()
        if not body.get("ok"):
            raise SlackError(f"{method}: {body.get('error')}")
        return body

    def post(self, text: str, thread_ts: str | None = None) -> str:
        """메시지를 올리고 ts를 돌려준다. 스레드 답글이면 thread_ts를 준다."""
        payload = {"channel": self._channel, "text": text, "unfurl_links": False, "unfurl_media": False}
        if thread_ts:
            payload["thread_ts"] = thread_ts
        return self._call("chat.postMessage", **payload)["ts"]

    def upload(self, filename: str, content: bytes, thread_ts: str, title: str) -> None:
        ticket = self._form("files.getUploadURLExternal", filename=filename, length=str(len(content)))
        sent = requests.post(ticket["upload_url"], files={"file": (filename, content, "text/html")}, timeout=60)
        sent.raise_for_status()
        self._call(
            "files.completeUploadExternal",
            files=[{"id": ticket["file_id"], "title": title}],
            channel_id=self._channel,
            thread_ts=thread_ts,
        )
