---
description: 대상 Controller/API, Spring Batch Job/Runner, @Scheduled/Quartz 작업, @KafkaListener/@RabbitListener 리스너, JobRunr/db-scheduler 잡 또는 순수 Java main 크론(cron-utils·cron4j·시각 비교 루프·1회 실행형)에 대한 Black-Box Integration Test 생성 (테스트 코드 + SQL + WireMock 스텁)
argument-hint: <Controller/Job/Runner/Scheduler/Listener/DB 잡 파일 경로 또는 API·Job 설명>
---

bbtg 플러그인으로 다음 대상에 대한 Black-Box Integration Test를 생성하라.

대상: $ARGUMENTS

## 파이프라인 라우팅 (먼저 판정)

| 판정 순서 | 조건 | form · runtime | 사용할 스킬 |
|---|---|---|---|
| 1 | 대상 파일에 `@RestController`/`@Controller`가 있으면 → `generate-tests` | — | `generate-tests` |
| 2 | 없으면 **항상** `python3 $CLAUDE_PLUGIN_ROOT/skills/inspect-batch/cli.py --path . --list`를 먼저 실행(정적 분석이라 수 초)해, 대상이 `entry_points`에 등재돼 있는지와 그 kind·form·runtime을 본다 | — | (아래 3~8행, 4b행) |
| 3 | 등재 kind가 `batch_job`/`runner`만 → `generate-batch-tests` | F1·F1r(boot), F2(spring — 생성 전 `run-batch-job --probe-forms`) | `generate-batch-tests` |
| 4 | 등재 kind가 `scheduled_method`/`quartz_job`/`resident_loop`만 → `generate-scheduled-tests` | F4·F6b·F6c·F6a(boot) | `generate-scheduled-tests` |
| 4b | 등재 kind가 `quartz_job`(runtime `spring`/`plain`) 또는 `executor_task` → `generate-scheduled-tests`의 "4b" 절 | F3(spring Quartz)·F5(plain Quartz)·F7(boot Timer·Executor·TaskScheduler)·F8(plain Timer·Executor) | `generate-scheduled-tests` |
| 4c | 등재 kind가 `cron_main`(F9 순수 Java `main` 크론) — `lifecycle`로 가른다 | 상주형(`resident`: cron-utils·cron4j·hand_rolled) → `generate-scheduled-tests`의 "4c" 절·`*ScheduledBlackBoxTest`, 1회 실행형(`terminating`: `one_shot`) → `generate-batch-tests`의 "4c" 절·`*BatchBlackBoxTest` | F9(plain) | `generate-scheduled-tests` / `generate-batch-tests` |
| 5 | 등재 kind가 `message_listener`만 → `generate-listener-tests` (JMS/SQS 리스너는 `generation: unsupported`로 보고만 한다) | ext(boot) | `generate-listener-tests` |
| 6 | 등재 kind가 `db_job`만 → `generate-dbjob-tests` (JobRunr·db-scheduler 잡. `generation: unsupported` 진입점은 사유만 보고한다) | ext(boot) | `generate-dbjob-tests` |
| 7 | 둘 이상 섞여 있으면(배치와 스케줄이 둘 다 등재된 경우 포함: 두 지시서를 모두 수행) → 배치 → 스케줄 → 리스너 → db_job 순서로 해당 지시서를 수행하되, pre-step(compose·DDL·override.jar·probe)은 1회만 수행한다. `override.jar`는 마지막 단계 실행기(`run-dbjob-tests --build-override`)로 빌드한다 | — | `generate-batch-tests` → `generate-scheduled-tests` → `generate-listener-tests` → `generate-dbjob-tests` |
| 8 | 어느 쪽도 아니거나 Controller와 공존하면 → **사용자에게** 어느 파이프라인을 쓸지 확인한다 | — | (확인 후 결정) |

- `runtime`이 `spring`/`plain`인 진입점(F2)이 있으면 생성 전에 `prepare-test-env --resolve-classpath` → `run-batch-job --probe-forms` → `inspect-batch --job <이름>` 재실행을 하고, `probe.verified == true`인 진입점만 생성한다. Gradle 빌드(`build_unsupported:`)나 MySQL/MariaDB 밖 방언(`dialect_unsupported:`)은 4a 범위 밖이라 생성하지 않는다.
- 4b 상주형(F3·F5·F8 비 Boot, F7 Boot)은 생성 전에 다음을 한다: 비 Boot면 `mvn -q -DskipTests package` → `prepare-test-env --resolve-classpath`(F7은 2차 Pre-Step·`run-scheduled-job --build-override --probe-startup`). 진입점별 batch-map은 `inspect-batch --quartz "<SCHED_NAME>/<group>.<name>"`·`--executor "<FQN>#<method>@<k>"`로 만든다. `readiness_unknown:`이면 `--readiness-marker <선택자>=<리터럴>`로 준비 로그를 지정하고 다시 분석한다. batch-map `injection.mode == "agent"`가 하나라도 있으면 **`run-scheduled-job --build-agent`**를 실행 전 사전 단계로 한 번 수행한다(`--build-override`·`--probe-startup`과 함께 줄 수 있다).
- 4c `cron_main`(F9 순수 Java `main` 크론) 진입점은 선택자 `cron <main FQN>#<method>@<k>`(예: `cron com.example.cu.ReportMain#settle@2`, k = 같은 `main` 안 등록 순서 0부터)로 가리킨다. batch-map은 `inspect-batch --cron-main "<main FQN>#<method>@<k>"`로 만들고, `derive-test-data --entry`·`scan-test-assets --entry`에 같은 선택자를 준다. `plan-tests`는 상주형(`lifecycle: resident`)이면 `--entry-kind scheduled`, 1회 실행형(`terminating`)이면 `--entry-kind batch`로 부른다(어긋나면 exit 2).
- 4c 사전 단계: 하드코딩 크론·시계 이동·동거 크론 억제는 batch-map `injection.mode == "agent"`이므로 실행 전 **`run-scheduled-job --build-agent`**를 한 번 수행한다. 1회 실행형 `cron_main`은 F2처럼 생성 전에 `run-batch-job --probe-forms`로 주입 실효를 확인한다(`probe.verified == true`만 생성). 시계 이동 케이스(`clockShift_`)는 앱이 쓴 시각 컬럼을 실제 시각과 비교하는 단언을 만들지 않는다(`generate-scheduled-tests`의 "시계 이동 테스트" 규칙).
- `generation: unsupported` 진입점은 생성하지 않고, 건너뛴 진입점 목록과 사유(`generation_reasons`)를 사용자에게 보고한다.
- 캐시된 `batch-map/index.json`은 라우팅 판정에 쓰지 않는다(stale 위험). 매번 `inspect-batch --list`를 새로 실행한다.
- 판정된 스킬의 파이프라인(`generate-tests`는 Step 0 → 6, `generate-batch-tests`·`generate-scheduled-tests`는 Pre-Step → B0 → B6, `generate-listener-tests`는 Pre-Step → L0 → L6, `generate-dbjob-tests`는 Pre-Step → D0 → D6)을 순서대로 수행하고, 테스트 코드·setup/teardown SQL·WireMock 스텁을 함께 산출하라.
