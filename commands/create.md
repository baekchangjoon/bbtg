---
description: 대상 Controller/API, Spring Batch Job/Runner, @Scheduled/Quartz 작업, @KafkaListener/@RabbitListener 리스너 또는 JobRunr/db-scheduler 잡에 대한 Black-Box Integration Test 생성 (테스트 코드 + SQL + WireMock 스텁)
argument-hint: <Controller/Job/Runner/Scheduler/Listener/DB 잡 파일 경로 또는 API·Job 설명>
---

bbtg 플러그인으로 다음 대상에 대한 Black-Box Integration Test를 생성하라.

대상: $ARGUMENTS

## 파이프라인 라우팅 (먼저 판정)

| 판정 순서 | 조건 | 사용할 스킬 |
|---|---|---|
| 1 | 대상 파일에 `@RestController`/`@Controller`가 있으면 → `generate-tests` | `generate-tests` |
| 2 | 없으면 **항상** `python3 $CLAUDE_PLUGIN_ROOT/skills/inspect-batch/cli.py --path . --list`를 먼저 실행(정적 분석이라 수 초)해, 대상이 `entry_points`에 등재돼 있는지와 그 kind를 본다 | (아래 3~8행) |
| 3 | 등재 kind가 `batch_job`/`runner`만 → `generate-batch-tests` | `generate-batch-tests` |
| 4 | 등재 kind가 `scheduled_method`/`quartz_job`만 → `generate-scheduled-tests` | `generate-scheduled-tests` |
| 5 | 등재 kind가 `message_listener`만 → `generate-listener-tests` (JMS/SQS 리스너는 `generation: unsupported`로 보고만 한다) | `generate-listener-tests` |
| 6 | 등재 kind가 `db_job`만 → `generate-dbjob-tests` (JobRunr·db-scheduler 잡. `generation: unsupported` 진입점은 사유만 보고한다) | `generate-dbjob-tests` |
| 7 | 둘 이상 섞여 있으면(배치와 스케줄이 둘 다 등재된 경우 포함: 두 지시서를 모두 수행) → 배치 → 스케줄 → 리스너 → db_job 순서로 해당 지시서를 수행하되, pre-step(compose·DDL·override.jar·probe)은 1회만 수행한다. `override.jar`는 마지막 단계 실행기(`run-dbjob-tests --build-override`)로 빌드한다 | `generate-batch-tests` → `generate-scheduled-tests` → `generate-listener-tests` → `generate-dbjob-tests` |
| 8 | 어느 쪽도 아니거나 Controller와 공존하면 → **사용자에게** 어느 파이프라인을 쓸지 확인한다 | (확인 후 결정) |

- 캐시된 `batch-map/index.json`은 라우팅 판정에 쓰지 않는다(stale 위험). 매번 `inspect-batch --list`를 새로 실행한다.
- 판정된 스킬의 파이프라인(`generate-tests`는 Step 0 → 6, `generate-batch-tests`·`generate-scheduled-tests`는 Pre-Step → B0 → B6, `generate-listener-tests`는 Pre-Step → L0 → L6, `generate-dbjob-tests`는 Pre-Step → D0 → D6)을 순서대로 수행하고, 테스트 코드·setup/teardown SQL·WireMock 스텁을 함께 산출하라.
