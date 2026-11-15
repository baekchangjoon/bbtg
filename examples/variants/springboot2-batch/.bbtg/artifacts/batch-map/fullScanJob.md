# fullScanJob Batch Map

- kind: batch_job
- bean_method: fullScanJob
- spring_batch_version: unknown
- source_file: ${WORK_DIR}/springboot2-batch/src/main/java/com/example/settle/batch/FullScanJobConfig.java

## 실행 계약

- 실행 프로퍼티: `spring.batch.job.names=<job name>`
- validator: None
- required: -
- optional: -
- rejects_unknown: False
- identity_param: bbtg.tid (injected=True, type=String)

## Step 구조

| name | type | chunk | reader | processor | writer | skip / limit |
|---|---|---|---|---|---|---|
| expireStep | chunk | 50 | org.springframework.batch.item.database.JdbcCursorItemReader | - | org.springframework.batch.item.database.JdbcBatchItemWriter | - / None |

## 입력 축

| axis | name | java_type | evidence |
|---|---|---|---|
| input_table | ORDERS.STATUS | - | reader sql WHERE |

## 병렬 격리 판정

- verdict: shared_scan
- partition_keys: -
- 테이블 ORDERS: read_write
- 근거: reader ORDERS 의 WHERE 에 JobParameter 바인딩 없음 (리터럴/전체 스캔)
- 근거: writer ORDERS 가 파티션 키 없이 UPDATE/DELETE — WHERE 에 파티션 컬럼 (없음) 의 `=`/`IN` 술어 없음

## 외부 연동 격리

- mode: pending
- url_properties: -
- source: -

## 경고

- 없음
