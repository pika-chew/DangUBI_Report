"""리포트에 들어가는 값. 항목마다 따로 모으고, 조회에 실패한 항목은 error만 채워 나머지는 그대로 보낸다."""

from dataclasses import dataclass, field
from datetime import date, datetime


@dataclass
class Step:
    """daily-pipeline 단계 하나(리포트에서 보여주는 단위. 실제 Spring Batch Step 여러 개를 묶을 수 있다)."""

    name: str
    status: str  # COMPLETED, FAILED, STARTED, ABANDONED, NOT_RUN
    started: datetime | None = None
    ended: datetime | None = None

    @property
    def seconds(self) -> float | None:
        if self.started is None or self.ended is None:
            return None
        return (self.ended - self.started).total_seconds()


@dataclass
class Run:
    """같은 날짜(targetDate)로 띄운 dailyJob 실행 하나. 실패한 뒤 다시 띄우면 실행이 하나 더 생긴다."""

    status: str
    started: datetime | None = None
    ended: datetime | None = None

    @property
    def seconds(self) -> float | None:
        if self.started is None or self.ended is None:
            return None
        return (self.ended - self.started).total_seconds()


@dataclass
class Pipeline:
    status: str  # 마지막 실행의 상태. COMPLETED, FAILED, STARTED(실행 중), NOT_RUN(실행 기록 없음)
    started: datetime | None = None  # 첫 실행 시작
    ended: datetime | None = None  # 마지막 실행 끝
    runs: list[Run] = field(default_factory=list)
    steps: list[Step] = field(default_factory=list)
    # 최근 7일 단계별 실행 시간(초). {날짜: {단계 이름: 초}}
    history: dict[date, dict[str, float | None]] = field(default_factory=dict)
    error: str | None = None

    @property
    def seconds(self) -> float | None:
        """실제로 돈 시간. 다시 띄웠으면 실행마다 걸린 시간을 더한다(실행 사이 쉬는 시간은 빼고)."""
        if self.runs:
            parts = [r.seconds for r in self.runs]
            return None if any(x is None for x in parts) else sum(parts)
        if self.started is None or self.ended is None:
            return None
        return (self.ended - self.started).total_seconds()

    def step(self, name: str) -> Step | None:
        return next((s for s in self.steps if s.name == name), None)


@dataclass
class Throughput:
    # microtrip 레코드 흐름 (KST 하루 합계)
    iot_received: int | None = None  # IoT 규칙 TopicMatch
    lambda_invoked: int | None = None  # 전처리 Lambda 호출
    firehose_incoming: int | None = None  # Lambda가 Firehose로 보낸 레코드
    firehose_to_s3: int | None = None  # Firehose가 S3에 쓴 레코드
    db_microtrips: int | None = None  # 그 날짜 파일 적재 때 새로 넣은 microtrip 행
    db_trip_summaries: int | None = None  # 그 날짜 파일 적재 때 받은 trip 요약(ty=3)
    # 파일 흐름
    s3_files: int | None = None
    sqs_sent: int | None = None
    swift_files: int | None = None
    errors: list[str] = field(default_factory=list)

    @property
    def db_records(self) -> int | None:
        if self.db_microtrips is None or self.db_trip_summaries is None:
            return None
        return self.db_microtrips + self.db_trip_summaries


@dataclass
class Vehicles:
    vehicles: int | None = None
    trips: int | None = None
    error: str | None = None


@dataclass
class GapTrip:
    trip_id: int
    vehicle_id: str
    tid: int
    gap_count: int
    max_gap_ms: int
    status: str
    # trip의 microtrip 수집 구간(단말기 시각, KST)
    started: datetime | None = None
    ended: datetime | None = None
    # 전날 목록에서만 쓴다: 지금 상태
    now_gap_count: int | None = None
    now_status: str | None = None

    @property
    def resolved(self) -> bool:
        return self.now_gap_count == 0


@dataclass
class Microtrip:
    checked: int | None = None
    gap_trips: list[GapTrip] = field(default_factory=list)
    unverifiable: int | None = None
    # 전날 리포트의 유실 trip과 지금 상태. None이면 비교할 기록이 없다
    previous_date: date | None = None
    previous: list[GapTrip] | None = None
    error: str | None = None

    @property
    def gap_count(self) -> int:
        return len(self.gap_trips)

    @property
    def gap_pct(self) -> float | None:
        if not self.checked:
            return None
        return 100.0 * self.gap_count / self.checked

    @property
    def max_gap_s(self) -> float:
        return max((t.max_gap_ms for t in self.gap_trips), default=0) / 1000


@dataclass
class Score:
    scored_trips: int | None = None
    reported_vehicles: int | None = None
    waiting_trips: int | None = None  # 종료됐지만 점수가 없는 trip 전체
    # 그중 그날 점수 단계가 돌 때 이미 적재 후 24시간이 지나 있었는데도 점수가 없는 trip. 점수 단계가 안 돌았으면 None
    overdue_trips: int | None = None

    @property
    def settling_trips(self) -> int | None:
        """24시간 대기 중(정상)인 trip."""
        if self.waiting_trips is None or self.overdue_trips is None:
            return None
        return self.waiting_trips - self.overdue_trips

    error: str | None = None


@dataclass
class Disk:
    data_pct: float | None = None
    data_pct_prev: float | None = None
    wal_pct: float | None = None
    # 최근 7일 데이터 볼륨 사용률. [(날짜, %)]
    history: list[tuple[date, float]] = field(default_factory=list)
    error: str | None = None


@dataclass
class Report:
    day: date
    generated_at: datetime
    pipeline: Pipeline
    throughput: Throughput
    vehicles: Vehicles
    microtrip: Microtrip
    score: Score
    disk: Disk
