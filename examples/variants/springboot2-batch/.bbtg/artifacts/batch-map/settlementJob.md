# settlementJob Batch Map

- kind: batch_job
- bean_method: settlementJob
- spring_batch_version: unknown
- source_file: ${WORK_DIR}/springboot2-batch/src/main/java/com/example/settle/batch/SettlementJobConfig.java

## 실행 계약

- 실행 프로퍼티: `spring.batch.job.names=<job name>`
- validator: DefaultJobParametersValidator
- required: partnerId
- optional: bbtg.tid
- rejects_unknown: True
- identity_param: bbtg.tid (injected=True, type=String)

## Step 구조

| name | type | chunk | reader | processor | writer | skip / limit |
|---|---|---|---|---|---|---|
| settleStep | chunk | 100 | org.springframework.batch.item.database.JdbcCursorItemReader | com.example.settle.batch.SettlementProcessor | org.springframework.batch.item.database.JdbcBatchItemWriter | com.example.settle.batch.RateUnavailableException / 10 |

## 입력 축

| axis | name | java_type | evidence |
|---|---|---|---|
| job_parameter | partnerId | String | SettlementJobConfig.java:paidOrderReader @Value |
| input_table | ORDERS.PARTNER_ID | - | reader sql WHERE |
| input_table | ORDERS.STATUS | - | reader sql WHERE |

## 병렬 격리 판정

- verdict: partitioned
- partition_keys: partnerId
- 테이블 ORDERS: read
- 테이블 SETTLEMENT: insert
- 근거: reader WHERE PARTNER_ID 가 jobParameters['partnerId'] 에 바인딩
- 근거: writer is insert-only

## 외부 연동 격리

- mode: url_prefix
- url_properties: settlement.rate-url
- source: .bbtg/artifacts/find-external-calls/SettlementProcessor_process.json

## 경고

- 없음
