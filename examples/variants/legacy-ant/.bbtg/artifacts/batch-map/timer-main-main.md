# com.example.legacy.TimerMain#main@1 Batch Map

- kind: executor_task (F8)
- source_file: ${WORK_DIR}/legacy-ant/src/com/example/legacy/TimerMain.java
- file_stem: timer-main-main / pascal_name: TimerMainMain
- site: com.example.legacy.TimerMain#main line 17 (@1)
- runnable: com.example.legacy.TimerMain$ExportTask.run
- generation: supported

## 트리거

| 항목 | 값 |
|---|---|
| kind | timer.hardcoded |
| api | timer |
| call | scheduleAtFixedRate |
| mode | fixed_rate |
| initial_delay | 1800000 ms |
| period | 1800000 ms |
| cron | - |
| unit | MILLISECONDS |
| paths | agent |
| period_override | - |

트리거 overrides:


재정의(overrides):

- `db.url` role=db_url via=overlay_file
- `db.user` role=db_user via=overlay_file
- `db.password` role=db_password via=overlay_file

## 관측 대상

| 항목 | 값 |
|---|---|
| kind | db_write |
| table | legacy_timer_log |
| access | insert |
| url_property | - |
| window_s | 30 |
| min_effects | 1 |

- external_isolation: none
- runtime_main: com.example.legacy.TimerMain (plain)
- readiness: agent_marker = BBTG_AGENT applied site=timer:TimerMain#main:17 action=fire
- injection.mode: agent
- agent site timer:TimerMain#main:17 action=fire role=target

## 동거 작업

| name | form | controllable | via |
|---|---|---|---|
