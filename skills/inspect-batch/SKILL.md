---
name: inspect-batch
description: >
  Use when you need to enumerate Spring Batch Jobs / CommandLineRunner entry points and derive batch-map artifacts
  (steps, JobParameters contract, parallel_safety) before generating batch black-box tests.
license: Apache-2.0
metadata:
  author: custom
  version: "1.0"
  compatibility: "Spring Batch 5.x, Spring Boot 3.x, Maven/Gradle"
---

# 배치 진입점 정적 탐지 (inspect-batch)

Spring Batch 5.x `Job` Bean 과 `CommandLineRunner`/`ApplicationRunner` 구현을 정적 분석해
`batch-map` 산출물(JSON + Markdown)을 만든다. 후속 스킬(`find-external-calls`, `plan-tests`, `generate-tests`)이 이 산출물을 입력으로 쓴다.

## Usage

```bash
# 1) 진입점 열거 (0건이면 stderr "배치 진입점 없음" + exit 2)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path [PROJECT_DIR] --list

# 2) Job 분석 / Runner 분석
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path [PROJECT_DIR] --job settlementJob
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path [PROJECT_DIR] --runner com.example.PurgeRunner

# 3) 외부 연동 격리 확정 (2단계): find-external-calls 산출물을 넘겨 external_isolation 을 pending 에서 확정
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path [PROJECT_DIR] --job settlementJob \
    --external-calls .bbtg/artifacts/external-calls/<name>.json

# 4) 병렬 판정 재지정
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path [PROJECT_DIR] --job legacyJob --parallel-override shared_scan
```

## Arguments

| 인자 | 설명 |
|---|---|
| `--path` | 프로젝트 루트 (필수). `src/main/java` 아래를 스캔 |
| `--list` / `--job <name>` / `--runner <fqn>` | 셋 중 하나 (필수) |
| `--external-calls <json>` | `find-external-calls` 산출물. `external_isolation` 을 확정 |
| `--parallel-override <v>[:<key>]` | `partitioned[:key]` / `shared_scan` / `unknown`. 원 판정은 `reasons` 에 보존, 이후 실행에서도 유지 |
| `--output` | 산출물 디렉터리 (기본 `.bbtg/artifacts/batch-map`) |
| `--no-save` | 파일 저장 없이 stdout JSON 만 출력 |

## Output

stdout 은 JSON 이다. `--list` 는 `{"entry_points":[{kind,name,source_file[,fqn]}],"warnings":[]}`.
`--job`/`--runner` 는 `name, file_stem, pascal_name, launch(parameters_contract, identity_param), steps[], input_axes[], parallel_safety, external_isolation, exit_code, warnings` 를 담는다.
저장 시 `<output>/<file_stem>.json` 과 `.md` 를 쓴다. 같은 Job 을 다시 분석해도 이전 override 와 확정된 external_isolation 은 보존된다.

## 판정 규칙

### parallel_safety (§5.1)

| verdict | 조건 |
|---|---|
| `partitioned` | reader WHERE 가 JobParameter 에 바인딩되어 파티션 키가 있고, writer 가 insert 이거나 파티션 키로 제한된 update/delete |
| `shared_scan` | WHERE 가 리터럴뿐이거나 파티션 키 없는 UPDATE/DELETE, 또는 식별 파라미터 없음 |
| `unknown` | 커스텀 Reader(SQL 정적 추출 불가), `split` 플로우 |

`shared_scan`/`unknown` 이면 읽기 테이블도 `read_write` 로 승격한다.

### identity_param (§5.3)

1. validator 가 없거나 optional 이 비어 있어 미지정 키를 거부하지 않으면 `bbtg.tid` 주입.
2. optional 에 `bbtg.tid` 가 있으면 주입.
3. 엄격 validator 이면 자유 값(String/Long/Integer/Date/LocalDate)을 받는 선언 키를 사용 (`injected=false`).
4. 그런 키가 없으면 `null` + 경고 "식별 불가" + `shared_scan`.

`DefaultJobParametersValidator` 는 optional 키가 비어 있지 않을 때만 미지정 키를 거부한다 (`rejects_unknown = bool(optional)`).

### external_isolation

`pending` → (`--external-calls`) → `url_prefix`(URL 프로퍼티 있음) / `body_match`(요청 오염 파라미터) / `lock`(그 외 스텁 대상) / `none`.

## 한계

- Spring Batch 4.x(`JobBuilderFactory`)는 미지원이며 경고만 출력한다.
- Spring Batch 6.x 는 정적 탐지만 한다 (API 차이로 누락될 수 있음).
- MyBatis mapper XML 은 `dependency-map` 과 동일하게 `src/main/resources/mapper/` (없으면 `src/main/resources/` 전체)만 탐색한다. 그 외 위치는 `--mapper-root` 옵션이 없어 미지원.
- `.chunk(policy, tx)` 형태의 CompletionPolicy 는 tasklet 으로 분류한다.
- 커스텀 ItemReader 의 SQL, 동적 SQL 은 추출하지 않고 `unknown` 으로 판정한다.
