# 모델 활성화·롤백 실행 기록 — 2026-12-04 (Asia/Seoul)

## 변경 범위

기존 프로젝트의 AGENTS.md 유무, README, 모델·평가·결정·감사 스키마, 승인 API, 토큰 인증, 평가 멱등성과 기존 테스트를 확인했습니다. 적용되는 AGENTS.md는 없었습니다. 기존 단일 FastAPI 앱에 네 API를 추가하고 서버의 `reviewer` 인증을 재사용했습니다. 기존 평가 해시 알고리즘을 공통 함수로 옮겨 모델 변경에도 사용했습니다. 추론 API는 기존에 없어 추가하지 않았습니다.

주요 변경 파일:

- `app/models.py`, `alembic/versions/0002_active_models.py`: 모델 계열, 환경별 활성 상태, 변경 이력·고유 제약·외래키.
- `app/deployments.py`: 초기화, 승인 확인, 계열/기준 검증, 행 잠금, 예상 버전·revision 확인, 원자적 변경과 멱등 재시도.
- `app/main.py`, `app/idempotency.py`: 기존 인증·라우팅·요청 해시 방식 재사용, 신규 API.
- `app/bootstrap.py`, `app/artifacts.py`, `compose.yaml`: 관리 모델 등록과 최초 Ridge 활성화. 재실행 시 현재 버전·아티팩트 보존.
- `app/demo.py`: 실제 HTTP 평가→승인→활성화→롤백과 JSON 결과 보존.
- `tests/test_deployments.py`, `tests/test_migrations.py`, `tests/test_postgres.py`: 전환·경쟁·원자성·기존 DB 보존 검증.
- `README.md`: 마이그레이션, API, Swagger 순서, 요청·응답 예시, ERD와 동시성·재시도 의미.

## 실제 실행 명령

호스트 PATH에 Python이 없어 기존 작업의 Python 3.12.14 가상 환경과 `work/packages`를 재사용했습니다. 프로젝트 디렉터리에서 PowerShell로 실행했습니다.

```powershell
$env:PYTHONPATH=(Get-Location).Path + ';' + (Resolve-Path ../../work/packages).Path
& ../../work/venv/Scripts/python.exe -m alembic upgrade head
& ../../work/venv/Scripts/python.exe -m app.bootstrap
& ../../work/venv/Scripts/python.exe ../../work/run_activation_tests.py
& ../../work/venv/Scripts/python.exe -m alembic current
& ../../work/venv/Scripts/python.exe -m alembic check
& ../../work/venv/Scripts/python.exe -m compileall -q app alembic tests
git diff --check
```

`alembic current`: **0002 (head)**. `alembic check`: **No new upgrade operations detected.** 기존 DB의 모델·평가·승인·감사 행을 보존한 상태로 마이그레이션을 적용했습니다. 별도 임시 DB에서 0001→0002→0001→0002 업그레이드·다운그레이드와 기존 모델/평가 보존도 테스트했습니다.

기존 환경과 같은 Python Windows 임시 폴더 ACL 오류를 피하기 위해 `work/run_activation_tests.py`를 사용했습니다. 이 실행기는 이미 쓰기 허용된 작업 디렉터리의 임시 폴더에 상속 ACL을 사용하고 캐시를 끕니다. 프로젝트의 계산·인증·DB 동작은 패치하지 않습니다. 일반 환경에서는 README의 `python -m pytest -q`를 사용합니다.

HTTP 서버와 실제 모델 시연:

```powershell
$env:REVIEWER_TOKENS='{"local-demo-secret":"reviewer-demo"}'
& ../../work/venv/Scripts/python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8123
# 별도 터미널, 같은 PYTHONPATH
$env:API_URL='http://127.0.0.1:8123'
& ../../work/venv/Scripts/python.exe -m app.demo --report reports/activation-demo.json
```

Redis가 없어 데모가 202를 받은 후 별도 Python 프로세스에서 큐에 저장된 평가의 **기존 작업 함수**를 직접 실행했습니다. 실제 모델이나 결과를 fixture로 대체하지 않았습니다.

```powershell
& ../../work/venv/Scripts/python.exe -c "from app.db import Session; from app.models import Evaluation; from app.jobs import execute; from sqlalchemy import select; s=Session(); ids=list(s.scalars(select(Evaluation.id).where(Evaluation.status=='queued'))); s.close(); print('Direct local worker evaluation IDs:', ids); [execute(i) for i in ids]"
Invoke-WebRequest http://127.0.0.1:8123/docs
Invoke-RestMethod http://127.0.0.1:8123/openapi.json
Invoke-RestMethod http://127.0.0.1:8123/deployments/brain-age/demo
```

Swagger HTTP **200**。OpenAPI에서 네 신규 경로를 확인했습니다. 모든 활성화·롤백은 실제 HTTP 서버를 호출했습니다.

## 테스트 결과

**38 passed, 2 skipped, 1 warning in 15.18s**. 원본 결과는 `activation-pytest.xml`입니다.

- 기존 평가·승인·복구 테스트를 유지하고 모두 통과했습니다.
- 승인된 후보 활성화와 이전 버전 복구, initialize 이력 및 rollback_of_id/evaluation_id 연결을 확인했습니다.
- queued/passed/blocked/failed/rejected 및 승인 결정이 없는 평가를 거부했습니다.
- 다른 계열, 오래된 평가 기준, 예상 버전/변경 번호 불일치, 무권한, 실행자 위조, 공백 사유를 거부했습니다.
- 같은 키의 순차/동시 재시도는 원래 결과를 반환했고, 다른 사유/동작/환경/실행자는 충돌했습니다.
- 서로 다른 키의 동시 활성화와 동시 활성화·롤백에서 하나만 성공하고 나머지는 409였습니다.
- 이력 INSERT 실패를 주입해 활성화·롤백의 활성 상태와 이력이 모두 보존되는지 확인하고 같은 키로 재시도했습니다.
- 초기화 이력 저장 실패도 상태와 함께 롤백됐고, 정상 부트스트랩 재실행은 이미 활성화된 후보 및 아티팩트를 보존했습니다.
- 롤백으로 원래 버전으로 돌아온 후에도 오래된 revision 요청이 차단됐습니다.

경고는 설치된 Starlette의 httpx TestClient 폐기 예정 알림 1건입니다. 건너뛴 2개는 `TEST_POSTGRES_URL`이 없는 PostgreSQL 전용 통합 테스트입니다.

## 실제 시연 결과

기존에 실제 학습해 서비스가 관리하던 Ridge/XGBoost 모델을 동일한 합성 검증 데이터 480행에서 다시 예측·평가했습니다. 평가 ID: `b8542c9a-a2dc-4d35-8516-8e51f4aae4de`. 측정값과 API 응답 원본은 `activation-demo.json`에 있습니다.

| 구간 | 표본 수 | Ridge MAE (년) | XGBoost MAE (년) |
|---|---:|---:|---:|
| 전체 | 480 | 5.90356365264186 | 1.7750747322944835 |
| [18,40) | 42 | 7.024197129264455 | 1.624048121709529 |
| [40,60) | 284 | 4.395928944210492 | 1.5285790655800138 |
| [60,90) | 154 | 8.378249699241595 | 2.2708402322391423 |

모든 기준을 통과했습니다. 승인 200 → 활성화 200 → 롤백 200을 확인했습니다.

| 변경 번호 | 활성 버전 | 변경 유형 | 실행자 |
|---:|---|---|---|
| 1 | ridge-v1 | initialize | system:demo-bootstrap |
| 2 | xgboost-v1 | activate | reviewer-demo |
| 3 | ridge-v1 | rollback | reviewer-demo |

활성화 이력 `6528d3b6-ca45-476b-a918-618e8299bc35`를 롤백 이력 `a366cf05-3612-45b2-b78e-b5536e8e5682`가 참조합니다. 롤백 후 부트스트랩을 재실행해 revision 3과 Ridge 활성 상태가 유지됨을 확인했습니다. 실제 시연에 고정 fixture를 사용하지 않았습니다. 고정 전환 테스트는 `tests/test_deployments.py`에 별도로 표시되어 있습니다.

## 실행하지 못한 검증

- Docker Compose: `docker compose version`이 CommandNotFound로 실패했습니다. 호스트에 Docker 실행 파일이 없어 컨테이너를 기동하지 못했습니다.
- PostgreSQL 실제 마이그레이션·행 잠금: 사용 가능한 PostgreSQL 인스턴스와 `TEST_POSTGRES_URL`이 없어 전용 테스트 2개가 건너뛰어졌습니다. SQLite의 조건부 UPDATE 동시성 테스트 결과는 PostgreSQL 잠금 검증을 대체하지 않습니다.
- Redis/RQ 실제 전달: 실행 가능한 Redis 서비스가 없어 로컬 시연은 별도 Python 프로세스가 기존 작업 함수를 직접 실행했습니다. 실제 큐→RQ 워커 전달은 이번에도 확인하지 못했습니다.

사용자 요청에 따라 이번 변경은 원격 푸시와 외부 배포를 진행하지 않았습니다.
