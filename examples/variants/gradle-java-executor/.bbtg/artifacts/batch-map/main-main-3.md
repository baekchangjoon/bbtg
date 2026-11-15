# com.example.jx.Main#main@3 Batch Map

- kind: executor_task (F8)
- source_file: /private${TMPDIR}
- file_stem: main-main-3 / pascal_name: MainMain3
- site: com.example.jx.Main#main line 38 (@3)
- runnable: com.example.jx.Main.export
- generation: supported

## 트리거

| 항목 | 값 |
|---|---|
| kind | executor.externalized |
| api | executor |
| call | scheduleAtFixedRate |
| mode | fixed_rate |
| initial_delay | ${export.initial.ms} (classpath_file, default None, ms) |
| period | ${export.period.ms} (classpath_file, default None, ms) |
| cron | - |
| unit | MILLISECONDS |
| paths | property |
| period_override | --export.period.ms=${PERIOD_MS} |

트리거 overrides:

- `--export.initial.ms=0`
- `--tick.initial.ms=2147483647`
- `--SYNC_INITIAL_MS=2147483647`

재정의(overrides):

- `db.url` role=db_url via=jvm_sysprop
- `db.user` role=db_user via=jvm_sysprop
- `db.password` role=db_password via=jvm_sysprop
- `export.initial.ms` role=schedule via=overlay_file
- `export.period.ms` role=schedule via=overlay_file
- `tick.initial.ms` role=cohabitant_schedule via=jvm_sysprop
- `SYNC_INITIAL_MS` role=cohabitant_schedule via=env

## 관측 대상

| 항목 | 값 |
|---|---|
| kind | db_write |
| table | export_log |
| access | insert |
| url_property | - |
| window_s | 30 |
| min_effects | 1 |

- external_isolation: none
- runtime_main: com.example.jx.Main (plain)
- readiness: log_literal = executor app started
- injection.mode: agent
- agent site timer:Main#main:39 action=suppress role=cohabitant
- agent site executor:Main#main:41 action=suppress role=cohabitant
- agent site timer:Main#main:43 action=suppress role=cohabitant
- agent site timer:Main#main:44 action=suppress role=cohabitant

## 동거 작업

| name | form | controllable | via |
|---|---|---|---|
| com.example.jx.Main#main@1 | F8 | True | override |
| com.example.jx.Main#main@2 | F8 | True | override |
| com.example.jx.Main#main@4 | F8 | True | agent |
| com.example.jx.Main#main@5 | F8 | True | agent |
| com.example.jx.Main#main@6 | F8 | True | agent |
| com.example.jx.Main#main@7 | F8 | True | agent |
