# com.example.mm.cron.Cron4jMain#execute@0 Batch Map

- kind: cron_main (F9, cron4j, resident)
- source_file: /private${TMPDIR}
- file_stem: cron4j-main-execute / pascal_name: Cron4jMainExecute
- job: com.example.mm.cron.ArchiveTask.execute (site com.example.mm.cron.Cron4jMain#main line 17, exception_handling caught)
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

- `db.url` role=db_url via=jvm_sysprop
- `db.user` role=db_user via=jvm_sysprop
- `db.password` role=db_password via=jvm_sysprop

## 관측 대상

| 항목 | 값 |
|---|---|
| kind | db_write |
| table | archive_attempt |
| access | insert |
| url_property | - |
| window_s | 30 |
| min_effects | 1 |

- runtime_main: com.example.mm.cron.Cron4jMain (plain)
- readiness: agent_marker = BBTG_AGENT applied site=cron4j:Cron4jMain#main:17 action=cron4j_fire
- isolation: db_per_test
- injection.mode: agent
- agent site cron4j:Cron4jMain#main:17 action=cron4j_fire role=target
- agent site cron4j:Cron4jMain#main:18 action=cron4j_suppress role=cohabitant
- agent site cron4j:Cron4jMain#main:19 action=cron4j_suppress role=cohabitant

## 동거 작업

| name | form | controllable | via |
|---|---|---|---|
| com.example.mm.cron.Cron4jMain#run@1 | F9 | True | agent |
| com.example.mm.cron.Cron4jMain#run@2 | F9 | True | agent |
