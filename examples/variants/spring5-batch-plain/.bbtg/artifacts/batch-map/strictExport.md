# strictExport Batch Map

- kind: batch_job
- bean_method: strictExportJob
- spring_batch_version: ${spring-batch.version}
- source_file: /private${TMPDIR}

## 실행 계약

- validator: None
- required: -
- optional: -
- rejects_unknown: False
- identity_param: bbtg.tid (injected=True, type=String)

## Step 구조

| name | type | chunk | reader | processor | writer | skip / limit |
|---|---|---|---|---|---|---|
| strictStep | tasklet | - | - | - | - | - / None |

## 입력 축

| axis | name | java_type | evidence |
|---|---|---|---|
| job_parameter | batchKey | - | StrictTasklet.java getJobParameters().get |

## 병렬 격리 판정

- verdict: unknown
- partition_keys: -
- 테이블 STRICT_EXPORT: read_write
- 근거: Step strictStep: 사용자 Tasklet com.example.plain.tasklet.StrictTasklet — 테이블 접근을 정적으로 판정하지 않음

## 외부 연동 격리

- mode: pending
- url_properties: -
- source: -

## 경고

- 없음
