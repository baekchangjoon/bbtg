# purgeScheduler/purge.purgeJob Batch Map

- kind: quartz_job
- source_file: /private${TMPDIR}
- file_stem: purge-purge-job-purge-scheduler
- start_method: com.example.sq.PurgeJob.execute (async=False, transactional=False)

## 트리거

| 항목 | 값 |
|---|---|
| kind | quartz.ram |
| attribute | cron |
| value | 0 0 3 * * ? |
| property | - |
| default | - |
| zone | - |
| prefer | property |
| paths | agent |
| property_path | unsupported |
| unsupported_reason | - |
| extra_await_seconds | 0 |

프로퍼티 경로 overrides:

- `--quartz.settle.cron=0 0 0 1 1 ? 2099`

## Quartz

| 항목 | 값 |
|---|---|
| job_key | purge.purgeJob |
| job_class | com.example.sq.PurgeJob |
| job_class_kind | Job |
| trigger_key | purge.purgeTrigger |
| cron | 0 0 3 * * ? |
| cron_property | - |
| job_store_type | ram |
| table_prefix | QRTZ_ |
| clustered | False |
| datasource | - |

## 비 Boot Quartz

| 항목 | 값 |
|---|---|
| sched_name | purgeScheduler |
| sched_name_source | bean_name |
| scheduler_bean | purgeScheduler |
| config_file | - |
| idle_wait_ms | - |
| registered_after_start | False |
| site | - |

- runtime_main: com.example.sq.QuartzApp (annotation_context)
- readiness: agent_marker = BBTG_AGENT quartz sched=purgeScheduler action=fire keys=purge.purgeJob result=ok
- injection.mode: agent

재정의(overrides):

- `db.password` role=db_password via=jvm_sysprop
- `db.url` role=db_url via=jvm_sysprop
- `db.user` role=db_user via=jvm_sysprop
- `quartz.settle.cron` role=cohabitant_schedule via=overlay_file

- agent quartz sched=purgeScheduler fire=purge.purgeJob pause=-
- agent quartz sched=archiveSched fire=- pause=archive.archiveJob
- agent quartz sched=schedA fire=- pause=report.dailyReport
- agent quartz sched=schedB fire=- pause=report.dailyReport

동거 작업:

| name | form | controllable | via |
|---|---|---|---|
| archiveSched/archive.archiveJob | F3 | True | agent |
| schedA/report.dailyReport | F3 | True | agent |
| schedB/report.dailyReport | F3 | True | agent |
| settleScheduler/settle.settleJob | F3 | True | override |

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
- 테이블 PURGE_LOG: insert
- 근거: JobParameters 없음 — 데이터 범위를 한정할 수 없어 shared_scan

## 경고

- 없음
