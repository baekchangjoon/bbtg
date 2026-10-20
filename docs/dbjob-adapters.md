# DB 저장 잡 버전 어댑터 개발 가이드

`generate-dbjob-tests`·`run-dbjob-tests`·`inspect-batch --dbjob`는 JobRunr와 db-scheduler 같은 DB 저장 스케줄러를 다룬다. 라이브러리와 버전마다 다른 사실은 **버전 어댑터**에 모여 있다. 이 문서는 새 버전(예: JobRunr 10)이나 새 라이브러리를 지원하려는 개발자를 위한 것이다. 사용자용 사용법은 `skills/generate-dbjob-tests/SKILL.md`, `skills/run-dbjob-tests/SKILL.md`를 본다.

## 읽기 전에

- 어댑터는 두 벌이다. 정적 분석과 실행기는 Python 어댑터(`skills/common_lib/dbjob_adapters/`)를, 테스트 JVM은 Java 어댑터(`skills/generate-dbjob-tests/templates/`)를 쓴다. 둘은 같은 SQL을 만들어야 하고, selftest가 이를 비교한다. 이 문서에서는 두 쪽 출력이 같다는 성질을 **parity**(일치)라고 부른다.
- 용어: **nudge**(당기기)는 recurring 행의 다음 실행 시각을 고정 과거 시각으로 바꿔 스케줄러가 곧바로 가져가게 하는 트리거다. **주차**(parking)는 대상이 아닌 recurring 행의 다음 실행 시각을 먼 미래로 미뤄 테스트 중에 돌지 않게 하는 조작이다. **고착**(stuck)은 one-time 행이 실행 중 표시(`stuck_column`, db-scheduler의 `picked`)를 단 채 시한까지 풀리지 않는 상태다.
- 현재 등록된 어댑터는 `jobrunr_v9`(JobRunr 9.x)와 `dbscheduler_v16`(db-scheduler 16.x)이다.
- 판정기(`skills/inspect-batch/dbjob_judge.py`, `detect_dbjob.py`), 실행기(`skills/run-dbjob-tests/cli.py`), `DbJobEnv.java`, 생성 지시서(`skills/generate-dbjob-tests/SKILL.md`)에는 어댑터 값을 쓰지 않는다. 어댑터 값은 테이블 이름, 프로퍼티 키, 상태 값, 트리거 kind 문자열, 주입 러너 클래스 이름(`inject_runner`)이다. `common_lib` selftest의 격리 lint가 이를 검사한다.

## 어댑터 추가 가이드

같은 모양의 버전 변화(테이블·컬럼·상태 이름, 프로퍼티 키, 스케줄 문법, 기본값)는 어댑터 파일만 추가한다. 새 트리거 의미론은 계약 확장이다.

새 버전(예: JobRunr 10)을 지원하는 절차:

1. **Python 어댑터를 만든다.** `skills/common_lib/dbjob_adapters/jobrunr_v10.py`처럼 새 모듈을 만들고 `base.DbJobAdapter`의 필드와 추상 메서드를 모두 채운다. 이전 어댑터를 상속해 바뀐 것만 덮어써도 된다. `registry.py`의 `ADAPTERS` 목록(어댑터 **클래스**의 목록)에 한 줄을 추가한다.
2. **Java 어댑터를 만든다.** `skills/generate-dbjob-tests/templates/JobRunr10Adapter.java`처럼 `DbJobAdapter`를 구현하고 `main --dump-sql <meta.json>`을 둔다. Python 어댑터의 `java_class`가 이 클래스 이름이다. 생성기는 batch-map의 `adapter_java_class`와 같은 이름의 파일만 복사한다.
3. **계약 selftest에 기대값을 추가한다.** `skills/common_lib/selftest.py`의 어댑터 계약 케이스는 등록된 모든 어댑터에 적용된다. 새 어댑터의 기대값 케이스를 추가한다: `parse_schedule` 표, `meta` 이름 해석, `overrides`, `sql_templates`의 Python·Java parity.
4. **(선택) 버전 변형 fixture를 추가한다.** `tests/validate-fixtures/dbjob-static/<짧은 이름>/pom.xml`처럼 버전만 다른 빌드 파일을 두고 `registry.select`의 정적 판정 케이스를 추가한다. 디렉터리 이름은 라이브러리 약어 + 버전 숫자다. 기존 예: `jr10/`(JobRunr 10.0.0, 범위 밖), `jr91/`(9.1.0, 미검증 마이너), `jr900/`(9.0.0, 빌드 값과 프로브 값 불일치). 케이스는 `skills/inspect-batch/selftest.py`의 `_dbjob(_ST / "jr10", "jobrunr:ver")` 호출처럼 추가한다.
5. **런타임을 주장하려면 실측한다.** 실제 그 버전을 쓰는 앱으로 `run-dbjob-tests --probe-startup`을 통과시키고, 통과한 버전을 어댑터의 `verified`에 넣는다. 범위 밖 버전을 먼저 시험해 보려면 `inspect-batch --dbjob <lib>:<id> --adapter <lib>=<id>`와 `run-dbjob-tests --probe-startup --adapter <lib>=<id>`를 함께 쓴다.
6. **고치지 않는 것**: `dbjob_judge.py`와 `detect_dbjob.py`의 판정 흐름, `run-dbjob-tests/cli.py`, `DbJobEnv.java`, `generate-dbjob-tests/SKILL.md`의 지시 단계. 이 파일들에 어댑터 값이 필요해 보이면, 그 값을 어댑터의 필드나 능력값으로 옮기라는 신호다.
   새 버전이 다른 주입 API를 써서 러너가 바뀌어도 마찬가지다. 러너 소스를 `skills/generate-dbjob-tests/templates/override/io/bbtg/override/<러너>.java`로 두고 어댑터의 `inject_runner`(Java `hints().inject_runner`)에 그 이름을 쓰면 된다. 실행기는 `--build-override` 소스 목록을 `registry.ADAPTERS`의 `inject_runner`에서 모으고, 기동 프로브 ⑤는 대상 어댑터의 `inject_runner`로 `--spring.main.sources`를 만들며 결과 줄을 `BBTG_INVOKE target=<lib>:`로 읽는다. `DbJobEnv`도 같은 값으로 sources를 조립한다. 러너는 결과 줄 접두로 자기 어댑터의 `lib`를 써야 한다.

### 약속의 범위

"어댑터 파일만 추가하면 된다"는 약속은 **같은 모양의 버전 변화**(테이블·컬럼·상태 이름, 프로퍼티 키, 스케줄 문법, 기본값)에만 해당한다. **새 트리거 의미론**(새 완료 신호, 새 트리거 단계, 행 INSERT가 가능해지는 변화 등)은 계약 확장이다. 이때는 다음 순서로 한다.

1. `Capabilities`(`capabilities(kind)`)와 `trigger_steps`에 새 값을 추가한다.
2. 해석기에 그 단계를 한 번 구현한다. Java 쪽은 `DbJobEnv`의 트리거 단계 해석기, Python 쪽은 실행기 게이트다. 알 수 없는 단계는 `DbJobEnv`가 `AssertionError`로 거부하므로 구현하지 않고 넘어갈 수 없다.
3. 모든 어댑터(가짜 어댑터 포함)를 함께 갱신하고 parity selftest를 맞춘다.
4. 판정기는 능력값만 보므로 대개 고치지 않는다.

## Python 계약 (`skills/common_lib/dbjob_adapters/base.py`)

`DbJobAdapter`는 추상 기반 클래스다. 버전별 사실은 전부 이 클래스의 필드와 메서드에만 있다. 아래 값은 현재 두 어댑터의 예시다.

| 필드/메서드 | 의미 | `jobrunr_v9` | `dbscheduler_v16` |
|---|---|---|---|
| `id`, `lib` | 어댑터 id, 라이브러리 키 | `jobrunr_v9`, `jobrunr` | `dbscheduler_v16`, `dbscheduler` |
| `java_class` | 생성기가 복사할 Java 어댑터 | `JobRunr9Adapter` | `DbScheduler16Adapter` |
| `artifacts` | 버전 판정용 Maven 좌표 | `org.jobrunr:jobrunr` 등 | `com.github.kagkarlsson:db-scheduler` 등 |
| `jar_pattern` | `BOOT-INF/lib` 이름에서 버전을 뽑는 정규식 | `^jobrunr-(\d+\.\d+\.\d+)\.jar$` | `^db-scheduler-(\d+\.\d+\.\d+)\.jar$` |
| `supported`, `verified` | 지원 범위(하한 포함, 상한 미포함), 실측한 버전 | `("9.0", "10.0")`, `("9.0.1",)` | `("16.0", "17.0")`, `("16.12.0",)` |
| `runtime_boot_majors` | 런타임 지원 Spring Boot 메이저 | `(3,)` | `(3,)` |
| `trigger_kinds` | 지원하는 `trigger.kind` 값 | recurring 1종 | recurring, one-time 2종 |
| `signals` | 정적 탐지 신호(어노테이션, 호출 패턴, import 접두) | | |
| `prop_keys` | 논리 이름 → Spring 프로퍼티 키 | | |
| `detect(classes, props, sched)` | 진입점 원본 목록(id, 스케줄 원문·외부화 키, 시작 메서드, 데이터 클래스, kind) | | |
| `parse_schedule(raw)` | 스케줄 원문 → `Schedule`(kind, 주기, cron 6필드 목록, zone, 기동 직후 실행 여부, 최소 발화 간격) | ISO-8601 Duration, cron | 고정 지연, 일 단위, 비활성 표기 |
| `overrides(entry, role)` | 역할(대상·공유·주입)별 SUT 인자 | | |
| `disable_server_args()` | 대상 없는 SUT에서 라이브러리 서버를 끄는 인자 | 있음 | 없음 |
| `disable_schedule_value(sch)`, `target_schedule_override(sch)` | 비대상 스케줄 비활성 값, 대상 스케줄을 관측 창 밖으로 미루는 값 | | |
| `meta(props)` | 실제 테이블 이름(접두·이름 프로퍼티 해석), 상태 값, 시각 리터럴, 컬럼 플래그 | 테이블 5개 | 테이블 1개 |
| `required_tables(meta)` | 준비 판정에 쓸 테이블 | | |
| `ddl(dialect, props, migrations)` | `{"strategy": "library_auto"\|"files"\|"app_migration"\|"unknown", "rendered": DDL 문자열}` | 라이브러리가 기동 시 생성 | 업스트림 DDL 파일을 `dbjob_adapters/ddl/`에서 렌더링 |
| `encoding(entry, beans, profiles)` | 데이터 인코딩 `void\|json\|java_builtin\|java_custom\|n/a` | | |
| `sql_templates(meta, keep)` | 트리거·완료·주차·정리 SQL 문자열 맵(키 → `{"sql", "params"}`) | | |
| `inject_runner` | 주입 러너 클래스 이름. 주입을 지원하지 않으면 `None` | `None` | 러너 있음 |
| `stuck_column` | one-time이 실행 중 상태에서 멈췄는지(고착) 볼 불리언 컬럼(선택) | `None` | 있음 |
| `capabilities(kind)` | 판정기·실행기·`DbJobEnv`가 쓰는 능력 데이터(아래) | | |
| `startup_fires_immediately(schedule)`, `trigger_steps(kind, schedule)` | 스케줄에 따라 달라지는 연산 | | |
| `completion_state(kind, row, baseline, meta)` | 프로브가 쓰는 Python 쪽 완료 해석. Java `interpret`와 같은 규칙이고, `common_lib` selftest가 같은 interpret 표를 두 쪽에 돌린다(미지원 kind·해석할 수 없는 값은 `ValueError`) | | |

`meta`에는 `far_past`, `far_future`(프로브가 시각 컬럼 형을 보고 덮어쓴다), `states`, `instance_recurring`도 들어간다. 템플릿의 시각·상태 리터럴은 모두 여기서 온다. 이 값들은 SQL 문자열에 그대로 이어 붙으므로 `base.check_tables(meta)`가 테이블 이름과 함께 검사한다. 시각 리터럴은 `TIMESTAMP 'yyyy-mm-dd hh:mm:ss'` 꼴이어야 하고, 상태 값과 `instance_recurring`(`None` 허용)은 `^[A-Za-z0-9_]+$`여야 한다. 규칙 밖이면 `ValueError`다.

`Capabilities`(`base.Capabilities`, `capabilities(kind)`의 반환값. Java 쪽은 같은 이름의 record이고 `to_json()` 키는 snake_case로 같다):

| 필드 | 의미 |
|---|---|
| `schedule` | `recurring` 또는 `onetime` |
| `retriggerable_in_same_instance` | 같은 인스턴스에서 같은 recurring을 다시 당길 수 있는가 |
| `supports_inject` | 주입 폴백을 지원하는가 |
| `data_writable(encoding)` | DB로 만들 수 있는 데이터 인코딩 |
| `trigger_steps` | `DbJobEnv`가 순서대로 실행하는 트리거 단계 |
| `completion_baseline` | 완료 판정에 트리거 직전 행 기준선이 필요한가(`row` 또는 `none`) |
| `first_failure_marker` | 첫 실패를 가리는 표지 |
| `non_target_probe` | 비대상 recurring의 실행을 사후 검사할 수 있는가 |

판정기의 모드 선택(`isolation.mode`, `trigger.path`)은 `kind` 문자열이 아니라 이 능력값으로만 한다. 그래서 같은 모양이 아닌 라이브러리도 능력값을 채우는 것만으로 올바른 격리 모드를 얻는다.

## Java 계약 (`skills/generate-dbjob-tests/templates/DbJobAdapter.java`)

```java
interface DbJobAdapter {
    record Meta(Map<String, String> tables, Map<String, String> states, String instanceRecurring,
                String farPast, String farFuture, int pollSeconds, Map<String, Object> columnFlags) {}
    record Entry(String lib, String id, String kind, String mode) {}
    record Param(String type, Object value) {}
    record Sql(String text, List<Param> params) {}
    enum Completion { PENDING, DONE_OK, DONE_ERR, GONE }
    String id();
    List<String> triggerKinds();
    List<String> requiredTables(Meta m);
    Map<String, Sql> sqlTemplates(Meta m, List<String> keep);
    Completion interpret(String kind, Map<String, Object> row, Map<String, Object> baseline);
    Optional<Instant> originalScheduledAt(Map<String, Object> row);
    Capabilities capabilities(String kind);
    Map<String, String> hints();
    default boolean startupFiresImmediately(String rawSchedule) { return false; }
    default List<String> triggerSteps(String kind, String rawSchedule) { /* 기동 즉시 발화 recurring 이면 startup_wait → repark_after, 아니면 capabilities(kind).triggerSteps() */ }
    Pattern IDENTIFIER = Pattern.compile("^[A-Za-z0-9_$.]+$");
}
```

(발췌. 전체 정의는 파일을 본다.)

- `Capabilities`는 `record Capabilities(String schedule, boolean retriggerableInSameInstance, boolean supportsInject, Map<String, Boolean> dataWritable, List<String> triggerSteps, String completionBaseline, String firstFailureMarker, boolean nonTargetProbe)`이다. 필드 뜻은 위 Python 표와 같다.
- `startupFiresImmediately`·`triggerSteps`는 **default 메서드**다. 기동 즉시 발화하는 스케줄이 없는 어댑터는 구현하지 않아도 된다. 있는 어댑터(예: db-scheduler 고정 지연)는 `startupFiresImmediately`만 덮어쓰면 `triggerSteps`가 따라 바뀐다.
- `IDENTIFIER`는 SQL에 넣을 테이블 식별자 규칙이다. `DbJobAdapter.checkTables(meta)`가 이 규칙 밖의 이름을 `IllegalArgumentException`으로 거부한다(fail-closed). 같은 메서드가 `farPast`·`farFuture`(`TIMESTAMP_LITERAL`), 상태 값·`instanceRecurring`(`TOKEN`, `^[A-Za-z0-9_]+$`, `instanceRecurring`은 null 허용)도 검사한다. Python 쪽은 `base.check_tables`가 같은 규칙이다. 새 어댑터의 `sqlTemplates`는 문자열을 만들기 전에 `checkTables`를 부른다.

- `Meta`는 batch-map의 `meta`에서 만든다. 어댑터는 테이블 이름을 상수로 갖지 않고 `Meta`에서 읽는다.
- `DbJobEnv`는 batch-map의 `adapter_java_class`로 같은 패키지의 클래스를 찾아 쓴다. `DbJobEnv`에는 어댑터 이름도 라이브러리 이름도 없다.
- 완료 상태 이름은 어댑터 상태 값과 겹치지 않도록 중립 이름(`PENDING`, `DONE_OK`, `DONE_ERR`, `GONE`)을 쓴다.
- `hints()`는 실패 메시지에 쓰는 어댑터 고유 값(라이브러리 표시 이름, 서버 끄기 설정 이름 등)이다. parity 비교 대상이 아니다.
- 각 Java 어댑터는 `main --dump-sql <meta.json>`을 가진다. 출력에는 빈 keep 목록과 비지 않은 keep 목록의 주차 SQL 변형, `capabilities`가 들어간다.

### Python·Java SQL parity

`sql_templates`는 Python과 Java가 **문자열 단위로 같아야** 한다. 실행기 게이트는 Python 쪽을, 테스트 JVM은 Java 쪽을 쓰기 때문에 둘 다 필요하다. `common_lib` selftest가 Java 어댑터의 `main --dump-sql` 출력과 Python 덤프를 비교한다.

- 전송 형식은 UTF-8 JSON Lines다. 한 줄에 한 키, 객체 `{"key", "variant", "sql", "params": [{"type", "value"}…]}`, 키 이름 정렬, 구분자 `(",", ":")`다. `capabilities`는 `{"key": "capabilities:<kind>", "value": {…}}` 한 줄이다.
- 비교는 문자열이 아니라 파싱한 객체로 한다. 키 집합은 어댑터마다 다를 수 있지만, 같은 어댑터의 Python·Java 키 집합은 같아야 한다.
- 해당 없는 키는 만들지 않는다(키가 없다는 것이 "해당 없음"이다).

## 버전 결정 (`registry.select`)

1. **정적**: `pom.xml`(직접 값, 프로퍼티, `dependencyManagement`의 BOM)과 `build.gradle(.kts)`·버전 카탈로그에서 어댑터 `artifacts` 좌표의 버전을 찾는다. 결과는 `version: {value, source: "build"}`다.
2. **실측**: `dbjob-startup.json`의 `libs.<lib>.version`이 있으면 그것이 정본이다(`source: "probe"`). 빌드 값과 다르면 "실측 우선" 경고를 낸다.
3. `registry.select(lib, version, boot_major, forced_id=None, startup=None)`:

   | 조건 | 결과 |
   |---|---|
   | 버전이 `supported` 안 + `verified`에 있음 | 그 어댑터 |
   | 같은 메이저, 미검증 마이너 | 그 어댑터 + 경고 `adapter_unverified_minor` |
   | 범위 밖 | `generation: unsupported`, 사유 접두 `unsupported_version:` |
   | 범위 밖 + `--adapter <lib>=<id>` 강제 | 같은 어댑터 id로 실측한 `nudge_ok=true`가 `dbjob-startup.json`에 있을 때만 허용(+경고). 없으면 `unsupported` |
   | Boot 메이저가 `runtime_boot_majors` 밖 | 정적 탐지는 하되 `generation: unsupported` |
   | 버전 미상 | 그 lib의 최신 어댑터를 잠정 선택, `version.confirmed=false` + 경고. 실행기 precheck는 프로브 파일 없이 exit 3 |

4. batch-map에 `adapter`(id), `adapter_java_class`, `version{value, source, confirmed}`이 기록된다.

## 수용 테스트: 가짜 어댑터와 격리 lint

어댑터 구조가 실제로 값을 격리하는지 두 가지로 확인한다. 둘 다 `python3 tests/run_selftests.py`가 도는 일반 케이스이고, 실패하면 해당 스위트가 red다.

- **가짜 어댑터**: `skills/common_lib/selftest_support/fake_dbjob/`의 `fake_v1.py`, `fake_v2.py`, `fake_v3.py`. 가상 라이브러리 `fakesched`를 쓴다. selftest는 레지스트리에 이들을 런타임에 등록(`registry.register`)한 뒤 판정기(`inspect-batch --dbjob`)와 실행기(`run-dbjob-tests --dry-run`)가 가짜 어댑터의 값만으로 batch-map과 SQL을 만드는지, 실제 라이브러리 문자열이 한 번도 나오지 않는지 확인한다.
- **의미론이 다른 가짜 어댑터**: `fake_v1`은 같은 인스턴스에서 recurring을 다시 당길 수 없고, `fake_v2`는 당길 수 있다. 같은 조건(스키마 격리 불가)에서 `fake_v1`은 `unsupported`, `fake_v2`는 `serialized`가 나온다. 판정 차이가 kind 이름이 아니라 능력값에서 온다는 증거다.
- **격리 lint**(`skills/common_lib/dbjob_adapters/lint.py`): `dbjob_judge.py`, `detect_dbjob.py`, `run-dbjob-tests/cli.py`, `DbJobEnv.java`, `generate-dbjob-tests/SKILL.md`에서 등록된 모든 어댑터의 테이블 이름, `prop_keys` 값, 상태 값, `trigger_kinds` 값, `inject_runner` 값이 나오면 실패한다. `.py`·`.java`는 주석을, `.md`는 ` ```text ` 펜스 블록(예시)을 지운 뒤 검사한다. 지시서에 예시 값을 적어야 하면 ` ```text ` 블록 안에만 둔다.

## 새 어댑터 확인 목록

- [ ] Python 어댑터의 모든 추상 메서드를 채웠고, `registry.ADAPTERS`에 클래스를 등록했다.
- [ ] Java 어댑터를 만들었고 `main --dump-sql`이 Python 덤프와 같다(parity selftest 통과).
- [ ] 계약 selftest에 새 어댑터의 기대값을 추가했다.
- [ ] `python3 tests/run_selftests.py --skill common_lib`(계약·parity·격리 lint), `--skill inspect-batch`(정적 판정), `--skill generate-dbjob-tests`(Java 템플릿)가 통과한다. JDK 17이 없으면 parity check가 SKIP되며, SKIP은 통과가 아니다.
- [ ] 실제 그 버전의 앱으로 `run-dbjob-tests --probe-startup`이 통과했고, 통과한 버전만 `verified`에 넣었다.
- [ ] 새 트리거 의미론이 필요했다면 위 "약속의 범위" 절차(계약 확장)대로 모든 어댑터를 함께 갱신했다.
