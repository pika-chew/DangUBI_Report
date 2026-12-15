"""CloudWatch 하루 합계와 원본 파일 수(S3, Swift).

파일 경로 규칙(S3·Swift 같음, 날짜·시각은 Firehose 수신 시각 KST):
  firehose/processed/year={yyyy}/month={MM}/day={dd}/hour={HH}/{파일 이름}.gz
DangUBI_CronJob TelemetryObjectKeys와 같은 기준으로 센다.
"""

import re
from datetime import date

import boto3
from botocore.config import Config as BotoConfig

from ..dates import day_window

PROCESSED_ROOT = "firehose/processed/"
HOURLY_FILE = re.compile(r"hour=(?:[01]\d|2[0-3])/[^/]+\.gz")
_BOTO = BotoConfig(retries={"max_attempts": 5, "mode": "standard"}, connect_timeout=10, read_timeout=60)

# (이름, 네임스페이스, 지표, 차원 키)
_METRICS = [
    ("iot_received", "AWS/IoT", "TopicMatch", "RuleName"),
    ("lambda_invoked", "AWS/Lambda", "Invocations", "FunctionName"),
    ("firehose_incoming", "AWS/Firehose", "IncomingRecords", "DeliveryStreamName"),
    ("firehose_to_s3", "AWS/Firehose", "DeliveryToS3.Records", "DeliveryStreamName"),
    ("sqs_sent", "AWS/SQS", "NumberOfMessagesSent", "QueueName"),
]


def day_prefix(day: date) -> str:
    return f"{PROCESSED_ROOT}year={day:%Y}/month={day:%m}/day={day:%d}/"


def daily_sums(region: str, day: date, names: dict[str, str]) -> dict[str, int]:
    """KST 하루 합계. 1시간 단위로 받아 더한다(KST 자정은 UTC 정시라 시간 단위가 하루와 정확히 맞는다).

    names: 차원 키 → 값 (예: {"RuleName": "ubi_simulator"})
    """
    start, end = day_window(day)
    client = boto3.client("cloudwatch", region_name=region, config=_BOTO)
    queries = [
        {
            "Id": f"m{i}",
            "Label": key,
            "MetricStat": {
                "Metric": {"Namespace": ns, "MetricName": metric, "Dimensions": [{"Name": dim, "Value": names[dim]}]},
                "Period": 3600,
                "Stat": "Sum",
            },
            "ReturnData": True,
        }
        for i, (key, ns, metric, dim) in enumerate(_METRICS)
    ]
    totals = {key: 0 for key, *_ in _METRICS}
    token = None
    while True:
        kwargs = {"MetricDataQueries": queries, "StartTime": start, "EndTime": end}
        if token:
            kwargs["NextToken"] = token
        response = client.get_metric_data(**kwargs)
        for result in response["MetricDataResults"]:
            totals[result["Label"]] += int(round(sum(result["Values"])))
        token = response.get("NextToken")
        if not token:
            return totals


def _count_files(client, bucket: str, day: date) -> int:
    prefix = day_prefix(day)
    count = 0
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            if HOURLY_FILE.fullmatch(obj["Key"][len(prefix) :]):
                count += 1
    return count


def s3_files(region: str, bucket: str, day: date) -> int:
    return _count_files(boto3.client("s3", region_name=region, config=_BOTO), bucket, day)


def swift_files(endpoint: str, region: str, access_key: str, secret_key: str, container: str, day: date) -> int:
    """Swift는 S3 호환 API로 읽는다(DangUBI_CronJob과 같은 방식)."""
    client = boto3.client(
        "s3",
        endpoint_url=endpoint,
        region_name=region,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        config=BotoConfig(s3={"addressing_style": "path"}, retries={"max_attempts": 5, "mode": "standard"}),
    )
    return _count_files(client, container, day)
