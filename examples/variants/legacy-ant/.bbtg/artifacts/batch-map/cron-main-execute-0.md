# com.example.legacy.CronMain#execute@0 Batch Map

- kind: cron_main (F9, cron4j, resident)
- source_file: ${WORK_DIR}/legacy-ant/src/com/example/legacy/CronMain.java
- file_stem: cron-main-execute-0 / pascal_name: CronMainExecute0
- job: com.example.legacy.CronMain.execute (site com.example.legacy.CronMain#main line 18, exception_handling caught)
- generation: supported

## 트리거

| 항목 | 값 |
|---|---|
| kind | cron4j.hardcoded |
| paths | agent |
| cron.dialect | cron4j |
| cron.expr | 0 3 * * * |
| cron.zone | UTC |
| cron.source | {'kind': 'literal'} |

트리거 overrides:


재정의(overrides):

- `db.url` role=db_url via=overlay_file
- `db.user` role=db_user via=overlay_file
- `db.password` role=db_password via=overlay_file

## 관측 대상

| 항목 | 값 |
|---|---|
| kind | db_write |
| table | legacy_nightly_log |
| access | insert |
| url_property | - |
| window_s | 30 |
| min_effects | 1 |

- runtime_main: com.example.legacy.CronMain (plain)
- readiness: agent_marker = BBTG_AGENT applied site=cron4j:CronMain#main:18 action=cron4j_fire
- isolation: db_per_test
- injection.mode: agent
- agent site cron4j:CronMain#main:18 action=cron4j_fire role=target
- agent site cron4j:CronMain#main:19 action=cron4j_suppress role=cohabitant

## 동거 작업

| name | form | controllable | via |
|---|---|---|---|
| com.example.legacy.CronMain#execute@1 | F9 | True | agent |
