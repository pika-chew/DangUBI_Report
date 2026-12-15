"""환경 변수 설정. 비밀값은 Vault → K8s Secret으로, 나머지는 ConfigMap으로 받는다(README 설정 표)."""

import os
from dataclasses import dataclass


def _required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"환경 변수 {name}이(가) 비어 있습니다")
    return value


def _optional(name: str, default: str = "") -> str:
    return os.environ.get(name, "").strip() or default


@dataclass(frozen=True)
class Config:
    # PostgreSQL: 기존 테이블은 읽기만, report 스키마에만 쓴다
    db_dsn: str
    db_user: str
    db_password: str

    # AWS: CloudWatch 읽기(GetMetricData), 원본 버킷 목록(ListBucket)
    aws_region: str
    s3_bucket: str
    iot_rule_name: str
    lambda_function_name: str
    firehose_stream_name: str
    sqs_queue_name: str

    # Swift(S3 호환 API): 수집 워커가 옮긴 파일 목록
    swift_endpoint: str
    swift_container: str
    swift_access_key: str
    swift_secret_key: str
    swift_region: str

    # 모니터링 VM Prometheus: DB 디스크 사용률
    prometheus_url: str
    db_namespace: str
    db_pvc_regex: str

    # Slack 봇(파일 업로드·스레드가 필요해 웹훅이 아니라 봇 토큰을 쓴다)
    slack_bot_token: str
    slack_channel_id: str

    @classmethod
    def from_env(cls, *, need_slack: bool) -> "Config":
        return cls(
            db_dsn=_required("REPORT_DB_DSN"),
            db_user=_required("REPORT_DB_USER"),
            db_password=_required("REPORT_DB_PASSWORD"),
            aws_region=_optional("AWS_REGION", "ap-northeast-2"),
            s3_bucket=_required("S3_SOURCE_BUCKET"),
            iot_rule_name=_optional("IOT_RULE_NAME", "ubi_simulator"),
            lambda_function_name=_optional("LAMBDA_FUNCTION_NAME", "ubi-dev-preprocess"),
            firehose_stream_name=_optional("FIREHOSE_STREAM_NAME", "ubi-dev-processed-firehose"),
            sqs_queue_name=_optional("SQS_QUEUE_NAME", "ubi-dev-ingestion"),
            swift_endpoint=_required("SWIFT_ENDPOINT"),
            swift_container=_required("SWIFT_CONTAINER"),
            swift_access_key=_required("SWIFT_ACCESS_KEY"),
            swift_secret_key=_required("SWIFT_SECRET_KEY"),
            swift_region=_optional("SWIFT_REGION", "us-east-1"),
            prometheus_url=_optional("PROMETHEUS_URL", "http://172.16.20.20:9090").rstrip("/"),
            db_namespace=_optional("DB_NAMESPACE", "dangubi-data"),
            db_pvc_regex=_optional("DB_PVC_REGEX", "dangubi-postgresql-.*"),
            slack_bot_token=_required("SLACK_BOT_TOKEN") if need_slack else _optional("SLACK_BOT_TOKEN"),
            slack_channel_id=_required("SLACK_CHANNEL_ID") if need_slack else _optional("SLACK_CHANNEL_ID"),
        )
