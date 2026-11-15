# settleScheduler/settle.settleJob Batch Map

- kind: quartz_job
- source_file: /private${TMPDIR}
- file_stem: settle-settle-job-settle-scheduler
- start_method: com.example.sq.SettleJob.execute (async=False, transactional=False)

## 트리거

| 항목 | 값 |
|---|---|
| kind | quartz.ram |
| attribute | cron |
| value | ${quartz.settle.cron} |
| property | quartz.settle.cron |
| default | - |
| zone | - |
| prefer | property |
| paths | property |
| property_path | supported |
| unsupported_reason | - |
| extra_await_seconds | 0 |

프로퍼티 경로 overrides:

- `--quartz.settle.cron=${FIRE_CRON_QUARTZ}`

## Quartz

| 항목 | 값 |
|---|---|
| job_key | settle.settleJob |
| job_class | com.example.sq.SettleJob |
| job_class_kind | Job |
| trigger_key | settle.settleTrigger |
| cron | ${quartz.settle.cron} |
| cron_property | quartz.settle.cron |
| job_store_type | ram |
| table_prefix | QRTZ_ |
| clustered | False |
| datasource | - |

## 비 Boot Quartz

| 항목 | 값 |
|---|---|
| sched_name | settleScheduler |
| sched_name_source | bean_name |
| scheduler_bean | settleScheduler |
| config_file | - |
| idle_wait_ms | - |
| registered_after_start | False |
| site | - |

- runtime_main: com.example.sq.QuartzApp (annotation_context)
- readiness: log_literal = quartz app context started
- injection.mode: agent

재정의(overrides):

- `db.password` role=db_password via=jvm_sysprop
- `db.url` role=db_url via=jvm_sysprop
- `db.user` role=db_user via=jvm_sysprop
- `partner.base-url` role=base_url via=jvm_sysprop
- `quartz.settle.cron` role=schedule via=overlay_file

- agent quartz sched=archiveSched fire=- pause=archive.archiveJob
- agent quartz sched=purgeScheduler fire=- pause=purge.purgeJob
- agent quartz sched=schedA fire=- pause=report.dailyReport
- agent quartz sched=schedB fire=- pause=report.dailyReport

동거 작업:

| name | form | controllable | via |
|---|---|---|---|
| archiveSched/archive.archiveJob | F3 | True | agent |
| purgeScheduler/purge.purgeJob | F3 | True | agent |
| schedA/report.dailyReport | F3 | True | agent |
| schedB/report.dailyReport | F3 | True | agent |

## 주입(injection)

- supported: None
- hint: None
- launcher_class: -
- loader_path: -
- boot_version: None

## 격리

- mode: db_per_test
- supported: True
- components: business={'url_key': 'db.url', 'user_key': 'db.user', 'password_key': 'db.password', 'via': 'jvm_sysprop', 'bean': 'dataSource'}
- ddl_strategy: None
- schema_template: -

## 동거 작업

| kind | name | trigger | cron | zone | cron_dialect |
|---|---|---|---|---|---|

## 병렬 격리 판정

- verdict: shared_scan
- 테이블 SETTLE_INPUT: read
- 테이블 SETTLE_RESULT: insert
- 테이블 SETTLE_ERROR: insert
- 근거: JobParameters 없음 — 데이터 범위를 한정할 수 없어 shared_scan

## 경고

- 없음
