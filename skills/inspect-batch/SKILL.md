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
| `partitioned` | reader WHERE 의 **최상위 AND 결합 `=`/`IN` 술어**가 JobParameter 에 바인딩되어 파티션 키가 있고, writer 가 SQL 이 보이는 INSERT 이거나 파티션 키로 제한된 UPDATE/DELETE (writer 의 **WHERE 절**에 reader 의 파티션 컬럼이 모두 `COL =`/`COL IN` 술어로 있고 `OR`·`NOT (` 가 없을 때만 — JobParameter 이름의 부분 문자열 일치는 근거가 아님) |
| `shared_scan` | WHERE 가 리터럴뿐이거나, JobParameter 바인딩이 비등호(`<>`,`!=`,`<`,`>`,`BETWEEN`,`LIKE`)·`OR` 술어뿐이거나, 파티션 키 없는 UPDATE/DELETE·TRUNCATE, 또는 식별 파라미터 없음 |
| `unknown` | 커스텀 Reader(SQL 정적 추출 불가), reader SQL 에서 테이블 0개(서브셀렉트·동적 SQL), SQL 이 보이지 않는 writer(커스텀·람다·JPA), write_mode 가 INSERT/UPDATE/DELETE 가 아닌 writer(MERGE·UPSERT·`ON DUPLICATE KEY`), writer 대상 테이블 0개, 사용자 Tasklet·인라인 람다 Tasklet, 해석하지 못한 Step/Flow Bean, chunk Step 의 reader/writer 미해결, `split` 플로우 |

`shared_scan`/`unknown` 이면 읽기 테이블도 `read_write` 로 승격한다. SQL 이 보이지 않는 writer·Reader·Tasklet 은 클래스 본문의 SQL 리터럴(텍스트 블록 포함)과 MyBatis 매퍼 호출(`fooMapper.method(` → mapper XML)에서 테이블을 모아 `read_write` 로 합산한다.
테이블 키는 canonical 이름이다 — `schema.table` 은 `TABLE`, 백틱·큰따옴표 인용은 벗긴다.
모든 생성 테스트는 `@ResourceLock("batch:global", mode = READ)` 를 단다. `partitioned` 가 아니면서 `tables` 가 비면(Runner 포함) 대신 `READ_WRITE` 를 달아 모든 배치 테스트와 상호 배제한다 (`check-test-code` BB4 가 강제).
비등호/OR 술어라도 파티션이 실제로 분리된다는 근거가 있으면 `--parallel-override partitioned:<key>` 로 opt-in 한다.

### identity_param (§5.3)

1. validator 가 없거나 optional 이 비어 있어 미지정 키를 거부하지 않으면 `bbtg.tid` 주입.
2. optional 에 `bbtg.tid` 가 있으면 주입.
3. 엄격 validator 이면 자유 값(String/Long/Date — spec §5.3)을 받는 선언 키를 사용 (`injected=false`). Integer·LocalDate 등 다른 타입 키는 제외하고 `warnings` 에 사유를 남긴다.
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
- Processor 의 DB 부수효과는 테이블 집합에 넣지 않는다.
- Runner 는 테이블 접근을 판정하지 않는다(`tables: []`). 이 누락은 `batch:global` READ_WRITE 전역 락이 완화한다 — 다른 모든 배치 테스트가 `batch:global` READ 를 선언하므로 Runner 테스트는 그 어느 것과도 동시에 돌지 않는다.
- **가드 없는 Runner 주의**: Spring Boot 는 Job 을 launch 할 때도 모든 `CommandLineRunner`/`ApplicationRunner` 를 실행한다. 옵션·args 조회(`containsOption`/`getOptionValues`/`getNonOptionArgs`/`args.length`/`args[i]`) 없이 `run()` 에서 바로 DB 를 쓰는 Runner 가 있으면 Job 분석 결과 `warnings` 에 경고 1줄을 남긴다(휴리스틱). 그 Runner 에 `--mode` 같은 가드를 두거나, 테스트가 Runner 부수효과까지 관측한다는 점을 감안한다.
- `--job`/`--runner` 대상이 없으면 `ERROR: Job not found …`(rc 1). 그 외 예외는 숨기지 않고 traceback 으로 드러낸다.
