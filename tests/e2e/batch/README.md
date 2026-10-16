# 배치 블랙박스 E2E 수용 테스트

`run_e2e.py`는 배치 블랙박스 지원 기능의 외부 루프 수용 테스트다. 각 케이스는 요구사항명세의 REQ-ID를 접두어로 출력한다.

## 전제

- Docker, JDK 17, Maven이 설치되어 있어야 한다.
- 포트 13307(MySQL), 9091(WireMock)이 비어 있어야 한다.
- `examples/batch/`(고정 산출물)가 있어야 한다. 없으면 워크스페이스가 필요한 케이스는 모두 FAIL로 기록된다(red 상태가 정상).

## 실행

```bash
python3 tests/e2e/batch/run_e2e.py --all              # 전체
python3 tests/e2e/batch/run_e2e.py --case E2E-B2      # 단일 케이스
python3 tests/e2e/batch/run_e2e.py --case docs_check  # 정적 문서 점검
python3 tests/e2e/batch/run_e2e.py --all --keep       # 스크래치 저장소 보존
```

결과는 `.bbtg/artifacts/e2e/batch-<시각>.json`에 저장된다. 하나라도 FAIL이면 종료 코드는 1이다.

## 케이스와 REQ 대응

| 케이스 | 주요 REQ | 내용 |
|---|---|---|
| E2E-B1 | 018, 019 | 고정 산출물 세트 존재·batch 프로파일 검사 |
| E2E-B2 | 021, 022, 025, 026, 031, 039, 050, 051 | 커버리지 루프 green, 실행 기록, assess-coverage |
| E2E-B3 | 021, 027, 036 | 병렬 5회 반복 안정성 |
| E2E-B4 | 020 | 같은 DB 자원을 쓰는 Job 간 실행 구간 비중첩 |
| E2E-B5 | 023 | Runner happy/dry-run/error 경로 |
| E2E-B6 | 035, 053 | 뮤테이션 게이트 판정과 소요 시간 |
| E2E-B7, B9, B10 | 029, 028, 045 | 컨테이너 누수·타임아웃 정리·SIGINT 정리 |
| E2E-B8 | 037 | HTTP 회귀(run_tests, run_selftests, compileall) |
| E2E-B11~B13 | 032, 033, 034, 039 | 메타 스키마, 엄격 validator, unknown Job |
| E2E-B14, docs_check | 024, 040 | 커맨드 라우팅 문구, 문서·버전 갱신 |

## 한계

- 이 테스트는 고정 산출물이 계약을 만족하는지 검증한다. LLM이 테스트를 생성하는 과정 자체는 검증하지 않는다.
- E2E-B1~B13은 Docker와 Maven이 필요하다. CI에서는 정적 경로(docs_check, E2E-B8, E2E-B14)만 실행된다.
