# DangUBI_Report

데이터 파이프라인 일일 리포트. 매일 새벽 daily-pipeline이 끝나면(성공·실패 상관없음) 전날(KST 00:00~24:00) 파이프라인 결과를 모아 Slack `data-pipeline` 채널에 보낸다.

리포트는 따로 CronJob이 없다. daily-pipeline CronJob의 Job 파드 안에서 파이프라인 옆 두 번째 컨테이너(`daily-report`)로 `--after-pipeline /signal/exit`과 함께 뜬다. 파이프라인 컨테이너가 끝나면서 종료 코드를 공유 볼륨(emptyDir)의 `/signal/exit`에 쓰고, 리포트는 그 파일이 생기면 바로 보낸다. 그래서 새벽 정기 실행이든 사람이 `--from=cronjob/daily-pipeline`으로 띄운 실행이든, 성공이든 실패든 끝나면 리포트가 한 번 온다. 이때는 이미 보낸 날짜여도 다시 보내고 기록을 덮어쓴다. 대상 날짜는 파이프라인 날짜 지정 실행과 같은 `UBI_BATCH_DAILY_TARGETDATE`를 따르고, 없으면 어제다.

```
daily-pipeline Job 파드 (dangubi, 파이프라인 컨테이너 종료 → daily-report 컨테이너가 전송)
  ├─ PostgreSQL   daily-pipeline 실행 기록, 적재·검사·점수 결과        (읽기 / report 스키마만 쓰기)
  ├─ CloudWatch   IoT·Lambda·Firehose·SQS 하루 합계                    (GetMetricData)
  ├─ S3 · Swift   그날 원본 파일 수                                    (목록 조회)
  ├─ Prometheus   PostgreSQL 볼륨 사용률 (모니터링 VM)
  └─ Slack        채널 메시지 한 개 = 요약 3줄 + HTML 파일 첨부         (봇 토큰)
```

문장은 정해진 규칙으로 숫자에서 만든다. LLM은 쓰지 않는다.

## 리포트 항목

| 항목 | 출처 | 기준 |
| --- | --- | --- |
| 1. 구간별 처리량 | CloudWatch, S3·Swift 목록, PostgreSQL | 레코드: IoT 수신 → Lambda 호출 → Firehose 수신 → Firehose→S3 → DB. 파일: S3 → SQS → Swift |
| 전송 vs 적재 | 위와 같음 | Firehose 수신 레코드 대비 DB(그 날짜 dailyJob 적재 단계가 새로 넣은 microtrip + 받은 trip 요약). 단말기 시각이 실제와 달라 적재 시각으로 센다 |
| 2. 수집 차량·수집 trip | `trip` | 그 날짜 dailyJob 적재 단계가 돈 동안 새 데이터를 받은(`last_ingested_at`) trip과 그 차량 수 |
| 3. CronJob 실행 시간 | `batch_step_execution` | 그 날짜(`targetDate`) dailyJob의 단계별 시간, 최근 7일 |
| 4. microtrip 유실 | `trip_microtrip_check`, `report.microtrip_gap_snapshot` | 그 날짜 dailyJob 검사에서 `gap_count > 0`인 trip(Grafana microtrip 알람과 같은 범위), 전날 유실 trip의 지금 상태 |
| 5. 점수 산출 | `trip_score_metric`, `vehicle_score_report` | 그 날짜 dailyJob 점수 단계가 돈 동안 만든 지표(점수 산출 trip)와 리포트(발송 차량, `report_date`는 배치를 돌린 날이라 쓰지 않음). 점수 대기 trip은 24시간 대기 중과 대기 초과로 나눈다 |
| 6. DB 디스크 | Prometheus `kubelet_volume_stats_*` | 데이터·WAL 볼륨 사용률(복제본 중 최대), 전날 대비, 최근 7일 |

- 하루는 KST 기준이다. DB 업무 테이블은 UTC, `batch_*` 테이블은 KST로 저장돼 있어 코드에서 맞춘다(`dates.py`).
- 한 곳의 조회가 실패해도 그 항목에 "조회 실패"를 적고 나머지는 보낸다.
- daily-pipeline이 실패했거나 09:00까지 끝나지 않았으면 상단에 표시하고, 나온 숫자까지만 보낸다.
- 같은 날짜로 dailyJob을 다시 띄웠으면 실행 시각을 "첫 실행 · 재실행"으로 나눠 보이고, 적재·점수 건수는 실행마다 센 값을 더한다.

### 전날 유실의 해결 여부

`trip_microtrip_check`는 trip마다 한 행이고 재검사 때 덮어쓴다. 그래서 리포트를 보낼 때 그날 유실 trip 목록을 `report.microtrip_gap_snapshot`에 남기고, 다음 날 그 trip들의 지금 상태(`gap_count = 0`이면 해결)를 본다.

```
12-15 03:20  12-14 리포트(daily-pipeline 직후): 유실 11건 → 목록 저장
12-16 03:00  daily-pipeline이 늦게 온 microtrip을 적재하고 재검사 (MISMATCHED → VERIFIED)
12-16 03:20  12-15 리포트: "12/14 유실 11건 → 해결 9건 · 미해결 2건"
```

첫 실행일에는 비교할 기록이 없어 이 줄을 빼고 보낸다.

## report 스키마

리포트가 쓰는 곳은 `report` 스키마뿐이다. 실행할 때 `CREATE ... IF NOT EXISTS`로 만든다(`store.py`). 90일 지난 행은 지운다.

| 테이블 | 용도 |
| --- | --- |
| `report.daily_report_run` | 날짜별 발송 기록. 같은 날짜를 두 번 보내지 않는다 |
| `report.microtrip_gap_snapshot` | 리포트를 보낼 때의 유실 trip 목록 |

## 실행

```sh
python -m dangubi_report                       # 어제(KST) 리포트. 이미 보냈으면 건너뜀
python -m dangubi_report --date 2026-12-14     # 날짜 지정
python -m dangubi_report --date 2026-12-14 --force   # 이미 보낸 날짜도 다시 보냄(기록 덮어씀)
python -m dangubi_report --dry-run ./out       # Slack·report 스키마에 쓰지 않고 파일로 저장
```

K8s에서는 daily-pipeline을 수동으로 띄우면 끝난 뒤 리포트도 자동으로 온다(GitOps `cronjob/daily-pipeline.yaml` 주석 참고).
파이프라인은 다시 돌리지 않고 리포트만 다시 보내려면 리포트 컨테이너만 남겨 띄운다.

```sh
J=daily-report-manual-$(date +%s)
kubectl -n dangubi create job "$J" --from=cronjob/daily-pipeline --dry-run=client -o json \
  | jq '.spec.template.spec.containers |= map(select(.name == "daily-report"))
        | .spec.template.spec.containers[0].args = ["--date","2026-12-15","--force"]' \
  | kubectl apply -f -
```

종료 코드는 Slack 전송이나 기록 저장에 실패하면 1이다(Job 실패 → `KubeJobFailed`). 일부 항목 조회 실패는 리포트에 적고 0으로 끝낸다.

## 설정

| 환경 변수 | 출처 | 필수 | 기본값 | 설명 |
| --- | --- | --- | --- | --- |
| `REPORT_DB_DSN` | ConfigMap | O | | 계정 정보 없는 libpq 주소. 예: `host=dangubi-postgresql-rw.dangubi-data.svc.cluster.local port=5432 dbname=ubi` |
| `REPORT_DB_USER`, `REPORT_DB_PASSWORD` | Secret | O | | 리포트 전용 DB 계정 |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | Secret | O | | 리포트 전용 IAM 사용자 |
| `AWS_REGION` | ConfigMap | | `ap-northeast-2` | |
| `S3_SOURCE_BUCKET` | ConfigMap | O | | Firehose 원본 버킷 |
| `IOT_RULE_NAME` | ConfigMap | | `ubi_simulator` | |
| `LAMBDA_FUNCTION_NAME` | ConfigMap | | `ubi-dev-preprocess` | |
| `FIREHOSE_STREAM_NAME` | ConfigMap | | `ubi-dev-processed-firehose` | |
| `SQS_QUEUE_NAME` | ConfigMap | | `ubi-dev-ingestion` | |
| `SWIFT_ENDPOINT`, `SWIFT_CONTAINER`, `SWIFT_ACCESS_KEY`, `SWIFT_SECRET_KEY` | Secret | O | | Swift S3 호환 API(읽기) |
| `SWIFT_REGION` | ConfigMap | | `us-east-1` | |
| `PROMETHEUS_URL` | ConfigMap | | `http://172.16.20.20:9090` | 모니터링 VM Prometheus |
| `DB_NAMESPACE`, `DB_PVC_REGEX` | ConfigMap | | `dangubi-data`, `dangubi-postgresql-.*` | 디스크 사용률을 볼 PVC. 이름이 `-wal`로 끝나면 WAL |
| `SLACK_BOT_TOKEN` | Secret | O | | `xoxb-…`. 권한 `chat:write`, `files:write` |
| `SLACK_CHANNEL_ID` | ConfigMap | O | | `data-pipeline` 채널 ID(`C…`). 봇을 채널에 초대해야 한다 |

## 필요한 권한

**PostgreSQL** (리포트 전용 계정, 예: `ubi_report`)

```sql
GRANT CONNECT ON DATABASE ubi TO ubi_report;
GRANT USAGE ON SCHEMA public TO ubi_report;
GRANT SELECT ON trip, trip_microtrip, trip_microtrip_check, trip_score_metric, vehicle_score_report,
  batch_job_instance, batch_job_execution, batch_job_execution_params, batch_step_execution TO ubi_report;
CREATE SCHEMA IF NOT EXISTS report AUTHORIZATION ubi_report;
```

**AWS IAM** (리포트 전용 사용자)

```json
{
  "Version": "2012-10-17",
  "Statement": [
    { "Effect": "Allow", "Action": "cloudwatch:GetMetricData", "Resource": "*" },
    { "Effect": "Allow", "Action": "s3:ListBucket", "Resource": "arn:aws:s3:::<원본 버킷>",
      "Condition": { "StringLike": { "s3:prefix": "firehose/processed/*" } } }
  ]
}
```

**Slack**: 봇 토큰 권한 `chat:write`, `files:write`. 봇을 `data-pipeline` 채널에 초대한다. 웹훅은 파일 업로드를 못 해서 쓰지 않는다.

**네트워크**: Pod에서 모니터링 VM Prometheus(`172.16.20.20:9090`), AWS·Slack API(HTTPS)로 나갈 수 있어야 한다.

## 개발

```sh
pip install -r requirements-dev.txt
pytest
ruff check src tests
docker build -t dangubi-report .
```

`tests/sample.py`는 예시 리포트다. HTML 모양을 볼 때 쓴다.

```sh
PYTHONPATH=src:tests python -c "import sample; from dangubi_report import html; open('preview.html','w').write(html.render(sample.report()))"
```
