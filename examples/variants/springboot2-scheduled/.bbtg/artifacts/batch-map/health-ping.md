# health.ping Batch Map

- kind: quartz_job
- source_file: ${WORK_DIR}/springboot2-scheduled/src/main/java/com/example/settle/quartz/QuartzConfig.java
- file_stem: health-ping
- start_method: com.example.settle.quartz.HealthPingJob.execute (async=False, transactional=False)

## 트리거

| 항목 | 값 |
|---|---|
| kind | quartz.jdbc |
| attribute | cron |
| value | 0 0 4 * * ? |
| property | - |
| default | - |
| zone | - |
| prefer | inject |
| paths | inject, jdbc_nudge |
| property_path | unsupported |
| unsupported_reason | 트리거 cron 하드코딩(0 0 4 * * ?) |
| extra_await_seconds | 0 |

## Quartz

| 항목 | 값 |
|---|---|
| job_key | health.ping |
| job_class | com.example.settle.quartz.HealthPingJob |
| job_class_kind | Job |
| trigger_key | health.pingTrigger |
| cron | 0 0 4 * * ? |
| cron_property | - |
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
| quartz_job | settle.nightly | quartz.jdbc | - | - | quartz |

## 병렬 격리 판정

- verdict: shared_scan
- 테이블 RATE_CACHE: insert
- 근거: JobParameters 없음 — 데이터 범위를 한정할 수 없어 shared_scan

## 경고

- 없음
