# legacyJob Batch Map

- kind: batch_job
- bean_method: legacyJob
- spring_batch_version: unknown
- source_file: ${WORK_DIR}/springboot2-batch/src/main/java/com/example/settle/batch/LegacyJobConfig.java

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
| migrateStep | chunk | 50 | com.example.settle.batch.LegacyOrderReader | - | org.springframework.batch.item.database.JdbcBatchItemWriter | - / None |

## 입력 축

| axis | name | java_type | evidence |
|---|---|---|---|

## 병렬 격리 판정

- verdict: shared_scan
- partition_keys: -
- 테이블 ORDERS: read_write
- 근거: Reader com.example.settle.batch.LegacyOrderReader 의 SQL 정적 추출 불가 (커스텀 ItemReader)
- 근거: writer ORDERS 가 파티션 키 없이 UPDATE/DELETE — WHERE 에 파티션 컬럼 (없음) 의 `=`/`IN` 술어 없음
- 근거: 원 판정 unknown → 사용자 재지정 shared_scan
- override: {'verdict': 'shared_scan', 'key': None, 'by': 'user'}

## 외부 연동 격리

- mode: pending
- url_properties: -
- source: -

## 경고

- 없음
