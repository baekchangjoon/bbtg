# java-cron-main fixture

F9(순수 Java `main` 크론) 판정을 검증하는 fixture. 하위 앱 7개, 각자 Maven 단일 모듈(Java 17).
빌드: `mvn -q -B -DskipTests package -f tests/java-cron-main/<app>/pom.xml`.
각 앱 `src/main/resources/schema.sql`이 효과 테이블 DDL이다. 엔트리 이름은 `<main FQN>#<작업 메서드>@<k>`(k = 같은 `main` 안 등록 순서, 0부터).

## 앱별 기대 판정 (spec 12.1)

| 앱 | main | 엔트리 | trigger.kind | injection.mode | readiness.kind | lifecycle | 비고 |
|---|---|---|---|---|---|---|---|
| `cron-utils` | `com.example.cu.ReportMain` | `#report@0` | `cronutils.externalized` | agent | log_literal | resident | 설정 크론 `report.cron`이지만 동거 `*_suppress` 때문에 agent. 대상 발화 사이트가 없어(suppress 전용) 준비 신호는 agent_marker가 아니다(T2-b) |
| | | `#audit@1` | `cronutils.hardcoded` | agent | agent_marker | resident | 매분 동거. 대상으로도 행이 나오며 동거 settle·report를 기록 |
| | | `#settle@2` | `cronutils.hardcoded` | agent | agent_marker | resident | `0 2 * * *`, 예외가 `main`으로 전파(exit 1) |
| `cron4j` | `com.example.c4j.Cron4jMain` | `#execute@0` | `cron4j.hardcoded` | agent | agent_marker | resident | `ArchiveTask` `0 3 * * *` |
| | | `#run@1` | `cron4j.externalized` | env `PURGE_CRON` | | resident | `PurgeJob` |
| | | `#run@2` | `cron4j.hardcoded` | agent | agent_marker | resident | 매분 동거 람다 |
| `hand-rolled` | `com.example.hr.HrMain` | `#close@0` | `clock.hardcoded` | agent(clock) | | resident | `LocalTime.of(2,0)` equals, 분 단위, `loop_sleep_ms=1000`, 예외 전파 |
| `hand-rolled-config` | `com.example.hrc.HrcMain` | `#close@0` | `clock.externalized` | overlay_file (`close.time`) | | resident | 예외는 잡힘 -> 실패 케이스 없음 + notes |
| `one-shot` | `com.example.os.ExportMain` | `#export@0` | oneshot | | | terminating | 격리 `db_per_test`, 표식 시 exit 2, 파트너 HTTP 응답 ≥ 300이면 exit 3(`exit_code.mapping` `"3": "System.exit(3)"`) |
| `cron-expression` | `com.example.ce.CeMain` | 1행 | runtime spring, form unknown | | | | `form_unknown: spring CronExpression self-scheduling loop` |
| `cron-unsupported` | `FileCronMain`, `VendorClockMain` | 2행 | `trigger_unavailable:` | | | | `cron4j scheduleFile`, `clock read outside app scope (com.vendor.timeutil.WallClock)` |

`hand-rolled`는 기동 하트비트(`hr_heartbeat.started_at`)에 앱 시계를 기록해 시계 원복을 관측한다(spec 7.4).
