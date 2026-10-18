# DB 저장 잡(JobRunr/db-scheduler) 블랙박스 E2E 수용 테스트

`run_e2e.py`는 DB 저장 잡(JobRunr 9.x, db-scheduler 16.x) 블랙박스 지원 기능의 외부 루프 수용 테스트다. 각 단언은 `REQ-ID: 케이스 설명 ... PASS|FAIL` 형식으로 출력하며, REQ-ID는 하위 기준 단위(예: `REQ-369a`)다. 요구 기능이 구현되기 전에는 FAIL(red)이 정상이며, 단언을 약화해 통과시키지 않는다.

## 전제

- Docker, **JDK 17**, Maven, Python 3.9 이상이 필요하다. JDK는 `BBTG_E2E_JAVA_HOME`으로 지정할 수 있고, 없으면 이 머신의 corretto-17을 쓴다. 기본 `java`가 11이면 완료 판정에 쓸 수 없다(REQ-395).
- **직렬 실행**: 포트 13307(MySQL)과 9091(WireMock)을 1·2·3a E2E와 같이 쓴다. 다른 단계 E2E와 동시에 돌리지 않는다.
- `examples/dbjob/`(고정 산출물)가 있어야 한다. 없으면 워크스페이스가 필요한 케이스는 모두 FAIL로 기록하고 Docker는 호출하지 않는다.
- 이 스크립트가 compose 인프라(`db`, `wiremock`)를 직접 올리고 모든 종료 경로에서 `down -v --remove-orphans`로 내린다. 실행기(`run-dbjob-tests`)는 항상 `--keep-infra`로 호출한다.
- `skills/run-dbjob-tests/cli.py`가 없으면 그 실행기를 쓰는 케이스는 "cli.py 없음" 메시지와 함께 FAIL한다.

## 실행

```bash
python3 tests/e2e/dbjob/run_e2e.py --self-check               # 시각 회피(REQ-396)·검증 대상 선택자(G3) 등 순수 함수 검사. Docker 불필요
python3 tests/e2e/dbjob/run_e2e.py --all                      # E2E-D1~D16 (상한 1500초)
python3 tests/e2e/dbjob/run_e2e.py --regression               # E2E-D17 빠른 회귀 (--all 에 포함되지 않음)
python3 tests/e2e/dbjob/run_e2e.py --case E2E-D11             # 단일 케이스 (여러 번 지정 가능)
python3 tests/e2e/dbjob/run_e2e.py --all --keep               # 스크래치 저장소 보존
```

케이스 id는 `E2E-D1`, `E2E-D2a`, `E2E-D2b`, `E2E-D3`~`E2E-D17`이다. `E2E-D2`는 D2a와 D2b를, `E2E-D9`는 ①②를, `E2E-D15`는 D3 묶음 실행을 부른다. `docs_check`는 D16의 별칭이다. 알 수 없는 id는 종료 코드 2다. 결과는 `.bbtg/artifacts/e2e/dbjob-<시각>.json`에 저장되고, 하나라도 FAIL이면 종료 코드는 1이다(`INFO` 줄은 실패로 세지 않는다).

`--all`의 실행 순서는 번호순이 아니다: D2a → D1 → D11 → D9① → D3(+D15) → D4 → D5 → D6 → D7 → D8 → D9② → D10 → D14 → D12 → D13 → D16 → D2b. D2a가 맨 앞이고 D2b가 맨 뒤인 이유는 D2b가 D3~D8이 `--server-dir <ws>/target/server`로 공유 머지한 JaCoCo exec를 판정하기 때문이다. 이 순서에서 D3~D8의 테스트를 D2b에서 다시 돌리지 않는다.

## 시각 회피 (REQ-396)

fixture에는 하드코딩 발화 시각이 있다: `purge-expired` 매일 04:00 UTC, `weekly-report` 월요일 03:00 UTC. `--all`과 `--regression`은 시작 시 이 시각이 [지금, 지금 + 2400초]에 들어오는지 계산해 로그에 남기고 다음 중 하나를 한다.

| 겹치는 시각까지 | 동작 |
|---|---|
| 지평(2400초) 안에 발화 없음 | 바로 시작 |
| W(640초) 이하 | 그 시각 + 60초까지 기다린 뒤 시작 |
| W 초과, 지평 이하 | exit 3, "fixture 하드코딩 발화 시각 HH:MM 과 겹침 — 이후 재실행" |

`BBTG_NOW=<ISO-8601>` 환경 변수로 현재 시각을 주입할 수 있다(`--self-check`가 수요일 12:00 → start, 일요일 03:55 → wait 360, 일요일 03:30 → abort 04:00을 확인한다).

## 케이스와 REQ 대응

| 케이스 | 주요 REQ | 예산(초) | 내용 |
|---|---|---|---|
| E2E-D1 | 369a~d | 40 | 고정 산출물(supported 8개, heartbeat는 `target_reexec`로 제외) 존재·절대경로 없음, 선택된 테스트 `check-test-code --profile dbjob` exit 0, 지원 클래스 `javac` 컴파일, `dbjob-valid` 3개 컴파일 + 검사 |
| E2E-D2a | 341g, 348g | 90 | 새 `--probe-startup` → `dbjob-startup.json`(jobrunr 9.0.1, dbscheduler 16.12.0, `nudge_ok` 2개, `injection_ok`, `injection_json_ok`) |
| E2E-D2b | 380 | 200 | D3~D8 머지 exec 기준 비-diagnostic 테스트 합계 20 이상 green, 커버리지 70% 이상, `assess-mutation` 기록이 `mutation/`에 존재하는지 단언(REQ-380c, 판정은 정보용). D3~D8 각각의 exec가 없으면 "선행 케이스(D3~D8) 미실행" |
| E2E-D3 (+D15) | 330d, 331f, 336d, 343c, 371, 372, 404e | 220 | JobRunr isolated: settle-daily success·noTarget, weekly-report 첫 실패 관측·externalDependencyError, chain-kickoff 완료 대기. heartbeat 첫 실행 실측(원래 `scheduledAt` ≥ 기동 + 20초)과 어댑터 `parse_schedule("PT30S").immediate_initial == False` 일치(372b) |
| E2E-D4 | 332, 336d, 337d, 373, 404e | 160 | db-scheduler recurring isolated: purge-expired(`nudge`), partner-sync(`startup`) |
| E2E-D5 | 333e, 346, 374 | 140 | one-time shared_correlated, 병렬도 4 × 3회, run record 구간이 겹치는 쌍 ≥ 1 |
| E2E-D6 | 316d, 375 | 120 | `--spring-profile json` 재판정 + `--prop spring.profiles.active=json` 실행 |
| E2E-D7 | 341d, 341f, 349, 376 | 110 | `--build-override` + 주입 폴백 injectSuccess·injectFailure, 출력·surefire에 `BBTG_INVOKE target=none` 줄 없음(376c) |
| E2E-D8 | 319e, 377a~c | 110 | `--dbjob-isolation serialized` 4개 테스트 run record 구간 비중첩, 이어서 기본(isolated) 재판정 후 `DbschedulerRebuildCacheIsolatedDbJobBlackBoxTest.aggregate_rebuildCache`(집계값 정확 일치) green. 비중첩 판정은 serialized 클래스 호출의 기록만 본다 |
| E2E-D9 | ① 313, 321, 322 / ② 337f | 50 | ① 정적 동거 가드·`target_reexec`·`coexisting_conflict`, ② batch-map 사본 weekly-report `cron6`를 리스트 `["*/10 * * * * *"]`로 교체(기동 지연과 무관하게 가드 창 안에 발화가 든다) → 컨테이너 미기동 + AssertionError |
| E2E-D10 | 326a, 348d, 378 | 80 | 서버 비활성 프로브 → exit 3, `nudge_ok=false`, `nudge_failed` (정상 `dbjob-startup.json`은 복원) |
| E2E-D11 | 306d, 307 | 10 | 정적: 9.1.0, 10.0.0, `--adapter` 강제, Boot 4, 빌드 9.0.0 vs 프로브 9.0.1 |
| E2E-D12 | 351c | 50 | `BBTG_E2E_MARK ready` 관측 후 SIGINT → exit 130, 잔존 0 |
| E2E-D13 | 350c | 50 | `TestSchema.close()` 우회 → exit 4, 스키마 이름 출력, 미삭제(스크립트가 `finally`에서 DROP) |
| E2E-D14 | 347d | 30 | `--ready-timeout 1` → exit 3, 준비 게이트 시한 초과 문구, 잔존 0 |
| E2E-D16 | 308, 343d, 367, 368, 370a~d, 370f | 10 | README KO/EN, `plugin.json` 1.5.0, `ci.yml` 70케이스·21스위트, 라우팅 문구, 어댑터 추가 가이드 |
| E2E-D17 | 339a, 352d·e, 370e, 381, 395 | (별도 측정) | `--regression`: `java -version` 17.x → `run_tests.py` 70/70 → `run_selftests.py` 21/21 + 세 스위트 SKIP 0 → tree-sitter 없는 venv 21/21 → compileall → `lint.missing_targets` → 추출 커밋 순서 → 3a·2차·1차 부분집합. 독립 단계는 모두 실행하고(fail-fast 없음) JDK 17이 아닐 때만 Java 필요 단계를 건너뛴다. 스위트별 check 수는 부록 C 기준선 이상이어야 한다(REQ-381e). 하위 E2E는 명시적 RUN_ID로 돌리고 세션 누수 점검에 포함한다 |

예산 합계는 1470초이고 `--all` 상한은 1500초다. 첫 측정 뒤 1회, 2400초까지만 올릴 수 있다(REQ-386은 분모에 남는다). `--all` 끝에 케이스별 실측과 예산을 함께 출력한다. 시각 회피 대기는 예산 시계에서 제외하고 `INFO`로 따로 남긴다. SIGTERM을 받으면 exit 143으로 종료하며 `finally`의 teardown이 돈다.

## diagnostic 테스트 명세

소스는 이후 task(고정 산출물 생성)에서 만든다. 위치는 `src/test/java/com/example/dbjob/blackbox/diagnostic/`이고, 하네스의 검증 대상 선택자(`blackbox_tests`)는 이 디렉터리를 제외한다.

| 클래스 | 태그 | 계약 |
|---|---|---|
| `HeartbeatFirstRunDiagnosticTest` | `diagnostic` | settle-daily 인스턴스에서 주차 전에 heartbeat 행의 원래 `scheduledAt`과 컨테이너 기동 시각을 읽어 `BBTG_E2E_HEARTBEAT original_scheduled_at=<iso> started_at=<iso>` 출력 |
| `GuardDiagnosticTest` | `diagnostic` | `startInstance` 호출 → 가드 `AssertionError` 메시지("동거 하드코딩 스케줄 …")를 `BBTG_E2E_GUARD <메시지>`로 stdout에 남기고 통과 |
| `LeakSchemaDiagnosticTest` | `diagnostic` | `TestSchema.create` 후 `close()` 없이 종료 |
| `SigintMarkerDiagnosticTest` | `sigint-diagnostic` | 인스턴스 running·스키마 생성 뒤 `BBTG_E2E_MARK ready` 출력 후 60초 대기 |

## 누수 점검 (REQ-385)

종료 직전에 이 세션이 쓴 RUN_ID 집합(`SESSION_RUN_IDS`)과 기록한 compose 프로젝트(`SESSION_PROJECTS`)만 본다: `docker ps -a --filter label=bbtg.run=<RUN>` 0건, `docker compose ls -a`에 해당 프로젝트(프로브 하위 프로젝트 포함, 이름 접두 일치) 0건, `SHOW DATABASES LIKE 'dbjobdb\_T<RUN>%'` 0건. 세션 전부터 있던 자원은 세지도 지우지도 않는다. 남은 컨테이너·스키마는 FAIL로 기록하고 정리한다.

## 한계

- 고정 산출물이 계약을 만족하는지 검증한다. LLM이 테스트를 생성하는 과정 자체는 검증하지 않는다.
- 테스트 메서드 이름(`success_settleDaily` 등)은 고정 산출물 생성 후 실제 이름에 맞춰 보정할 수 있으나, 단언 약화는 금지한다.
- batch-map은 진입점당 isolation이 하나라서 D8의 isolated 집계 테스트는 serialized 클래스와 별도 호출(같은 D8·같은 RUN_ID)로 돌린다.
- PostgreSQL 런타임은 검증하지 않는다(가짜 docker selftest만, REQ-394).
