"""항목별로 값을 모은다. 한 곳의 조회가 실패해도 그 항목만 비우고 나머지는 보낸다."""

import logging
from datetime import date, datetime, timedelta

import psycopg

from . import model
from .config import Config
from .sources import aws, postgres, prometheus

log = logging.getLogger(__name__)


def _reason(exc: Exception) -> str:
    # 리포트에 그대로 보인다. 연결 오류는 주소·쿼리가 길게 붙으므로 줄이고, 나머지는 예외 이름과 첫 줄만 쓴다
    name = type(exc).__name__
    if "Connect" in name or "Timeout" in name:
        return f"{name}: 연결 실패"
    first = str(exc).strip().splitlines()[0] if str(exc).strip() else ""
    return f"{name}: {first[:120]}" if first else name


def collect(cfg: Config, conn: psycopg.Connection | None, day: date, now: datetime) -> model.Report:
    previous_day = day - timedelta(days=1)

    def guarded(name, fn, empty):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 - 항목마다 실패를 리포트에 적고 계속 간다
            log.exception("%s 조회 실패", name)
            result = empty()
            result.error = _reason(exc)
            return result

    no_db = "PostgreSQL에 연결하지 못했습니다"
    if conn is None:
        pipeline = model.Pipeline(status="UNKNOWN", error=no_db)
        vehicles = model.Vehicles(error=no_db)
        microtrip = model.Microtrip(error=no_db)
        score = model.Score(error=no_db)
    else:
        pipeline = guarded("pipeline", lambda: postgres.pipeline(conn, day), lambda: model.Pipeline(status="UNKNOWN"))
        vehicles = guarded("vehicles", lambda: postgres.vehicles(conn, day), model.Vehicles)
        microtrip = guarded("microtrip", lambda: postgres.microtrip(conn, day, previous_day), model.Microtrip)
        score = guarded("score", lambda: postgres.score(conn, day), model.Score)

    throughput = model.Throughput()
    try:
        sums = aws.daily_sums(
            cfg.aws_region,
            day,
            {
                "RuleName": cfg.iot_rule_name,
                "FunctionName": cfg.lambda_function_name,
                "DeliveryStreamName": cfg.firehose_stream_name,
                "QueueName": cfg.sqs_queue_name,
            },
        )
        for key, value in sums.items():
            setattr(throughput, key, value)
    except Exception as exc:  # noqa: BLE001
        log.exception("CloudWatch 조회 실패")
        throughput.errors.append(f"CloudWatch {_reason(exc)}")
    try:
        throughput.s3_files = aws.s3_files(cfg.aws_region, cfg.s3_bucket, day)
    except Exception as exc:  # noqa: BLE001
        log.exception("S3 목록 조회 실패")
        throughput.errors.append(f"S3 {_reason(exc)}")
    try:
        throughput.swift_files = aws.swift_files(
            cfg.swift_endpoint, cfg.swift_region, cfg.swift_access_key, cfg.swift_secret_key, cfg.swift_container, day
        )
    except Exception as exc:  # noqa: BLE001
        log.exception("Swift 목록 조회 실패")
        throughput.errors.append(f"Swift {_reason(exc)}")
    if conn is not None:
        try:
            throughput.db_microtrips, throughput.db_trip_summaries = postgres.db_throughput(conn, day)
        except Exception as exc:  # noqa: BLE001
            log.exception("DB 적재 건수 조회 실패")
            throughput.errors.append(f"DB {_reason(exc)}")

    disk = guarded(
        "disk", lambda: prometheus.disk(cfg.prometheus_url, cfg.db_namespace, cfg.db_pvc_regex, now), model.Disk
    )

    return model.Report(
        day=day,
        generated_at=now,
        pipeline=pipeline,
        throughput=throughput,
        vehicles=vehicles,
        microtrip=microtrip,
        score=score,
        disk=disk,
    )
