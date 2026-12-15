# 일일 리포트 이미지. K8s CronJob이 매일 KST 09:00에 python -m dangubi_report로 실행한다.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY pyproject.toml .
COPY src ./src
RUN pip install --no-deps .

# Sync와 같은 비root UID. 루트 파일시스템을 읽기 전용으로 돌려도 되도록 실행 중에는 파일을 쓰지 않는다.
USER 65532:65532
ENTRYPOINT ["python", "-m", "dangubi_report"]
