# model-release-validator

기준 Ridge 모델과 후보 XGBoost 모델을 같은 합성 검증 데이터에서 비교하는 FastAPI 백엔드입니다. Swagger UI가 데모 UI이며, 배포 승인은 `approved` 상태로 바꾸는 내부 결정입니다. 외부 배포 시스템을 호출하지 않습니다.

## Docker 실행

Docker Engine 및 Compose v2가 필요합니다.

```bash
docker compose up --build -d
docker compose logs init worker dispatcher
docker compose exec api python -m app.demo
docker compose exec api python -m pytest -q
```

`init`은 PostgreSQL 준비 후 `alembic upgrade head`와 실제 모델 학습을 실행합니다. API, RQ 워커, 재전송 dispatcher, PostgreSQL 16, Redis 7이 함께 실행됩니다. Swagger: http://localhost:8000/docs

PostgreSQL 동시성 테스트는 **전용 임시 DB의 테이블을 삭제하고 다시 만듭니다**. 실행 중인 서비스 DB 대신 아래 별도 DB를 사용하세요.

```bash
docker compose exec postgres createdb -U validator validator_test
docker compose exec -e TEST_POSTGRES_URL=postgresql+psycopg://validator:validator@postgres:5432/validator_test api python -m pytest tests/test_postgres.py -q
```

## 로컬 설치

Python 3.12 권장. 기본 SQLite는 로컬 시연 및 단위 테스트용이며, 워커 동시 실행의 행 잠금 보장은 PostgreSQL에서 제공합니다.

```bash
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -r requirements.lock.txt
python -m alembic upgrade head
python -m app.artifacts
python -m pytest -q
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

별도 터미널에서 서비스와 같은 환경 변수를 설정하고 실행합니다. RQ 기본 워커는 Linux/Docker에서 실행하세요.

```bash
python -m rq worker --url redis://localhost:6379/0 evaluations
python -m app.jobs
python -m app.demo
```

운영 또는 Compose 연결 시 `DATABASE_URL=postgresql+psycopg://...`, `REDIS_URL=redis://...`를 설정합니다. `ARTIFACT_DIR` 기본값은 `data`입니다. 로컬 승인 데모에는 `REVIEWER_TOKENS={"local-demo-secret":"reviewer-demo"}`를 환경 변수로 설정하세요. `app.demo` 클라이언트의 `API_URL`, `REVIEWER_TOKEN`도 변경할 수 있습니다.

## Swagger 시연 순서

1. `GET /catalog`: 서비스가 생성한 버전 목록을 확인합니다.
2. `POST /models`: `{"version":"ridge-v1"}`, `{"version":"xgboost-v1"}`를 각각 등록합니다.
3. `POST /datasets`: `{"version":"validation-v1"}`를 등록합니다.
4. `POST /evaluations`: `Idempotency-Key: demo-001`과 아래 본문을 보냅니다. HTTP 202와 평가 ID를 받습니다.

```json
{"baseline_id":"ridge-v1","candidate_id":"xgboost-v1","dataset_id":"validation-v1"}
```

5. `GET /evaluations/{id}`에서 snapshot, 상태, 전체/연령대 MAE, 표본 수, checks 및 blocking_reasons를 확인합니다.
6. Swagger의 Authorize에 Compose 전용 데모 토큰 `local-demo-secret`을 입력합니다. 서버가 해당 토큰을 `reviewer-demo`로 매핑합니다.
7. `POST /evaluations/{id}/decision`: `{"action":"approve","reason":"검증 결과 검토 완료"}`. 통과 평가만 200, 나머지는 409입니다. 반려는 `action=reject`를 사용합니다.
8. `GET /evaluations/{id}/history`: 최종 결정, 서버 검토자 ID, 사유와 감사 이벤트를 확인합니다.

같은 키/같은 본문은 기존 ID를 반환하고, 같은 키/다른 본문은 409입니다. 모델 경로, 파일 업로드, 검토자 ID 필드는 받지 않습니다. extra 필드는 422입니다. 등록 버전은 덮어쓸 수 없습니다. 신뢰하는 서비스 파일만 로컬에서 역직렬화하며, 읽기 전 등록 시점 해시와 파일 해시를 검사합니다. 아티팩트 디렉터리 쓰기 권한은 서비스 운영자만 가져야 합니다. Compose의 공개된 데모 토큰은 운영 전에 교체하세요.

## 합성 데이터와 실제 학습

고정 난수 시드 `66042`로 1,600행 × 66개 ROI 역할의 정규분포 특성을 생성합니다. 목표 나이는 ROI의 tanh, sin, 제곱항과 잡음의 합을 18–89세로 제한한 합성값입니다. 실제 MRI·환자·임상 데이터가 아니며 ROI 단위도 임상 단위가 아닙니다. `random_state=42`로 학습 1,120행, 검증 480행을 분리합니다. 학습은 학습 분할만 사용합니다. 검증 NPZ 바이트의 SHA-256, 버전, 행 수를 저장합니다.

Ridge(alpha=10), XGBoost(180 trees, depth=3, learning_rate=.06, seed=42, n_jobs=1)를 실제 학습합니다. `app.demo`는 실제 예측으로 계산된 결과를 그대로 출력하며 통과를 강제하지 않습니다. 라이브러리 버전에 따라 수치는 달라질 수 있고, 모든 연령대에서 통과한다는 보장은 없습니다. `tests/test_workflow.py`의 고정 예측 fixture는 실제 모델 데모와 분리됩니다.

## 평가 기준과 상태

환경 설정:

| 변수 | 기본값 | 의미 |
|---|---|---|
| AGE_BINS | `[[18,40],[40,60],[60,90]]` | 실제 목표 나이를 기준으로 한 반개구간 [하한, 상한) |
| MIN_SAMPLES | 20 | 각 연령대 최소 표본 수 |
| OVERALL_TOLERANCE | 0 | 후보 전체 MAE의 허용 증가량(년) |
| GROUP_TOLERANCE | 0.5 | 각 연령대 MAE의 허용 증가량(년) |

각 평가에 설정, 모델 버전·해시, 검증 버전·해시·행 수를 고정 저장합니다. 설정이 바뀌어도 기존 결과는 바뀌지 않습니다. 전체 MAE, 그룹 MAE, 최소 표본 수, 전 행의 연령 구간 포함 여부를 각각 검사합니다. 빈 그룹은 MAE=null 및 표본 부족으로 차단합니다. 실행 예외는 `execution_failed`로 저장합니다.

```mermaid
stateDiagram-v2
    [*] --> queued: 요청 + outbox 원자적 저장
    queued --> passed: 모든 기준 통과
    queued --> blocked: MAE / 표본 / 구간 기준 미달
    queued --> failed: 실행 실패
    passed --> approved: 검토자 승인
    passed --> rejected: 검토자 반려
    blocked --> rejected: 검토자 반려
    failed --> rejected: 검토자 반려
```

워커는 PostgreSQL `SELECT FOR UPDATE` 잠금을 얻은 트랜잭션 안에서 계산하고 결과를 한 행에 저장합니다. 경쟁 워커는 대기 후 완료 상태를 확인하고 종료합니다. 프로세스가 중단되면 트랜잭션이 롤백되어 queued 상태를 유지합니다. 외부에 관찰되는 running 상태는 없습니다. RQ job timeout은 600초입니다.

평가와 outbox를 먼저 커밋한 뒤 Redis로 전송합니다. 전송 실패는 202 응답을 유지하고 outbox에 오류를 기록합니다. dispatcher가 30초마다 queued 평가를 재전송합니다. Redis 손실과 워커 중단도 복구하도록 전송 성공 후에도 queued 상태인 동안 재전송합니다. 전달은 at-least-once이며 결과 저장은 행 잠금과 상태 검사로 한 번만 완료됩니다. DB가 가용하고 dispatcher와 worker가 재개되어야 복구할 수 있습니다. 실행 자체가 실패한 평가는 자동 재평가하지 않고 새 키로 요청합니다.

결정은 `WHERE status IN (...)` 조건부 UPDATE와 evaluation_id 고유 제약으로 직렬화합니다. 최종 결정, 상태 변경, 감사 행은 같은 트랜잭션입니다. 검토자 토큰은 서버 환경의 비밀→ID 매핑으로 검사합니다. 본 데모는 별도 사용자 관리/로그인/키 회전 서비스는 포함하지 않습니다.

## ERD

```mermaid
erDiagram
    MODELS ||--o{ EVALUATIONS : "baseline_id / candidate_id"
    DATASETS ||--o{ EVALUATIONS : dataset_id
    EVALUATIONS ||--|| OUTBOX : evaluation_id
    EVALUATIONS ||--o| DECISIONS : "unique evaluation_id"
    DECISIONS ||--|| AUDITS : "unique decision_id"
    MODELS {
        string id PK
        string digest
        string kind
    }
    DATASETS {
        string id PK
        string digest
        int rows
    }
    EVALUATIONS {
        string id PK
        string key UK
        string fingerprint
        json snapshot
        string status
        json result
    }
    OUTBOX {
        string evaluation_id PK
        int attempts
        string last_error
        datetime last_sent
    }
    DECISIONS {
        string id PK
        string evaluation_id UK
        string reviewer
        string action
        string reason
    }
    AUDITS {
        string id PK
        string decision_id UK
        json event
    }
```

## 검증

`pytest -q`: 승인 성공, 전체 개선/특정 연령대 악화, 표본 부족, 동일 키 중복/충돌 및 동시 요청, 큐 실패 후 복구, 무권한/ID 위조 차단, 동시 승인·반려, 실행 실패, 미완료 결정 차단, 실제 모델 학습과 해시 무결성을 검증합니다. PostgreSQL 전용 테스트는 `TEST_POSTGRES_URL`이 없으면 명시적으로 skip합니다. SQLite 결과는 PostgreSQL 잠금 검증을 대체하지 않습니다. 실제 실행 기록은 `reports/VALIDATION.md`를 참고하세요.
