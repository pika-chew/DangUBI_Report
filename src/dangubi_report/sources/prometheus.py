"""모니터링 VM Prometheus: PostgreSQL 볼륨 사용률(kubelet이 보고하는 PVC 사용량, K8s Alloy가 수집)."""

from datetime import date, datetime, timedelta

import requests

from ..dates import KST
from ..model import Disk

_TIMEOUT = 30


def _query(url: str, expr: str, at: datetime) -> list[dict]:
    response = requests.get(f"{url}/api/v1/query", params={"query": expr, "time": at.timestamp()}, timeout=_TIMEOUT)
    response.raise_for_status()
    body = response.json()
    if body.get("status") != "success":
        raise RuntimeError(f"Prometheus 오류: {body.get('error')}")
    return body["data"]["result"]


def _max_by_kind(results: list[dict]) -> dict[str, float]:
    """PVC 이름이 -wal로 끝나면 WAL, 아니면 데이터 볼륨. 인스턴스(복제본) 중 가장 많이 찬 값을 쓴다."""
    out: dict[str, float] = {}
    for r in results:
        pvc = r["metric"].get("persistentvolumeclaim", "")
        kind = "wal" if pvc.endswith("-wal") else "data"
        value = float(r["value"][1])
        out[kind] = max(out.get(kind, 0.0), value)
    return out


def disk(url: str, namespace: str, pvc_regex: str, now: datetime, history_days: int = 7) -> Disk:
    selector = f'namespace="{namespace}", persistentvolumeclaim=~"{pvc_regex}"'
    expr = (
        f"100 * (1 - kubelet_volume_stats_available_bytes{{{selector}}}"
        f" / kubelet_volume_stats_capacity_bytes{{{selector}}})"
    )
    current = _max_by_kind(_query(url, expr, now))
    previous = _max_by_kind(_query(url, expr, now - timedelta(days=1)))
    result = Disk(data_pct=current.get("data"), wal_pct=current.get("wal"), data_pct_prev=previous.get("data"))

    # 최근 7일, 매일 리포트 시각 기준 값
    today: date = now.astimezone(KST).date()
    for offset in range(history_days - 1, -1, -1):
        at = now - timedelta(days=offset)
        value = _max_by_kind(_query(url, expr, at)).get("data") if offset else current.get("data")
        if value is not None:
            result.history.append((today - timedelta(days=offset), value))
    return result
