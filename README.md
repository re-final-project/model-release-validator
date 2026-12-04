# model-release-validator

기준 Ridge 모델과 후보 XGBoost 모델을 같은 합성 검증 데이터에서 비교하는 FastAPI 백엔드입니다. Swagger UI가 데모 UI이며, 배포 승인은 `approved` 상태로 바꾸는 내부 결정입니다. 승인된 평가를 근거로 모델 계열·환경별 활성 버전을 전환하고 직전 버전으로 롤백할 수 있습니다. 외부 배포 시스템을 호출하지 않습니다.

## Docker 실행

Docker Engine 및 Compose v2가 필요합니다.

```bash
docker compose up --build -d
docker compose logs init worker dispatcher
docker compose exec api python -m app.demo --report reports/activation-demo.json
docker compose exec api python -m pytest -q
```

`init`은 PostgreSQL 준비 후 `alembic upgrade head`와 `python -m app.bootstrap`을 실행합니다. 부트스트랩은 모델 파일이 없을 때만 실제 학습하고, 기존 등록 경로의 해시 검사를 거쳐 Ridge/XGBoost·검증 데이터를 등록한 다음 `brain-age/demo`의 최초 Ridge 활성 상태와 초기화 이력을 같은 트랜잭션에 기록합니다. 재시작해도 기존 아티팩트와 활성 버전을 덮어쓰지 않습니다. API, RQ 워커, 재전송 dispatcher, PostgreSQL 16, Redis 7이 함께 실행됩니다. Swagger: http://localhost:8000/docs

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
python -m app.bootstrap
python -m pytest -q
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

별도 터미널에서 서비스와 같은 환경 변수를 설정하고 실행합니다. RQ 기본 워커는 Linux/Docker에서 실행하세요.

```bash
python -m rq worker --url redis://localhost:6379/0 evaluations
python -m app.jobs
python -m app.demo --report reports/activation-demo.json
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

## 모델 활성화·롤백

`family`는 예측 과제인 모델 계열이며 기본값은 `brain-age`입니다. Ridge와 XGBoost는 같은 계열의 서로 다른 버전이고, 알고리즘은 기존 `kind`에 보존합니다. 등록 API는 계열을 임의로 입력받지 않고 관리 중인 manifest에서 읽습니다. 기존 manifest와 기존 DB 모델은 원래 과제인 `brain-age`로 호환됩니다. 초기 환경은 `demo` 하나이며 요청으로 새 환경을 만들지 않습니다. 추가 환경은 운영자가 신뢰하는 초기화 경로에서 등록해야 합니다.

| API | 용도 | 인증 |
|---|---|---|
| `GET /deployments/{family}/{environment}` | 현재 활성 버전과 변경 번호 | 기존 조회 API와 동일하게 공개 |
| `POST /deployments/{family}/{environment}/activate` | 승인된 평가의 후보 버전 활성화 | 기존 검토자 Bearer 토큰 |
| `POST /deployments/{family}/{environment}/rollback` | 직전 변경 전 버전 복구 | 기존 검토자 Bearer 토큰 |
| `GET /deployments/{family}/{environment}/history` | 변경 번호순 전체 변경 이력 | 기존 조회 API와 동일하게 공개 |

활성 상태는 `(family, environment)` 복합 기본키로 하나만 존재합니다. 변경 요청은 `expected_active_version`과 `expected_revision`을 필수로 받습니다. 변경 번호까지 확인하므로 후보 활성화→롤백으로 버전명이 같아져도 오래된 요청은 409로 차단합니다. PostgreSQL에서는 활성 행을 `SELECT FOR UPDATE`로 잠그고 예상 상태를 확인한 뒤 변경합니다. 조건부 UPDATE도 버전과 변경 번호를 검사합니다. 상태 변경과 이력 INSERT가 같은 트랜잭션이므로 한쪽 저장 실패 시 둘 다 롤백됩니다.

활성화는 `approved` 평가·통과 결과·승인 결정이 함께 존재해야 합니다. 서버가 평가의 후보 버전을 조회하며 클라이언트는 후보 버전을 지정할 수 없습니다. 기준·후보 모델의 계열이 요청 계열과 다르거나, 평가 기준 버전이 현재 활성 버전과 다르면 409입니다. 승인은 활성 상태를 자동 변경하지 않습니다.

롤백은 현재 변경 번호의 이력에서 `from_version`을 복구합니다. 초기화 직후에는 이전 버전이 없어 409입니다. 이전 상태가 또 다른 롤백으로 만들어졌다면 그 직전 버전을 복구하므로 연속 롤백은 직전 변경을 한 번씩 되돌리는 전환입니다. 각 롤백은 `rollback_of_id`로 복구 근거 이력을 연결하며, 해당 이력의 `evaluation_id`도 보존합니다.

변경 사유는 공백만 있는 값도 거부하며, 실행자는 기존 서버 인증에서 가져옵니다. 본문에 `actor`나 임의 모델 경로를 넣으면 422입니다. 초기화 실행자는 `system:demo-bootstrap`이고 사유에 `app.bootstrap` 경로를 기록합니다.

활성화·롤백에는 `Idempotency-Key`가 필수입니다. 평가 요청에서 사용하던 정렬 JSON/SHA-256 요청 해시와 DB 고유 제약 방식을 재사용합니다. 모델 변경끼리는 키를 전역 공유하며, 해시에는 본문·동작·계열·환경·인증된 실행자가 포함됩니다. 같은 키/같은 요청은 최초 변경 결과를 그대로 200으로 반환합니다. 다른 요청은 409입니다. 재시도 결과는 과거 변경을 설명하므로 현재 상태는 별도 GET으로 확인하세요. 평가 요청 키와 모델 변경 키는 서로 다른 테이블에서 관리됩니다.

기존 추론 API가 없으므로 이번 범위는 활성 상태 전환과 이력 관리까지입니다.

### 기존 DB 마이그레이션

```bash
python -m alembic upgrade head
python -m alembic current
python -m app.bootstrap
```

`0002`는 기존 모델에 `family=brain-age`를 추가하고 `active_models`, `model_changes`를 생성합니다. 기존 평가·승인·감사 데이터는 보존합니다. 업그레이드 후 부트스트랩을 실행해야 최초 활성 상태와 추적 가능한 초기화 이력이 생성됩니다. `python -m alembic downgrade 0001`은 활성 상태·변경 이력을 삭제하므로 복구가 필요한 DB에서는 백업 없이 실행하지 마세요.

### Swagger 전환 시연과 요청·응답

1. 마이그레이션·부트스트랩 후 기존 Swagger 평가·승인 시연 순서대로 실제 평가를 승인합니다.
2. `GET /deployments/brain-age/demo`에서 다음 상태를 확인합니다. 이 값은 최초 초기화 예시이며 재실행하면 변경 번호가 더 높을 수 있습니다.

```json
{"family":"brain-age","environment":"demo","active_version":"ridge-v1","revision":1}
```

3. Authorize에서 검토자 토큰을 입력하고 `POST /deployments/brain-age/demo/activate`에 새 `Idempotency-Key: activate-demo-001`과 아래 본문을 보냅니다. 평가 ID는 실제 승인 응답의 값으로 바꿉니다.

```json
{
  "evaluation_id":"<approved-evaluation-id>",
  "expected_active_version":"ridge-v1",
  "expected_revision":1,
  "reason":"합성 검증 데이터와 연령대 성능 검토 후 활성화"
}
```

200 응답 예시(시각·ID는 실행마다 달라집니다):

```json
{
  "id":"<activation-change-id>",
  "family":"brain-age",
  "environment":"demo",
  "revision":2,
  "from_version":"ridge-v1",
  "to_version":"xgboost-v1",
  "actor":"reviewer-demo",
  "reason":"합성 검증 데이터와 연령대 성능 검토 후 활성화",
  "change_type":"activate",
  "evaluation_id":"<approved-evaluation-id>",
  "rollback_of_id":null,
  "created_at":"2026-12-04T01:15:51.568223+00:00"
}
```

4. GET으로 후보 활성 상태를 확인합니다. `POST /deployments/brain-age/demo/rollback`에 새 `Idempotency-Key: rollback-demo-001`과 아래 본문을 보냅니다.

```json
{
  "expected_active_version":"xgboost-v1",
  "expected_revision":2,
  "reason":"데모 완료 후 직전 Ridge 버전 복구"
}
```

200 응답은 위 변경 응답 구조를 사용하며 `change_type=rollback`, `from_version=xgboost-v1`, `to_version=ridge-v1`, `revision=3`, `rollback_of_id=<activation-change-id>`입니다. `evaluation_id`에는 원래 평가가 연결됩니다.

5. GET으로 `ridge-v1`, revision 3을 확인하고 `/history`에서 initialize→activate→rollback과 실행자·사유·연결을 확인합니다.
6. 같은 키/같은 본문은 같은 변경 ID를 반환하는지, 사유를 바꾸면 409인지 확인합니다. 무권한 변경은 403, 잘못된 예상 상태는 409입니다. 새 요청은 현재 GET의 변경 번호를 사용해야 합니다.

`python -m app.demo --report reports/activation-demo.json`은 실제 모델 평가→승인→활성화→롤백을 HTTP로 자동 시연하고 측정값과 전환 이력을 JSON에 보존합니다. 후보가 실제 기준에 미달하면 승인 409를 기록하고 활성화·롤백 값은 null로 남깁니다. 고정 fixture로 실제 결과를 대체하지 않습니다. 전환의 고정 성공 시나리오는 별도 표시된 `tests/test_deployments.py::test_approved_activation_and_rollback`으로 재현할 수 있습니다. 데모 시작 시 Ridge가 활성 상태여야 하며, 부트스트랩은 현재 후보를 강제로 초기화하지 않습니다.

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
    MODELS ||--o{ ACTIVE_MODELS : active_version
    MODELS ||--o{ MODEL_CHANGES : "from_version / to_version"
    ACTIVE_MODELS ||--|{ MODEL_CHANGES : "family + environment"
    EVALUATIONS o|--o{ MODEL_CHANGES : evaluation_id
    MODEL_CHANGES o|--o{ MODEL_CHANGES : rollback_of_id
    MODELS {
        string id PK
        string digest
        string kind
        string family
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
    ACTIVE_MODELS {
        string family PK
        string environment PK
        string version_id FK
        int revision
    }
    MODEL_CHANGES {
        string id PK
        string family FK
        string environment FK
        int revision
        string from_version FK
        string to_version FK
        string actor
        string reason
        string change_type
        string evaluation_id FK
        string rollback_of_id FK
        string key UK
        string fingerprint
        datetime created_at
    }
```

## 검증

`pytest -q`: 승인 성공, 전체 개선/특정 연령대 악화, 표본 부족, 동일 키 중복/충돌 및 동시 요청, 큐 실패 후 복구, 무권한/ID 위조 차단, 동시 승인·반려, 실행 실패, 미완료 결정 차단, 실제 모델 학습과 해시 무결성을 검증합니다. PostgreSQL 전용 테스트는 `TEST_POSTGRES_URL`이 없으면 명시적으로 skip합니다. SQLite 결과는 PostgreSQL 잠금 검증을 대체하지 않습니다. 실제 실행 기록은 `reports/VALIDATION.md`를 참고하세요.

활성화·롤백 테스트는 승인된 후보 전환, 미승인/다른 계열 거부, 오래된 기준 버전, 권한과 사유 검증, 멱등 재시도·키 충돌, 동시 활성화·롤백, 저장 실패의 원자성, 초기화 보존, 기존 DB 마이그레이션을 포함합니다. PostgreSQL 전용 테스트에는 같은 키의 동시 활성화와 동시 활성화·롤백 검증도 있습니다. 이번 구현의 실제 전환 기록과 실행 제약은 `reports/ACTIVATION_VALIDATION.md`를 참고하세요.
