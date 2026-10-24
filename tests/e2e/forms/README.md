# 배치 실행 형태 확장 4a·4b·4c E2E (`tests/e2e/forms/run_e2e.py`)

4a spec §12.3의 E2E-F1·F2·F6·F11·F12·F13, 4b spec §14.3의 E2E-F3·F5·F7·F8·F10(+ F1·F2·F11·F12 확장), 4c spec §12.2의 E2E-F9(+ F1·F11·F12 확장) 수용 테스트다. 외부 루프 테스트이므로 구현이 끝나기 전에는 FAIL(red)이 정상이며, 단언을 약화하지 않는다.

## 전제

- Docker, JDK 17, Maven. JDK 경로는 `BBTG_E2E_JAVA_HOME`으로 바꿀 수 있다(기본: corretto-17.0.18).
- 호스트 포트 MySQL 13307, WireMock 9091을 쓴다. 다른 E2E(`tests/e2e/*/run_e2e.py`)와 동시에 실행하지 않는다.
- 같은 RUN_ID가 필요하면 `BBTG_E2E_RUN_ID`를 지정한다.

## 실행

```bash
python3 tests/e2e/forms/run_e2e.py --self-check          # Docker 불필요, 순수 함수 검사
python3 tests/e2e/forms/run_e2e.py --all                 # F1 F2 F3 F5 F6 F7 F8 F9-CU…F9-STATIC F10 F11 F12
python3 tests/e2e/forms/run_e2e.py --case E2E-F9-HR      # 4c 앱 하나만 (E2E-F9 = 여섯 앱 케이스 전부)
python3 tests/e2e/forms/run_e2e.py --regression          # F13 (전체 회귀)
python3 tests/e2e/forms/run_e2e.py --case E2E-F1 --case E2E-F12
python3 tests/e2e/forms/run_e2e.py --all --keep          # 스크래치 작업공간을 지우지 않음
```

`--case` 값: `E2E-F1`, `E2E-F2`(F2b 포함), `E2E-F3`, `E2E-F5`, `E2E-F6`, `E2E-F7`, `E2E-F8`, `E2E-F9`(= 아래 여섯 개), `E2E-F9-CU`, `E2E-F9-C4J`, `E2E-F9-HR`, `E2E-F9-HRC`, `E2E-F9-OS`, `E2E-F9-STATIC`, `E2E-F10`, `E2E-F11`, `E2E-F12`(= `docs_check`), `E2E-F13`. 결과는 `.bbtg/artifacts/e2e/forms-<ts>.json`에 남는다.

## 케이스와 REQ

| 케이스 | 내용 | 주요 REQ |
|---|---|---|
| E2E-F1 | 분류(Docker 불필요): 기존 4 fixture 골든, spring-batch-plain F2 행, springboot-resident F6a 행, forms-static 10앱 사유, plain-java. 4b: 신규 fixture 5종의 `--list` 행과 진입점별 batch-map(`F4B_EXPECT` — runtime·form·kind·`trigger.kind`·`quartz.sched_name`·`injection.mode`·`readiness.kind`·`file_stem` 고유성), forms-static 4b 11앱 | REQ-501a/b/c, 502a/b, 503a, 504a/d2/e2, 505a, 510a/b, 511c/d, 512b, 513a, 514a/c, 515a, 520b/c, 521a, 541b, 542a/c, 594a. 4c: java-cron-main 7앱 행(`F4C_EXPECT` — runtime·form·kind·scheduler·lifecycle·`trigger.kind`·`injection.mode`·`readiness.kind`·`file_stem`, `F4C_REASONS`) — REQ-502c, 516, 534e |
| E2E-F2 | F2 실행: 클래스패스 해석, `--probe-forms`(4b: `strictExport`가 `overlay_file` 폴백으로 `verified:true`, `--list` 사유 없음, `StrictExportBatchBlackBoxTest` green), 프로브 자원 정리, 테스트 green, run record, 비밀번호 비노출, JaCoCo, overlay 제거, WireMock 접두, 샌드박스 격리, F2b(`-Pshaded` runnable_jar) | REQ-521a, 522~526, 525d, 530, 540, 541, 550, 551, 553, 595a |
| E2E-F3 | spring-quartz-plain(F3): `--build-agent`, settle 재정의(`assertFiredWithin`), archive nudge, purge agent(`BBTG_AGENT quartz sched=purgeScheduler action=fire keys=purge.purgeJob result=ok`), schedA·schedB green + 독립 관측(schedA만 nudge → `report_a` ≥ 1, `report_b` 0), 실패 시나리오, 준비 신호, 기본 스키마 불변, 진단 2종(`SUT readiness timeout` + `Full thread dump`, `SUT startup failed`), 소스 무수정, 누수 | REQ-520a/b/d/e, 525b, 531a/c/d/e, 536a, 540a/d, 542a, 535a, 595a |
| E2E-F5 | java-quartz(F5): heartbeat agent(start 먼저), ledger nudge(`via=overlay_file`, overlay 삭제), 실패 시나리오, 샌드박스 TCP 대조 | REQ-504d2, 512a/b, 524a, 526d, 531a/d, 536a, 540a |
| E2E-F7 | springboot-executor(F7): PollService 재정의 + `/t/<tid>/poll`, AuditTimer agent + 독립 관측(W_R 30초 안 정확히 1회), ReportScheduler agent, MetricsConfig 재정의, TickConfig `trigger_unavailable:`, R-F3 음성 사본 | REQ-514a~d, 533a/b/c, 541a, 552a |
| E2E-F8 | java-executor(F8): via 3종(`jvm_sysprop`·`env`·`overlay_file`), `Main#main@4` agent + WireMock `/cleanup`(접두 없음) + `@ResourceLock("bbtg.wiremock.host:legacy-partner:8080")`, 536b·536c 대조군·실패, `IgnoreMainMainScheduledBlackBoxTest` 진단 `override not effective`, JaCoCo exec, 누수 | REQ-515a/b, 521a, 523b, 524b, 525b, 533a/b, 536b/c, 541b, 595a |
| E2E-F9-CU | java-cron-main/cron-utils(F9): 설정 크론(`report.cron`) 재정의·하드코딩 `0 2 * * *` `cronutils_fire` green, 실패(전파 → 중단)·대조군, 독립 관측(테스트 밖 agent 실행 — `settle_result` 창 안 정확히 1, 매분 동거 `audit_log` 65초 동안 0), externalized `report@0`은 실패 케이스 없이 plan notes(R-6) | REQ-533c, 534a/b, 536d, 542a, 535a, 595a |
| E2E-F9-C4J | java-cron-main/cron4j: `PURGE_CRON`(env) 재정의·`cron4j_fire` green(세 엔트리 중 둘 이상), 실패(계속)·대조군, 독립 관측(`archive_log` 정확히 1, 매분 동거 `c4j_audit_log` 0) | REQ-533c, 534a/b, 536d, 542a |
| E2E-F9-HR | java-cron-main/hand-rolled: 시계 이동(`clockShift_close`) green, 실패(전파)·대조군, 시계 원복 독립 관측(agent 없이 기동한 하트비트 `started_at` = 호스트 UTC ±5분), `ClockNotEffectiveDiagnosticTest`(범위 밖 `agent.clock.scope` 사본 → `clock shift not effective: no app-scope time read`) | REQ-534c, 536d, 537a/b/c |
| E2E-F9-HRC | java-cron-main/hand-rolled-config: 설정 시각(`close.time`) 재정의 green, 잡힌 예외라 실패 케이스 없음 + plan notes | REQ-534c, 536d |
| E2E-F9-OS | java-cron-main/one-shot: `--probe-forms`, 1회 실행 green + 종료 코드, `db_per_test`, `BATCH_` 테이블 없음, 기본 스키마 불변, run record `exit_code` [0, 2]·`schema_tables`(DROP 직전 테이블 목록)에 `BATCH_` 없음, 실패(exit 2 + 롤백) | REQ-534d, 536d, 540a |
| E2E-F9-STATIC | java-cron-main/cron-expression(runtime spring, form unknown)·cron-unsupported(`trigger_unavailable:` 2행) — `--list`만 | REQ-502c, 534e |
| E2E-F10 | forms-mixed: 판정(`coexisting_conflict:`·`cohabitants_uncontrolled`·agent), CleanupJob·StatsPoller 테스트 green | REQ-502b, 542a/b/c |
| E2E-F6 | F6a 실행: build-override, probe-startup, 세 상주 루프 관측, 동거 무력화, 독립 관측, 컨테이너 누수 0, 진단 테스트 실패 메시지 | REQ-532a/b/c, 522a/b, 542a, 553a |
| E2E-F11 | 고정 예제(4a f2·f6a, 4b f3·f5·f7·f8·f10, 4c `examples/forms/f9/<app>` 다섯 앱 — 상주형 scheduled·1회 실행형 batch 프로파일)가 check-test-code와 plan-tests를 통과, 지원 클래스 = 현재 템플릿(`common_lib/java_templates` 포함), R-F1/R-F2/R-F3/R-F4 음성 사례 | REQ-541b, 550b, 552a/b, 571a |
| E2E-F12 | 문서·README 표 KO/EN 일치(F3·F5·F7·F8·F9 행 "지원"), plugin 버전·수치(`tests/expected_counts.py`), README fixture 표 = `run_tests.py` `FIXTURES`(제외 집합 `README_FIXTURE_EXCLUDES`·`FIXTURE_KEY_EXCLUDES`), `docs/batch-forms.md`, lint, 라우팅 표 | REQ-570a/b, 580a/b, 581a |
| E2E-F13 | 전체 회귀: `run_tests.py`·`run_selftests.py` 전부 통과(기대 수치는 `tests/expected_counts.py` — 없으면 FAIL), compileall, 기존 4 E2E `docs_check` | REQ-581b, 590a~593a, 594a |

## 예산

`--all` 합계 1800초만 강제한다(REQ-596a). 케이스별 `CASE_BUDGET`(f1 10, f2 90, f6 210, f11 10, f12 10초, 4b f3 240, f5 180, f7 240, f8 300, f10 180초)은 참고값이며 결과에 INFO 줄로만 남는다. 값은 아래 첫 `--all` 실측(2026-10-21, macOS·Docker Desktop, 이미지·Maven 의존성 캐시됨)의 약 1.5배를 10초 단위로 올린 것이다. 부분 단계 시한(`sh()`)은 케이스 상한이 아니라 남은 전체 예산(`BUDGET - 경과`, 최소 `SH_MIN_TIMEOUT` 30초)으로 잘린다. 그래서 콜드 캐시에서 한 케이스가 참고값을 넘어도 전체 1800초 안이면 실패하지 않는다. 케이스 뒤 `compose down`은 예산과 무관한 고정 시한(`DOWN_TIMEOUT` 300초)을 쓴다. `--regression`(F13)은 예산 대상이 아니라 각 단계의 기본 시한을 그대로 쓴다.

| 케이스 | 실측(초) | `CASE_BUDGET`(초) |
|---|---|---|
| f1 | 5 | 10 |
| f2 | 59 | 90 |
| f6 | 136 | 210 |
| f11 | 2 | 10 |
| f12 | 0 | 10 |
| f3·f5·f7·f8·f10 | 실측 전 | 240·180·240·300·180 (첫 green 실측 뒤 1.5배로 갱신) |
| 합계(`E2E-ALL total`) | 202(4a) | 1800 (REQ-596a, 강제) |

4b 케이스 합계 실측이 1500초를 넘으면 4b spec §14.3대로 보고하고 `--all`을 4a·4b 두 묶음으로 나눌지 정한다.

4c E2E-F9는 앱별 케이스로 나눈다(F-I3 Ruling). 모든 F9 inspect 호출은 `--fire-lead <selector>=10`(분 단위 창 100초)이고 JUnit 병렬은 끈다(`--batch-parallelism 1`). `CASE_BUDGET` 시작값은 예상 소요의 1.5배다: f9-cu 450·f9-c4j 420·f9-hr 240·f9-hrc 210·f9-os 150·f9-static 20초(예상 합계 ≈ 990초 — 4b `--all` 638초와 합쳐 1800초 판정은 Task 18 실측).

## 정리 범위

모든 종료 경로(예외·시그널 포함)에서 아래 자기 자원만 정리하고, 마지막에 누수 0을 검사한다.

- RUN_ID 라벨(`bbtg.run=<RUN_ID>`) 컨테이너와 이 세션이 만든 compose 프로젝트(`down -v --remove-orphans`)
- 프로브 컨테이너(`bbtg.run`이 아니라 `bbtg.probe=<schema>`·`bbtg.probe.run=<RUN_ID>` 라벨) — `label=bbtg.probe`를 조회해 이 세션 RUN_ID 것만 누수로 센다
- 프로브 스키마·계정 `bbtg_probe_<run12>_<nonce>`와 정리 레지스트리 `.bbtg/artifacts/test-env/probe-resources/`
- overlay 디렉터리 `docker/bbtg-overlay/T<RUN_ID>*`, `PROBE-*`
- agent 설정 `docker/bbtg-agent-cfg/T<RUN_ID>*`(4b)
- 독립 관측 스키마 `bbtg_e2e_obs_<RUN_ID>`·`bbtg_e2e_obs{a,p,x}_<RUN_ID>`와 컨테이너 `bbtg-<RUN_ID>-obs`·`bbtg-<RUN_ID>-obs{a,p,x}`
- 4c 독립 관측: 컨테이너 `bbtg-e2e-f9-<app>-<RUN_ID>-<n>`(`docker run --rm --label bbtg.run=<RUN_ID>` — `--self-check`가 라벨 누락을 정적으로 잡는다), 스키마 `bbtg_e2e_f9obs<n>_<RUN_ID>`, agent 설정 `docker/bbtg-agent-cfg/T<RUN_ID>obs<n>.properties`, overlay `docker/bbtg-overlay/T<RUN_ID>obs<n>/`, 진단용 batch-map 사본 `hr-main-close-diag.json`. 케이스 끝에 테스트 스키마(`*_t<RUN_ID>*`)·프로브 라벨 잔존도 센다

`docker system prune`, 전체 컨테이너 삭제, 넓은 `pkill`은 쓰지 않는다.

## 실패 판정

F6·F3·F8 진단 테스트는 surefire 보고서(`target/surefire-reports/TEST-*.xml`)의 실패 메시지를 정규식으로 본다.

- 미관측: `resident effect not observed within \d+s`
- SUT 조기 종료: `SUT exited before effect \(exit \d+\)`
- 4b 준비 시한 초과: `SUT readiness timeout`(+ 로그 `Full thread dump`)
- 4b 기동 실패: `SUT startup failed`
- 4b 재정의 무효: `override not effective`
- 4c 시계 이동 미적용: `clock shift not effective: no app-scope time read (scope=<..>)`
