# com.example.eclipse.OneShotMain#oneShot@0 Batch Map

- kind: cron_main (F9, one_shot, terminating)
- source_file: /private${TMPDIR}
- file_stem: one-shot-main-one-shot / pascal_name: OneShotMainOneShot
- job: com.example.eclipse.OneShotMain.main (site com.example.eclipse.OneShotMain#main line 17, exception_handling propagates)
- generation: supported

## 트리거

| 항목 | 값 |
|---|---|
| kind | oneshot |
| paths | oneshot |
| exit_code.mapping | {'0': 'success', '1': 'uncaught exception', '2': 'System.exit(2)', '3': 'System.exit(3)'} |

트리거 overrides:


재정의(overrides):

- `db.url` role=db_url via=overlay_file
- `db.user` role=db_user via=overlay_file
- `db.password` role=db_password via=overlay_file
- `partner.base-url` role=base_url via=overlay_file

## 관측 대상

| 항목 | 값 |
|---|---|
| kind | db_write |
| table | oneshot_result |
| access | insert |
| url_property | - |
| window_s | 30 |
| min_effects | 1 |

- runtime_main: com.example.eclipse.OneShotMain (plain)
- readiness: None = None
- isolation: db_per_test
- injection.mode: none

## 동거 작업

| name | form | controllable | via |
|---|---|---|---|
