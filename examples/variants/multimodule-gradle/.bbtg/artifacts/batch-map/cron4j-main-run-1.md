# com.example.mm.cron.Cron4jMain#run@1 Batch Map

- kind: cron_main (F9, cron4j, resident)
- source_file: /private${TMPDIR}
- file_stem: cron4j-main-run-1 / pascal_name: Cron4jMainRun1
- job: com.example.mm.cron.PurgeJob.run (site com.example.mm.cron.Cron4jMain#main line 18, exception_handling caught)
- generation: supported

## 트리거

| 항목 | 값 |
|---|---|
| kind | cron4j.externalized |
| paths | property |
| cron.dialect | cron4j |
| cron.expr | 0 4 * * * |
| cron.zone | UTC |
| cron.source | {'kind': 'sysenv', 'key': 'PURGE_CRON', 'default': '0 4 * * *', 'via': 'env'} |

트리거 overrides:

- `--PURGE_CRON=${FIRE_CRON_UNIX}`

재정의(overrides):

- `db.url` role=db_url via=jvm_sysprop
- `db.user` role=db_user via=jvm_sysprop
- `db.password` role=db_password via=jvm_sysprop
- `PURGE_CRON` role=schedule via=env

## 관측 대상

| 항목 | 값 |
|---|---|
| kind | db_write |
| table | purge_log |
| access | insert |
| url_property | - |
| window_s | 120 |
| min_effects | 1 |

- runtime_main: com.example.mm.cron.Cron4jMain (plain)
- readiness: log_literal = money scale 
- isolation: db_per_test
- injection.mode: agent
- agent site cron4j:Cron4jMain#main:17 action=cron4j_suppress role=cohabitant
- agent site cron4j:Cron4jMain#main:19 action=cron4j_suppress role=cohabitant

## 동거 작업

| name | form | controllable | via |
|---|---|---|---|
| com.example.mm.cron.Cron4jMain#execute@0 | F9 | True | agent |
| com.example.mm.cron.Cron4jMain#run@2 | F9 | True | agent |
