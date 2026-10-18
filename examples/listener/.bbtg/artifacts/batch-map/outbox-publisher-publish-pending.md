# com.example.order.schedule.OutboxPublisher#publishPending Batch Map

- kind: scheduled_method
- source_file: ${WORK_DIR}/gen/order-listener/src/main/java/com/example/order/schedule/OutboxPublisher.java
- file_stem: outbox-publisher-publish-pending
- start_method: com.example.order.schedule.OutboxPublisher.publishPending (async=False, transactional=False)

## 트리거

| 항목 | 값 |
|---|---|
| kind | scheduled.externalized |
| attribute | cron |
| value | ${app.outbox.cron} |
| property | app.outbox.cron |
| default | - |
| zone | - |
| prefer | inject |
| paths | inject, property |
| property_path | supported |
| unsupported_reason | - |
| extra_await_seconds | 0 |

프로퍼티 경로 overrides:

- `--app.outbox.cron=${FIRE_CRON}`
- `--spring.batch.job.enabled=false`
- `--spring.quartz.auto-startup=false`

## 주입(injection)

- supported: True
- hint: boot-maven-plugin
- launcher_class: org.springframework.boot.loader.launch.PropertiesLauncher
- loader_path: /bbtg,BOOT-INF/classes,BOOT-INF/lib
- boot_version: 3.2.5

## 격리

- mode: db_per_test
- supported: True
- components: primary=spring.datasource, quartz=none, shedlock=none
- ddl_strategy: files
- schema_template: orderdb_${TID}
- ddl: docker/init-db/00-init-schema.sql

## 동거 작업

| kind | name | trigger | cron | zone | cron_dialect |
|---|---|---|---|---|---|

## 병렬 격리 판정

- verdict: shared_scan
- 테이블 OUTBOX: read_write
- 근거: JobParameters 없음 — 데이터 범위를 한정할 수 없어 shared_scan

## 경고

- 없음
