# com.example.settle.schedule.RateRefresher#refresh Batch Map

- kind: scheduled_method
- source_file: ${WORK_DIR}/springboot2-scheduled/src/main/java/com/example/settle/schedule/RateRefresher.java
- file_stem: rate-refresher-refresh
- start_method: com.example.settle.schedule.RateRefresher.refresh (async=False, transactional=False)

## 트리거

| 항목 | 값 |
|---|---|
| kind | scheduled.externalized |
| attribute | fixedDelay |
| value | ${app.rate.delay} |
| property | app.rate.delay |
| default | - |
| zone | - |
| prefer | inject |
| paths | inject, property |
| property_path | supported |
| unsupported_reason | - |
| extra_await_seconds | 0 |

프로퍼티 경로 overrides:

- `--app.rate.delay=PT1H`
- `--app.rate.initial=${FIRE_INITIAL_DELAY}`
- `--spring.batch.job.enabled=false`
- `--app.report.cron=-`
- `--app.settle.cron=-`
- `--spring.quartz.auto-startup=false`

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
| scheduled_method | com.example.settle.schedule.ReportMailer#sendAsync | scheduled.externalized | - | - | spring |
| scheduled_method | com.example.settle.schedule.SettleScheduler#settleDaily | scheduled.externalized | - | - | spring |
| quartz_job | settle.nightly | quartz.jdbc | - | - | quartz |
| quartz_job | health.ping | quartz.jdbc | 0 0 4 * * ? | - | quartz |

## 병렬 격리 판정

- verdict: shared_scan
- 테이블 RATE_CACHE: insert
- 근거: JobParameters 없음 — 데이터 범위를 한정할 수 없어 shared_scan

## 경고

- 없음
