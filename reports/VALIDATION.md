# 실행 검증 기록 — 2026-12-04 (Asia/Seoul)

## 완료한 검증

- Python 3.12.14에서 실제 의존성을 사용해 Alembic `upgrade head`를 SQLite에 실행했습니다.
- 실제 Ridge, XGBoost 학습과 API 등록, HTTP 202 평가 요청, 실제 예측 계산, 승인 HTTP 200, 최종 approved 및 감사 이력 저장을 확인했습니다.
- Uvicorn을 127.0.0.1:8123으로 기동하고 HTTP로 `/docs` 200, `/openapi.json` 200 및 승인 평가 조회를 확인했습니다.
- 최종 pytest: **14 passed, 1 skipped, 1 warning (9.01s)**. 원본 JUnit 기록: `pytest.xml`.
- `python -m compileall -q app alembic` 통과.

실제 모델 결과(가공하지 않은 값은 `local-demo.json`):

| 검증 구간 | 표본 수 | Ridge MAE (년) | XGBoost MAE (년) |
|---|---:|---:|---:|
| 전체 | 480 | 5.90356365264186 | 1.7750747322944835 |
| [18,40) | 42 | 7.024197129264455 | 1.624048121709529 |
| [40,60) | 284 | 4.395928944210492 | 1.5285790655800138 |
| [60,90) | 154 | 8.378249699241595 | 2.2708402322391423 |

고정 fixture의 차단 사례는 전체 MAE 2→1년으로 개선되지만 [18,40) MAE 2→3년으로 악화되어 승인 HTTP 409를 확인했습니다. 이 fixture 수치는 위 실제 학습 결과와 구분됩니다.

## 환경 우회 및 실행 명령

호스트 PATH에 python이 없어 Codex 번들 Python으로 작업 디렉터리의 가상 환경을 만들었습니다. Python의 Windows `mkdir(mode=0700)`으로 만들어진 임시 폴더가 샌드박스 실행 ID를 제외해 pip와 pytest 임시 디렉터리에서 권한 오류가 발생했습니다.

검증용으로 PyPI JSON에서 Python 3.12/Windows 호환 wheel을 선택하고 공개 SHA-256을 검증하여 `work/packages`에 압축 해제했습니다. 정확한 설치 버전은 `requirements.lock.txt`에 기록했습니다. pytest 실행기에서는 이미 쓰기 허용된 작업 디렉터리 내부의 임시 폴더 생성만 상속 ACL을 사용하게 했습니다. 프로젝트 코드나 평가 결과는 패치하지 않았습니다. 이 환경용 실행기는 프로젝트 의존성이 아닙니다.

프로젝트 디렉터리에서 실행한 명령(환경 변수로 `work/packages`를 PYTHONPATH에 추가):

```powershell
& ../../work/venv/Scripts/python.exe -m alembic upgrade head
& ../../work/venv/Scripts/python.exe -m app.artifacts
& ../../work/venv/Scripts/python.exe ../../work/run_pytest.py
& ../../work/venv/Scripts/python.exe ../../work/local_demo.py
& ../../work/venv/Scripts/python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8123
& ../../work/venv/Scripts/python.exe -m compileall -q app alembic
```

## 실행하지 못한 항목

- Docker/Compose: `docker compose version`이 CommandNotFound로 실패했습니다. Docker 실행 파일과 설치 디렉터리를 찾지 못해 컨테이너 기동은 실행하지 못했습니다.
- PostgreSQL 마이그레이션/행 잠금 및 중복 워커 통합 테스트: 실행 가능한 PostgreSQL 인스턴스와 `TEST_POSTGRES_URL`이 없어 전용 테스트 1개가 skip되었습니다. 로컬 SQLite의 동시 요청/결정 테스트는 통과했지만 PostgreSQL 행 잠금 확인을 대체하지 않습니다.
- 실제 Redis/RQ 전달: 실행 가능한 Redis 서비스가 없어 실제 큐와 별도 워커 프로세스 간 전달은 검증하지 못했습니다. 큐 전송 실패/성공 후 유실 재전송은 주입한 큐 함수로 검증했고, 실제 모델 데모는 동일 작업 함수를 로컬에서 직접 실행했습니다.
- 경고 1건은 설치된 Starlette의 httpx TestClient 폐기 예정 알림입니다. 테스트는 통과했습니다.

일반 환경과 Docker의 재현 명령은 README를 참고하세요.
