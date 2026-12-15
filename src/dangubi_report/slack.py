"""Slack Web API. 채널에 메시지 한 개로 요약 문장과 HTML 파일을 함께 올린다.

웹훅은 파일 업로드를 못 해서 봇 토큰(chat:write, files:write)을 쓴다.
파일 업로드는 files.getUploadURLExternal → 업로드 → files.completeUploadExternal 순서다(files.upload는 폐지됨).
completeUploadExternal의 initial_comment가 파일과 같은 메시지의 본문이 된다.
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

    def post(self, text: str) -> str:
        """글만 올리고 ts를 돌려준다. 파일 업로드가 실패했을 때 쓴다."""
        payload = {"channel": self._channel, "text": text, "unfurl_links": False, "unfurl_media": False}
        return self._call("chat.postMessage", **payload)["ts"]

    def upload(self, filename: str, content: bytes, title: str, comment: str) -> str:
        """comment를 본문으로 한 메시지에 파일을 올리고 파일 ID를 돌려준다."""
        ticket = self._form("files.getUploadURLExternal", filename=filename, length=str(len(content)))
        sent = requests.post(ticket["upload_url"], files={"file": (filename, content, "text/html")}, timeout=60)
        sent.raise_for_status()
        self._call(
            "files.completeUploadExternal",
            files=[{"id": ticket["file_id"], "title": title}],
            channel_id=self._channel,
            initial_comment=comment,
        )
        return ticket["file_id"]
