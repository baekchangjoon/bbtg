# schedA/report.dailyReport Batch Map

- kind: quartz_job
- source_file: /private${TMPDIR}
- file_stem: report-daily-report-sched-a
- start_method: com.example.sq.ReportAJob.execute (async=False, transactional=False)

## 트리거

| 항목 | 값 |
|---|---|
| kind | quartz.jdbc |
| attribute | cron |
| value | 0 0 6 * * ? |
| property | - |
| default | - |
| zone | - |
| prefer | property |
| paths | jdbc_nudge |
| property_path | unsupported |
| unsupported_reason | - |
| extra_await_seconds | 0 |

프로퍼티 경로 overrides:

- `--quartz.settle.cron=0 0 0 1 1 ? 2099`

## Quartz

| 항목 | 값 |
|---|---|
| job_key | report.dailyReport |
| job_class | com.example.sq.ReportAJob |
| job_class_kind | Job |
| trigger_key | report.dailyReportTrigger |
| cron | 0 0 6 * * ? |
| cron_property | - |
| job_store_type | jdbc |
| table_prefix | QRTZ_ |
| clustered | False |
| datasource | dataSource |

## 비 Boot Quartz

| 항목 | 값 |
|---|---|
| sched_name | schedA |
| sched_name_source | scheduler_name |
| scheduler_bean | schedA |
| config_file | - |
| idle_wait_ms | 30000 |
| registered_after_start | False |
| site | - |

- runtime_main: com.example.sq.QuartzApp (annotation_context)
- readiness: db_write = {'sched': 'schedA', 'group': 'report', 'name': 'dailyReportTrigger', 'prefix': 'QRTZ_'}
- injection.mode: agent

재정의(overrides):

- `db.password` role=db_password via=jvm_sysprop
- `db.url` role=db_url via=jvm_sysprop
- `db.user` role=db_user via=jvm_sysprop
- `quartz.settle.cron` role=cohabitant_schedule via=overlay_file

- agent quartz sched=archiveSched fire=- pause=archive.archiveJob
- agent quartz sched=purgeScheduler fire=- pause=purge.purgeJob
- agent quartz sched=schedB fire=- pause=report.dailyReport

동거 작업:

| name | form | controllable | via |
|---|---|---|---|
| archiveSched/archive.archiveJob | F3 | True | agent |
| purgeScheduler/purge.purgeJob | F3 | True | agent |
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
- 테이블 REPORT_A: insert
- 근거: JobParameters 없음 — 데이터 범위를 한정할 수 없어 shared_scan

## 경고

- 없음
