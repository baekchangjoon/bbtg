# PurgeRunner Batch Map

- kind: runner
- source_file: ${WORK_DIR}/springboot2-batch/src/main/java/com/example/settle/runner/PurgeRunner.java

## Runner

- class: com.example.settle.runner.PurgeRunner
- start_method: run
- cloud_task: False
- exit_code: ExitCodeGenerator (generator 가 none 이면 실패해도 exit 0 — 비0 exit 를 기대하지 않는다)

## 입력 축

| axis | name | java_type | evidence |
|---|---|---|---|
| program_arg | --mode | String | PurgeRunner.java:run ApplicationArguments |

## 병렬 격리 판정

- verdict: shared_scan
- partition_keys: -
- 근거: runner: 테이블 접근을 정적으로 판정하지 않음 — 보수적으로 직렬화

## 외부 연동 격리

- mode: pending
- url_properties: -
- source: -

## 경고

- 없음
