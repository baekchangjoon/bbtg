# 스케줄 배치 블랙박스 E2E 수용 테스트

`run_e2e.py`는 스케줄 배치(`@Scheduled`/Quartz) 블랙박스 지원 기능의 외부 루프 수용 테스트다. 각 케이스는 요구사항명세의 REQ-ID를 접두어로 출력한다. 요구 기능이 구현되기 전에는 FAIL(red)이 정상이다.

## 전제

- Docker, JDK 17, Maven이 설치되어 있어야 한다.
- 포트 13307(MySQL), 9091(WireMock)이 비어 있어야 한다.
- `examples/scheduled/`(고정 산출물)가 있어야 한다. 없으면 워크스페이스가 필요한 케이스는 모두 FAIL로 기록되고 Docker는 호출하지 않는다.
- E2E-S11, E2E-S12, docs_check는 Docker 없이 실행된다.

## 실행

```bash
python3 tests/e2e/scheduled/run_e2e.py --all              # 전체 (상한 2400초, REQ-153)
python3 tests/e2e/scheduled/run_e2e.py --case E2E-S2      # 단일 케이스
python3 tests/e2e/scheduled/run_e2e.py --case E2E-S11     # 정적 문구 점검 (Docker 불필요)
python3 tests/e2e/scheduled/run_e2e.py --case docs_check  # README·plugin.json·ci.yml 점검
python3 tests/e2e/scheduled/run_e2e.py --all --keep       # 스크래치 저장소 보존
```

결과는 `.bbtg/artifacts/e2e/scheduled-<시각>.json`에 저장된다. 하나라도 FAIL이면 종료 코드는 1이다. 종료 시 테스트가 남긴 컨테이너와 `settledb_T<RUN_ID>*` 스키마가 있으면 제거하고 FAIL로 기록한다.

## 케이스와 REQ 대응

| 케이스 | 주요 REQ | 내용 |
|---|---|---|
| E2E-S1 | 118, 119, 126, 156 | 고정 산출물 세트·compose 주입 서비스·프로브 파일·scheduled 프로파일 검사 |
| E2E-S2 | 147, 156, 166 | 6클래스 green(단언 하한: 실행 14건 이상·실패 0 — 고정 산출물의 실제 기록은 24건), assess-coverage, 0건 실행 시 exit 1 |
| E2E-S3 | 116, 132, 165 | invoke·property 경로 green, 실행 기록 STOPPED, 컨테이너 누수 0 |
| E2E-S4 | 168 | lockHeld: ShedLock 행 점유 + 업무 DB 불변 |
| E2E-S5 | 124, 129, 167 | Quartz invoke/property green, 트리거 상태 복원, JDBC nudge 5회 중 4회 이상 |
| E2E-S6 | 130, 159 | 병렬도 4 5회 반복, 동시성 3 이상, 스키마·레지스트리 잔존 0 |
| E2E-S7 | 121, 123, 166 | 하드코딩 invoke + asyncPath |
| E2E-S8 | 115, 132 | 스케줄 미발화 타임아웃 진단, 누수 0 |
| E2E-S9 | 132, 133 | SIGINT 후 컨테이너·스키마 정리 |
| E2E-S10 | 147, 160 | 1차 배치 실행 뒤 같은 run-id·server-dir로 스케줄 실행, exec 병합 |
| E2E-S11 | 117, 150, 155, 170 | 라우팅·지시서 문구 정적 점검 |
| E2E-S12 | 148, 152 | 회귀(run_tests 50/50, run_selftests 17/17, compileall) |
| E2E-S13 | 114, 120, 125, 158, 162 | 동거 작업 무간섭, 런타임 cron 가드 |
| E2E-S14 | 132, 134 | lock-mode 클래스, 스키마 누수 진단(exit 4) |
| docs_check | 151, 171 | README KO/EN, plugin.json 1.3.0, ci.yml 문구 |

## 한계

- 고정 산출물이 계약을 만족하는지 검증한다. LLM이 테스트를 생성하는 과정 자체는 검증하지 않는다.
- 스키마 격리는 MySQL/MariaDB 범위다.
- E2E-S10은 1차 `tests/e2e/batch/run_e2e.py`의 `prepare_workspace`를 재사용한다.
