# com.example.jx.Main#main@2 Batch Map

- kind: executor_task (F8)
- source_file: /private${TMPDIR}
- file_stem: main-main-2 / pascal_name: MainMain2
- site: com.example.jx.Main#main line 30 (@2)
- runnable: com.example.jx.Main.sync
- generation: supported

## 트리거

| 항목 | 값 |
|---|---|
| kind | executor.externalized |
| api | executor |
| call | scheduleAtFixedRate |
| mode | fixed_rate |
| initial_delay | ${SYNC_INITIAL_MS} (sysenv, default 600000, ms) |
| period | ${SYNC_PERIOD_MS} (sysenv, default 600000, ms) |
| cron | - |
| unit | MILLISECONDS |
| paths | property |
| period_override | --SYNC_PERIOD_MS=${PERIOD_MS} |

트리거 overrides:

- `--SYNC_INITIAL_MS=0`
- `--tick.initial.ms=2147483647`
- `--export.initial.ms=2147483647`

재정의(overrides):

- `db.url` role=db_url via=jvm_sysprop
- `db.user` role=db_user via=jvm_sysprop
- `db.password` role=db_password via=jvm_sysprop
- `PARTNER_URL` role=base_url via=env
- `SYNC_INITIAL_MS` role=schedule via=env
- `SYNC_PERIOD_MS` role=schedule via=env
- `tick.initial.ms` role=cohabitant_schedule via=jvm_sysprop
- `export.initial.ms` role=cohabitant_schedule via=overlay_file

## 관측 대상

| 항목 | 값 |
|---|---|
| kind | db_write |
| table | sync_log |
| access | insert |
| url_property | - |
| window_s | 30 |
| min_effects | 1 |

- external_isolation: url_prefix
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
| com.example.jx.Main#main@3 | F8 | True | override |
| com.example.jx.Main#main@4 | F8 | True | agent |
| com.example.jx.Main#main@5 | F8 | True | agent |
| com.example.jx.Main#main@6 | F8 | True | agent |
| com.example.jx.Main#main@7 | F8 | True | agent |
