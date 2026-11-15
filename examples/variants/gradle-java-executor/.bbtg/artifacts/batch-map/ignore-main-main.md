# com.example.jx.IgnoreMain#main@1 Batch Map

- kind: executor_task (F8)
- source_file: /private${TMPDIR}
- file_stem: ignore-main-main / pascal_name: IgnoreMainMain
- site: com.example.jx.IgnoreMain#main line 17 (@1)
- runnable: com.example.jx.IgnoreMain.tick
- generation: supported

## 트리거

| 항목 | 값 |
|---|---|
| kind | executor.externalized |
| api | executor |
| call | scheduleAtFixedRate |
| mode | fixed_rate |
| initial_delay | ${tick.initial.ms} (sysprop, default 600000, ms) |
| period | ${tick.period.ms} (sysprop, default 600000, ms) |
| cron | - |
| unit | MILLISECONDS |
| paths | property |
| period_override | --tick.period.ms=${PERIOD_MS} |

트리거 overrides:

- `--tick.initial.ms=0`

재정의(overrides):

- `db.url` role=db_url via=jvm_sysprop
- `db.user` role=db_user via=jvm_sysprop
- `db.password` role=db_password via=jvm_sysprop
- `tick.initial.ms` role=schedule via=jvm_sysprop
- `tick.period.ms` role=schedule via=jvm_sysprop

## 관측 대상

| 항목 | 값 |
|---|---|
| kind | db_write |
| table | tick_log |
| access | insert |
| url_property | - |
| window_s | 30 |
| min_effects | 1 |

- external_isolation: none
- runtime_main: com.example.jx.IgnoreMain (plain)
- readiness: log_literal = executor app started
- injection.mode: none

## 동거 작업

| name | form | controllable | via |
|---|---|---|---|
