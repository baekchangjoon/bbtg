# exportJob Batch Map

- kind: batch_job
- spring_batch_version: unknown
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
| exportStep | tasklet | - | - | - | - | - / None |

## 입력 축

| axis | name | java_type | evidence |
|---|---|---|---|

## 병렬 격리 판정

- verdict: unknown
- partition_keys: -
- 근거: Step exportStep: 사용자 Tasklet com.example.eclipse.BatchMain$ExportTasklet — 테이블 접근을 정적으로 판정하지 않음

## 외부 연동 격리

- mode: pending
- url_properties: -
- source: -

## 경고

- 없음
