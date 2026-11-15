# com.example.jx.Main#main@4 Batch Map

- kind: executor_task (F8)
- source_file: /private${TMPDIR}
- file_stem: main-main-4 / pascal_name: MainMain4
- site: com.example.jx.Main#main line 39 (@4)
- runnable: com.example.jx.CleanupTask.run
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
| table | cleanup_log |
| access | insert |
| url_property | - |
| window_s | 30 |
| min_effects | 1 |

- external_isolation: lock (lock_key bbtg.wiremock.host:legacy-partner:8080, hosts http://legacy-partner:8080)
- runtime_main: com.example.jx.Main (plain)
- readiness: agent_marker = BBTG_AGENT applied site=timer:Main#main:39 action=fire
- injection.mode: agent
- agent site timer:Main#main:39 action=fire role=target
- agent site executor:Main#main:41 action=suppress role=cohabitant
- agent site timer:Main#main:43 action=suppress role=cohabitant
- agent site timer:Main#main:44 action=suppress role=cohabitant

## 동거 작업

| name | form | controllable | via |
|---|---|---|---|
| com.example.jx.Main#main@1 | F8 | True | override |
| com.example.jx.Main#main@2 | F8 | True | override |
| com.example.jx.Main#main@3 | F8 | True | override |
| com.example.jx.Main#main@5 | F8 | True | agent |
| com.example.jx.Main#main@6 | F8 | True | agent |
| com.example.jx.Main#main@7 | F8 | True | agent |
