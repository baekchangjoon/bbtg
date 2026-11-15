# com.example.jx.Main#main@5 Batch Map

- kind: executor_task (F8)
- source_file: /private${TMPDIR}
- file_stem: main-main-5 / pascal_name: MainMain5
- site: com.example.jx.Main#main line 41 (@5)
- runnable: com.example.jx.Main.runFailTask
- generation: supported

## 트리거

| 항목 | 값 |
|---|---|
| kind | executor.hardcoded |
| api | executor |
| call | scheduleAtFixedRate |
| mode | fixed_rate |
| initial_delay | 600000 ms |
| period | 600000 ms |
| cron | - |
| unit | SECONDS |
| paths | agent |
| period_override | - |

트리거 overrides:

- `--tick.initial.ms=2147483647`
- `--SYNC_INITIAL_MS=2147483647`
- `--export.initial.ms=2147483647`

재정의(overrides):

- `db.url` role=db_url via=jvm_sysprop
- `db.user` role=db_user via=jvm_sysprop
- `db.password` role=db_password via=jvm_sysprop
- `tick.initial.ms` role=cohabitant_schedule via=jvm_sysprop
- `SYNC_INITIAL_MS` role=cohabitant_schedule via=env
- `export.initial.ms` role=cohabitant_schedule via=overlay_file

## 관측 대상

| 항목 | 값 |
|---|---|
| kind | db_write |
| table | fail_attempt |
| access | insert |
| url_property | - |
| window_s | 30 |
| min_effects | 1 |

- external_isolation: none
- runtime_main: com.example.jx.Main (plain)
- readiness: agent_marker = BBTG_AGENT applied site=executor:Main#main:41 action=fire
- injection.mode: agent
- agent site timer:Main#main:39 action=suppress role=cohabitant
- agent site executor:Main#main:41 action=fire role=target
- agent site timer:Main#main:43 action=suppress role=cohabitant
- agent site timer:Main#main:44 action=suppress role=cohabitant

## 동거 작업

| name | form | controllable | via |
|---|---|---|---|
| com.example.jx.Main#main@1 | F8 | True | override |
| com.example.jx.Main#main@2 | F8 | True | override |
| com.example.jx.Main#main@3 | F8 | True | override |
| com.example.jx.Main#main@4 | F8 | True | agent |
| com.example.jx.Main#main@6 | F8 | True | agent |
| com.example.jx.Main#main@7 | F8 | True | agent |
