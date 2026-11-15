# settle.nightly Batch Map

- kind: quartz_job
- source_file: ${WORK_DIR}/springboot2-scheduled/src/main/java/com/example/settle/quartz/QuartzConfig.java
- file_stem: settle-nightly
- start_method: com.example.settle.quartz.NightlyReportJob.executeInternal (async=False, transactional=False)

## 트리거

| 항목 | 값 |
|---|---|
| kind | quartz.jdbc |
| attribute | cron |
| value | ${app.quartz.cron} |
| property | app.quartz.cron |
| default | - |
| zone | - |
| prefer | inject |
| paths | inject, property, jdbc_nudge |
| property_path | supported |
| unsupported_reason | - |
| extra_await_seconds | 0 |

프로퍼티 경로 overrides:

- `--app.quartz.cron=${FIRE_CRON_QUARTZ}`
- `--spring.batch.job.enabled=false`
- `--app.rate.delay=PT24H`
- `--app.rate.initial=PT24H`
- `--app.report.cron=-`
- `--app.settle.cron=-`

## Quartz

| 항목 | 값 |
|---|---|
| job_key | settle.nightly |
| job_class | com.example.settle.quartz.NightlyReportJob |
| job_class_kind | QuartzJobBean |
| trigger_key | settle.nightlyTrigger |
| cron | ${app.quartz.cron} |
| cron_property | app.quartz.cron |
| job_store_type | jdbc |
| table_prefix | QRTZ_ |
| clustered | False |
| datasource | primary |

## 주입(injection)

- supported: True
- hint: boot-maven-plugin
- launcher_class: org.springframework.boot.loader.PropertiesLauncher
- loader_path: /bbtg,BOOT-INF/classes,BOOT-INF/lib
- boot_version: 2.7.18

## 격리

- mode: db_per_test
- supported: True
- components: primary=spring.datasource, quartz=primary, shedlock=primary
- ddl_strategy: files
- schema_template: settledb_${TID}
- ddl: docker/init-db/00-init-schema.sql, docker/init-db/02-shedlock.sql, docker/init-db/03-quartz-mysql.sql

## 동거 작업

| kind | name | trigger | cron | zone | cron_dialect |
|---|---|---|---|---|---|
| scheduled_method | com.example.settle.schedule.CleanupScheduler#purgeExpired | scheduled.hardcoded | 0 0 3 * * * | - | spring |
| scheduled_method | com.example.settle.schedule.RateRefresher#refresh | scheduled.externalized | - | - | spring |
| scheduled_method | com.example.settle.schedule.ReportMailer#sendAsync | scheduled.externalized | - | - | spring |
| scheduled_method | com.example.settle.schedule.SettleScheduler#settleDaily | scheduled.externalized | - | - | spring |
| quartz_job | health.ping | quartz.jdbc | 0 0 4 * * ? | - | quartz |

## 병렬 격리 판정

- verdict: shared_scan
- 테이블 REPORT: insert
- 근거: JobParameters 없음 — 데이터 범위를 한정할 수 없어 shared_scan

## 경고

- 없음
