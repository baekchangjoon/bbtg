# strictJob Batch Map

- kind: batch_job
- bean_method: strictJob
- spring_batch_version: unknown
- source_file: ${WORK_DIR}/springboot2-batch/src/main/java/com/example/settle/batch/StrictJobConfig.java

## 실행 계약

- 실행 프로퍼티: `spring.batch.job.names=<job name>`
- validator: DefaultJobParametersValidator
- required: asOfDate
- optional: dryRun
- rejects_unknown: True
- identity_param: asOfDate (injected=False, type=String)

## Step 구조

| name | type | chunk | reader | processor | writer | skip / limit |
|---|---|---|---|---|---|---|
| closeLedgerStep | chunk | 100 | org.springframework.batch.item.database.JdbcCursorItemReader | com.example.settle.batch.StrictJobConfig | org.springframework.batch.item.database.JdbcBatchItemWriter | - / None |

## 입력 축

| axis | name | java_type | evidence |
|---|---|---|---|
| job_parameter | asOfDate | String | StrictJobConfig.java:ledgerReader @Value |
| input_table | LEDGER.AS_OF | - | reader sql WHERE |
| input_table | LEDGER.CLOSED | - | reader sql WHERE |

## 병렬 격리 판정

- verdict: shared_scan
- partition_keys: -
- 테이블 LEDGER: read_write
- 근거: reader WHERE AS_OF 가 jobParameters['asOfDate'] 에 바인딩
- 근거: writer LEDGER 가 파티션 키 없이 UPDATE/DELETE — WHERE 에 파티션 컬럼 AS_OF 의 `=`/`IN` 술어 없음

## 외부 연동 격리

- mode: pending
- url_properties: -
- source: -

## 경고

- 없음
