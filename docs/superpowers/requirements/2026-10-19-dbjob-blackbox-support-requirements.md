# DB 기반 분산 스케줄러(JobRunr · db-scheduler) 블랙박스 테스트 지원 요구사항명세 (3b차)
> 출처(design spec): docs/superpowers/specs/2026-10-19-dbjob-blackbox-support-design.md (3-벤더 리뷰 반영본 `3c7f180` + 요구사항명세 리뷰 동기화본)
> 완료 정의(DoD): 커버리지 대상 요구사항의 **모든 수용기준 항목(a, b, c…)**이 각각 1개 이상의 통과 수용 테스트를 가진다(대상 매트릭스 전부 green). 대상에는 1·2·3a 회귀(REQ-381~384, 403)와 누수 0(REQ-385)이 포함된다. 완료 판정 실행은 JDK 17에서 하며, SKIP된 항목은 green으로 세지 않는다(REQ-395).
> E2E 모드: `tests/e2e/dbjob/run_e2e.py --all` = E2E-D1~D16, `--regression` = E2E-D17. 1·2·3a 각 E2E의 `--all`이 PR 전 정본 회귀 게이트이고, D17은 빠른 사전 점검이다.
> 번호 규칙: 1차(REQ-001~053), 2차(REQ-101~171), 3a차(REQ-201~274)와 테스트명 grep이 충돌하지 않도록 3b차는 **REQ-301부터** 부여한다.
> 산출 규모: 하네스 70케이스 = 3a까지 60 + 3b차 dbjob fixture 10(부록 A). selftest 21스위트 = 3a까지 19 + 3b차 2(부록 B).
> 테스트명 규칙
> - selftest `check(...)` 이름: `REQ-3xx[a-z]: <설명>`
> - 하네스 케이스: 부록 A의 `id`(예: `inspect-batch(dbjob-list)`)와 번호(`#n`)
> - E2E: `E2E-D<n>`의 단언 라벨에 REQ-ID를 포함한다
> - 생성된 Java 테스트: `@DisplayName("REQ-3xx: …")`를 붙이지 않는다. 생성물은 사용자 SUT용 산출물이므로, 추적은 E2E 단언 라벨이 맡는다(3a와 같은 규칙)
> 용어: W = 관측 창(2차 `OBS_WINDOW_SECONDS` = 640초). `far_past` = `TIMESTAMP '2000-01-01 00:00:00'`. `far_future` = 어댑터 `meta.far_future`(기본 `TIMESTAMP '2099-01-01 00:00:00'`).

## 요구사항 목록

### A. 버전 어댑터 (사용자 명시 요구 — spec §1.2 결정 5, §4)

### REQ-301 — Python 어댑터 계약
- 유형: Functional / 우선순위: Must
- 설명: 버전별 사실은 `skills/common_lib/dbjob_adapters/`의 어댑터 클래스(`base.DbJobAdapter` 구현)에만 있다. 등록 어댑터는 `jobrunr_v9`, `dbscheduler_v16`이다.
- 수용기준:
  - (a) Given `registry.ADAPTERS`, When 계약 selftest가 각 어댑터를 순회, Then spec §4.1 표의 필드·메서드(`id`, `lib`, `java_class`, `artifacts`, `jar_pattern`, `supported`, `verified`, `runtime_boot_majors`, `trigger_kinds`, `signals`, `prop_keys`, `detect`, `parse_schedule`, `overrides`, `disable_server_args`, `disable_schedule_value`, `target_schedule_override`, `meta`, `required_tables`, `ddl`, `encoding`, `sql_templates`, `inject_runner`, `capabilities`, `startup_fires_immediately`, `trigger_steps`)가 모두 존재하고 `None`이 아닌 정의된 타입을 돌려준다.
  - (b) Given `jobrunr_v9.parse_schedule("0 3 * * MON")`, Then `kind == "cron"`, `cron6 == ["0 0 3 * * MON"]`. Given `"PT30S"`, Then `kind == "interval"`, `period_s == 30`.
  - (c) Given `dbscheduler_v16.parse_schedule("FIXED_DELAY|10s")`, Then `kind == "fixed_delay"`, `period_s == 10`, `immediate_initial == True`. Given `"DAILY|04:00"`, Then `cron6 == ["0 0 4 * * *"]`, `immediate_initial == False`. Given `"-"`, Then `kind == "disabled"`.
  - (d) Given props `jobrunr.database.table-prefix=x_`, Then `jobrunr_v9.meta(props)["tables"]["jobs"] == "x_jobrunr_jobs"`. Given props `db-scheduler.table-name=my_tasks`, Then `dbscheduler_v16.meta(props)["tables"]["tasks"] == "my_tasks"`.
  - (e) 계약에서 nullable인 멤버는 `inject_runner: str | None` 하나다. `jobrunr_v9.inject_runner is None`, `dbscheduler_v16.inject_runner == "DbJobInvokeRunner"`이고, 나머지 멤버는 (a)의 타입 검사에서 `None`이면 실패한다(멤버별 타입 표는 계약 selftest에 둔다).
- 검증 레벨: selftest(`common_lib` `dbjob_adapter_contract`)

### REQ-302 — Java 어댑터 계약과 SQL parity
- 유형: Functional / 우선순위: Must
- 설명: Java `DbJobAdapter` 인터페이스(spec §4.2)와 구현 `JobRunr9Adapter`·`DbScheduler16Adapter`가 Python `sql_templates`·`capabilities`와 문자열 단위로 같은 결과를 낸다.
- 수용기준:
  - (a) Given JDK 17, When `JobRunr9Adapter main --dump-sql <meta.json>`과 `DbScheduler16Adapter main --dump-sql <meta.json>`, Then 출력이 정규 형식(UTF-8 JSON Lines, 줄마다 `{"key","variant","sql","params":[{"type","value"}…]}`, 키 정렬, 구분자 `(",",":")`, `params`는 바인딩 순서)이고, 파싱한 객체가 Python 덤프의 같은 키 객체와 같다.
  - (a2) 같은 어댑터의 Python·Java 키 집합이 같다. 어댑터 사이 키 집합은 다를 수 있다(`jobrunr_v9`에 `insertOneTime` 없음 = 해당 없음).
  - (b) Given 빈 keep 목록과 2개 keep 목록, Then `park`·`unparkedCount` 두 변형이 모두 parity를 통과한다.
  - (c) Given `meta.far_future = TIMESTAMP '2037-12-31 00:00:00'`, Then 두 언어의 `park` 출력이 그 리터럴을 쓴다.
  - (d) Given 각 어댑터·kind, Then Java `capabilities(kind)`와 Python `capabilities(kind)`의 직렬화가 같다.
  - (e) JDK 17이 없으면 SKIP을 표시한다. SKIP은 green이 아니며 완료 판정 실행에서는 REQ-395가 JDK 17을 강제한다.
  - (f) 형식이 깨진 줄, 알 수 없는 필드, 누락된 `params`가 있는 덤프를 넣으면 parity가 실패한다(음성 selftest 3건).
- 검증 레벨: selftest(`common_lib` `dbjob_sql_parity`)

### REQ-303 — 버전별 값 격리 lint
- 유형: Non-functional / 우선순위: Must
- 설명: 판정기·실행기·`DbJobEnv`·지시서 본문에 어댑터의 버전별 값이 나오지 않는다.
- 수용기준:
  - (a) Given 대상 파일 `dbjob_judge.py`, `detect_dbjob.py`, `run-dbjob-tests/cli.py`, `DbJobEnv.java`, `generate-dbjob-tests/SKILL.md`(지시 단계 본문), When 주석·문서 예시를 마스킹한 뒤 검사, Then 등록 어댑터의 `meta.tables` 값, `prop_keys` 값, `meta.states` 값, `trigger_kinds` 값이 0건이다.
  - (b) Given 위 파일 중 하나에 `"scheduled_tasks"` 리터럴을 넣은 임시 사본, Then lint가 그 파일·줄을 보고하고 실패한다.
  - (c) lint는 `run_selftests.py`가 도는 스위트의 일반 케이스다. 실패하면 그 스위트 결과가 실패이고 경고로 강등되지 않는다.
- 검증 레벨: selftest(`common_lib`)

### REQ-304 — 능력값 기반 판정
- 유형: Functional / 우선순위: Must
- 설명: `dbjob_judge`는 kind 문자열이 아니라 `adapter.capabilities(kind)`로 모드를 정한다(spec §3.1, C-I5).
- 수용기준:
  - (a) Given 가짜 어댑터 `fake_v1`(recurring `retriggerable_in_same_instance=false`)의 recurring 진입점과 `iso_ok=false`(PostgreSQL URL), Then `generation == "unsupported"`, `generation_reasons`에 `no_isolation:` 접두가 있다.
  - (b) Given `fake_v2`(recurring `retriggerable_in_same_instance=true`)의 같은 조건, Then `isolation.mode == "serialized"`, `trigger.path == "db"`.
  - (c) Given `fake_v2`(`supports_inject=false`)의 one-time 진입점 + `data_writable == false` 인코딩, Then `generation == "unsupported"`, 사유 접두 `injection_unavailable:`.
- 검증 레벨: selftest(`inspect-batch`)

### REQ-305 — 가짜 어댑터 수용 테스트
- 유형: Functional / 우선순위: Must
- 설명: 계약만 구현한 가짜 어댑터를 레지스트리에 런타임 주입해도 판정기·실행기·`DbJobEnv`가 수정 없이 동작한다.
- 수용기준:
  - (a) Given `registry.register(fake_v1)` + 정적 소스 `selftest_support/fake_dbjob/`, When `inspect-batch --dbjob fakesched:<id>`, Then batch-map의 `adapter == "fake_v1"`, `meta.tables`가 `fake_runs`를 담고, `trigger.overrides`가 `fake.` 접두 인자로 채워진다.
  - (b) Given (a)의 batch-map, When `run-dbjob-tests --dry-run`, Then 게이트·주차 SQL이 `fake_runs`로 조립된다.
  - (c) Given (a)·(b)의 stdout·batch-map, Then 문자열 `jobrunr`, `scheduled_tasks`, `db-scheduler.`가 0건이다.
  - (a0) 가짜 어댑터 `fake_v1`·`fake_v2`와 정적 소스는 `skills/common_lib/selftest_support/fake_dbjob/`에 있고 능력값은 spec §4.5 표와 같다(계약 selftest가 표 값과 대조).
  - (d) Given Java `FakeAdapter implements DbJobAdapter`, When `DbJobEnv`와 함께 컴파일하고 `DbJobEnv --dry-run <batch-map>`, Then 가짜 어댑터 SQL로 트리거·대기·주차 계획을 출력하고 exit 0이다(DB 없음).
- 검증 레벨: selftest(`inspect-batch`, `run-dbjob-tests`, `generate-dbjob-tests`)

### REQ-306 — 라이브러리 버전 결정
- 유형: Functional / 우선순위: Must
- 설명: 정적 빌드 파일 버전을 쓰고, 프로브 실측이 있으면 그것을 정본으로 한다(spec §4.3).
- 수용기준:
  - (a) Given `pom.xml`에 `<jobrunr.version>9.0.1</jobrunr.version>` 프로퍼티 참조, Then `version == {value:"9.0.1", source:"build"}`.
  - (b) Given `build.gradle`의 `implementation "com.github.kagkarlsson:db-scheduler-spring-boot-starter:16.12.0"`, Then `value == "16.12.0"`, `source == "build"`.
  - (c) Given `gradle/libs.versions.toml`의 버전 카탈로그 항목, Then 같은 값이 해석된다.
  - (d) Given 빌드 `9.0.0`과 `dbjob-startup.json`의 `libs.jobrunr.version == "9.0.1"`, Then `value == "9.0.1"`, `source == "probe"`, 경고에 "실측 우선"이 들어간다.
- 검증 레벨: selftest(`inspect-batch`) + E2E-D11(d)

### REQ-307 — `registry.select` 규칙
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given JobRunr 9.0.1(verified), Then 어댑터 `jobrunr_v9`, 경고 없음.
  - (b) Given 9.1.0(같은 메이저, 미검증), Then `jobrunr_v9` + 경고 `adapter_unverified_minor`, `generation == "supported"`.
  - (c) Given 10.0.0, Then `generation == "unsupported"`, `generation_reasons`에 `unsupported_version: jobrunr 10.0.0`.
  - (d) Given 10.0.0 + `--adapter jobrunr=jobrunr_v9` + `dbjob-startup.json`에 같은 어댑터 id로 실측한 `nudge_ok=true`, Then 허용 + 경고.
  - (e) Given (d)에서 실측 기록이 없음, Then `unsupported` 유지, 사유에 `--probe-startup --adapter` 안내.
  - (f) Given Boot 4 starter(정적 소스 pom), Then `--list`에 등재되고 `generation == "unsupported"`, 사유 접두 `unsupported_version:`(본문 `spring-boot 4`).
  - (g) Given 빌드 파일에서 버전을 찾지 못하고 프로브 전, Then 최신 어댑터를 잠정 선택하고 `version.confirmed == false` + 경고.
- 검증 레벨: selftest(`inspect-batch`) + E2E-D11

### REQ-308 — 어댑터 추가 가이드 문서
- 유형: Non-functional / 우선순위: Must
- 수용기준:
  - (a) Given `skills/generate-dbjob-tests/SKILL.md`, Then 제목 "어댑터 추가 가이드" 절이 있고 spec §4.4의 절차 1~6을 담는다.
  - (b) Given `docs/` 개발 문서, Then 같은 절이 있다.
  - (c) 두 문서 모두 "같은 모양의 버전 변화 = 어댑터 파일만, 새 트리거 의미론 = 계약 확장" 범위 문장을 담는다.
- 검증 레벨: E2E-D16(문자열 grep)

### REQ-309 — DDL 렌더링
- 유형: Functional / 우선순위: Must
- 설명: 어댑터 `ddl()`은 리소스 템플릿의 테이블 이름을 `meta(props)`로 치환한 DDL 문자열을 돌려준다(G-I4).
- 수용기준:
  - (a) Given `db-scheduler.table-name=my_tasks`, When `dbscheduler_v16.ddl("mysql", props, [])`, Then `strategy == "files"`, `rendered`에 `CREATE TABLE my_tasks`가 있고 `scheduled_tasks`가 없다.
  - (b) Given 테이블 이름 `bad-name;`(식별자 규칙 위반), Then `strategy == "unknown"`이고, 해당 진입점의 `iso_ok`가 거짓이 된다.
  - (c) Given 앱 마이그레이션 파일에 `CREATE TABLE scheduled_tasks`, Then `strategy == "app_migration"`.
  - (d) Given JobRunr 기본, Then `strategy == "library_auto"`. Given `jobrunr.database.skip-create=true` + 마이그레이션에 `jobrunr_jobs` 없음, Then `strategy == "unknown"`.
- 검증 레벨: selftest(`common_lib`)

### REQ-310 — 템플릿 리터럴의 출처
- 유형: Functional / 우선순위: Must
- 설명: SQL 템플릿의 상태 리터럴·시각 상수는 `meta.states`·`meta.instance_recurring`·`meta.far_past`·`meta.far_future`에서 렌더링된다(L-I8).
- 수용기준:
  - (a) Given `meta.states.scheduled = "X_SCHED"`로 바꾼 meta, Then `jobrunr_v9.sql_templates(meta)["targetRow"]`에 `'X_SCHED'`가 들어가고 `'SCHEDULED'`가 없다.
  - (b) Given `meta.instance_recurring = "rec"`, Then `dbscheduler_v16`의 `nudge`·`park`에 `'rec'`가 들어간다.
- 검증 레벨: selftest(`common_lib`)

### B. 탐지·판정 (`inspect-batch --dbjob`)

### REQ-311 — JobRunr recurring 진입점 탐지
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given fixture `tests/springboot-dbjob`, When `inspect-batch --list`, Then `jobrunr:settle-daily`, `jobrunr:weekly-report`, `jobrunr:chain-kickoff`, `jobrunr:heartbeat`가 `kind == "db_job"`, `lib == "jobrunr"`로 출력된다.
  - (b) Given `--dbjob jobrunr:settle-daily`, Then `file_stem == "jobrunr-settle-daily"`, `pascal_name == "JobrunrSettleDaily"`, `start_method.class`/`method`가 `@Recurring` 메서드다.
  - (c) Given 정적 소스 `jobScheduler.scheduleRecurrently("dyn-a", Cron.daily(), () -> svc.run())`, Then `jobrunr:dyn-a`가 등재되고 `start_method == svc.run`, `start_method.lambda == true`.
  - (d) Given `@Recurring(cron="${app.jobs.settle-cron}")`, Then `trigger.schedule.externalized == true`, `property == "app.jobs.settle-cron"`.
- 검증 레벨: 하네스(#1, #2) + selftest

### REQ-312 — db-scheduler 진입점 탐지
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given fixture, When `--list`, Then `dbscheduler:purge-expired`, `dbscheduler:partner-sync`(recurring), `dbscheduler:notify-user`, `dbscheduler:send-mail`, `dbscheduler:rebuild-cache`(one-time)가 `db_job`으로 출력된다.
  - (b) Given `Tasks.oneTime("notify-user", String.class).execute((inst, ctx) -> notifyService.notify(inst.getData()))`, Then `start_method == NotifyService#notify`, `data.class == "java.lang.String"`.
  - (c) Given `RecurringTask`/`OneTimeTask` 하위 클래스(정적 소스), Then 같은 kind로 등재되고 `start_method`는 `executeRecurringly`/`executeOnce` 재정의 메서드다.
  - (d) Given 람다 본문이 메서드 호출 하나가 아님(정적 소스), Then `start_method`는 감싼 `@Bean` 메서드이고 경고가 기록된다.
- 검증 레벨: 하네스(#1, #3, #4, #5) + selftest

### REQ-313 — 미지원 형태 등재
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given `Tasks.recurringWithPersistentSchedule(…)`(정적 소스), Then 등재되고 `generation == "unsupported"`, 사유 접두 `persistent_schedule:`.
  - (b) Given Mongo/InMemory `StorageProvider` 빈(정적 소스), Then JobRunr 진입점이 `unsupported`, 사유 접두 `non_sql_storage:`.
  - (c) Given 대상 스케줄이 `-`(정적 소스), Then `unsupported`, 사유 접두 `schedule_disabled:`.
- 검증 레벨: selftest + E2E-D9①(정적 `--list`)

### REQ-314 — `--list` 계약과 EntryPoint 모델
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given fixture `--list`, Then 각 `db_job` 행이 한 줄 JSON(3a Ruling 10)이고 열 `kind, name, lib, adapter, trigger.kind, trigger.path, isolation.mode, generation`을 가진다.
  - (b) Given fixture, Then `index.json`의 `kinds.db_job == 9`. Given db_job 진입점이 없는 1·2·3a fixture, Then `kinds`에 `db_job` 키가 없다.
  - (c) Given db_job batch-map, When `entry_point.load_batch_map`, Then `kind == "db_job"`, `start_methods == [StartMethod(<class>, <method>, "dbjob")]`, `file_stem()`이 저장값을 돌려준다.
  - (d) `--dbjob-isolation`을 `--dbjob` 없이 주면 exit 2.
- 검증 레벨: 하네스(#1) + selftest(`entry_point`, `inspect-batch`)

### REQ-315 — 설정 해석 fail-closed
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given `@Recurring(cron="${missing.cron}")`이고 값이 없음(정적 소스), Then `generation == "unsupported"`, 사유 접두 `unresolved_property: missing.cron`. `plan-tests`가 케이스를 만들지 않는다.
  - (b) Given 위 + `--prop missing.cron="0 0 1 * * *"`, Then `generation == "supported"`.
  - (c) Given `jobrunr.database.datasource=other`, Then `iso_ok == false`이고 JobRunr recurring은 `unsupported`(사유 `no_isolation:`).
- 검증 레벨: selftest

### REQ-316 — 데이터 인코딩 판정
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given `Tasks.oneTime("rebuild-cache")`, Then `data.encoding == "void"`.
  - (b) Given 기본 Java 직렬화 + `String.class`, Then `java_builtin`.
  - (c) Given 기본 Java 직렬화 + SUT 고유 `MailRequest.class`, Then `java_custom`.
  - (d) Given `@Profile("json")` `DbSchedulerCustomizer`가 `JacksonSerializer`를 반환하고 `--spring-profile json`, Then `send-mail`·`notify-user` 모두 `json`. 프로필 없이는 (b)(c) 결과.
  - (e) Given JobRunr 진입점, Then `data.encoding == "n/a"`.
- 검증 레벨: 하네스(#4, #5) + selftest + E2E-D6

### REQ-317 — tid 상관 판정
- 유형: Functional / 우선순위: Must
- 설명: 3a 데이터 흐름 추적을 one-time 데이터에 적용하고, `instance_id` 모드를 추가한다.
- 수용기준:
  - (a) Given `notify-user`(String 데이터 → `NOTIFICATION.user_id` INSERT), Then `correlation.mode == "payload_field"`, `field == "$data"`.
  - (b) Given 핸들러가 `inst.getId()`를 INSERT 값에 씀(정적 소스), Then `mode == "instance_id"`.
  - (c) Given `rebuild-cache`(`rebuilds = rebuilds + 1`), Then `mode == "none"`.
  - (d) Given 데이터 필드가 SELECT에만 쓰임(정적 소스), Then `mode == "uncertain"`.
  - (e) Given `send-mail`(json 프로필, `mailId → MAIL_LOG.mail_id`), Then `mode == "payload_field"`, `field == "mailId"`.
- 검증 레벨: selftest + 하네스(#4)

### REQ-318 — 격리 모드 판정표
- 유형: Functional / 우선순위: Must
- 설명: spec §3.1 표 10행을 첫 일치 규칙으로 적용한다.
- 수용기준:
  - (a) 행 1: 어댑터 실패·`nudge_ok=false`·미해석·`coexisting_conflict`·`target_reexec` → `unsupported`(각 사유 1건씩 selftest).
  - (b) 행 2: fixture `settle-daily`(MySQL) → `isolated_instance`, `path == "db"`.
  - (c) 행 3: JobRunr recurring + PostgreSQL URL → `unsupported`.
  - (d) 행 4: db-scheduler recurring + PostgreSQL → `serialized`, `trigger.mode == "nudge"`.
  - (e) 행 5: `send-mail`(기본 프로필, `injection.supported=true`) → `isolated_instance`, `path == "inject"`.
  - (f) 행 6: `java_custom` + `injection.supported=false` → `unsupported`.
  - (g) 행 7: `notify-user` → `shared_correlated`.
  - (h) 행 8: 상관 `uncertain` → `serialized`, `pending_choice == true`.
  - (i) 행 9: `rebuild-cache`(MySQL) → `isolated_instance`, `path == "db"`.
  - (j) 행 10: 상관 `none` one-time + PostgreSQL → `serialized`.
  - (k) `parallel_safety.verdict`: `shared_correlated`·`isolated_instance` → `partitioned`, `serialized` → `shared_scan`.
  - (l) Given 상관 `payload_field` one-time + 대상 테이블을 쓰는 `parkable == false` 동거 잡(정적 소스), Then `shared_correlated`가 아니고 MySQL이면 `isolated_instance`(행 9)다.
- 검증 레벨: selftest(`inspect-batch`) + 하네스(#2~#5)

### REQ-319 — 강제 플래그 `--dbjob-isolation`
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `shared_correlated`를 recurring에 강제 → exit 2, 메시지 "recurring 은 tid 상관 불가".
  - (b) `serialized`를 `retriggerable_in_same_instance == false` 진입점(`jobrunr:settle-daily`)에 강제 → exit 2.
  - (c) `isolated_instance`를 `iso_ok == false` 진입점에 강제 → 모드 유지 + 경고.
  - (d) `shared_correlated`를 상관 `none` one-time에 강제 → 모드 유지 + 경고 "거짓 실패 가능".
  - (e) `serialized`를 `rebuild-cache`에 강제 → `isolation.mode == "serialized"`, `forced == "serialized"`.
  - (f) `shared_correlated`·`serialized`를 쓰기 불가 데이터(`java_custom`) one-time(`send-mail`)에 강제 → exit 2, 메시지 "주입 경로는 isolated_instance 만".
- 검증 레벨: selftest + E2E-D8(e)

### REQ-320 — `trigger.mode` 판정
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) JobRunr recurring → `nudge`.
  - (b) db-scheduler 하드코딩 `DAILY`/cron(`purge-expired`) → `nudge`.
  - (c) db-scheduler 외부화 스케줄(`partner-sync`) → `startup`, `trigger.overrides`에 `--app.dbs.sync-schedule=FIXED_DELAY|86400s`.
  - (d) one-time DB 경로 → `insert`. one-time 주입 경로 → `inject`.
  - (e) `serialized` db-scheduler recurring → 스케줄과 무관하게 `nudge`.
- 검증 레벨: selftest + 하네스(#2, #3)

### REQ-321 — 동거 잡 기록과 충돌 판정
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given fixture `--dbjob jobrunr:settle-daily`, Then `coexisting[]`에 나머지 recurring 진입점이 모두 있고 각각 `lib, id, schedule, externalized, parkable, window_risk, tables`를 가진다.
  - (b) Given `heartbeat`(하드코딩 `PT30S`, `HEARTBEAT`만 씀), Then `window_risk == true`, 경고 1건, 대상 `generation == "supported"`.
  - (c) Given 대상 테이블을 쓰는 비대상 하드코딩 `FixedDelay`(정적 소스), Then 대상 `generation == "unsupported"`, 사유 접두 `coexisting_conflict:`. 대상이 주입 경로여도 같다(C-I11).
  - (d) Given `recurringWithPersistentSchedule` 동거 잡, Then `parkable == false`.
  - (e) Given 하드코딩 cron 동거 잡, Then `cron6`와 `zone`이 기록된다.
- 검증 레벨: selftest + E2E-D9①

### REQ-322 — 대상 재실행 정적 판정 (`target_reexec`)
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given db-scheduler 대상 하드코딩 `FixedDelay.ofSeconds(10)`, Then `unsupported`, 사유 접두 `target_reexec:`.
  - (b) Given db-scheduler 대상 하드코딩 cron, 최소 발화 간격 ≤ W(예: `0 */5 * * * *`), Then `target_reexec`.
  - (c) Given JobRunr 대상 하드코딩 `interval="PT5M"`, Then `target_reexec`.
  - (d) Given JobRunr 대상 하드코딩 cron 최소 간격 ≤ W(예: `*/10 * * * *`), Then `target_reexec`.
  - (e) Given JobRunr 대상 `interval="PT6H"`(`chain-kickoff`), Then `supported`.
- 검증 레벨: selftest + E2E-D9①

### REQ-323 — SUT 오버라이드 기록
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given JobRunr 대상, Then `trigger.overrides`에 `--jobrunr.background-job-server.enabled=true`, `--jobrunr.background-job-server.poll-interval-in-seconds=5`, `--jobrunr.jobs.default-number-of-retries=0`, `--jobrunr.jobs.retry-back-off-time-seed=3600`, `--jobrunr.dashboard.enabled=false`, `--jobrunr.miscellaneous.allow-anonymous-data-usage=false`가 있다.
  - (b) Given JobRunr 대상이 없는 db-scheduler 진입점(JobRunr도 앱에 있음), Then `--jobrunr.background-job-server.enabled=false`, `--jobrunr.dashboard.enabled=false`, `--jobrunr.miscellaneous.allow-anonymous-data-usage=false`가 있다.
  - (c) Given 모든 진입점, Then `--db-scheduler.polling-interval=1s`, `--db-scheduler.delay-startup-until-context-ready=true`, `--spring.batch.job.enabled=false`, `--spring.quartz.auto-startup=false`가 있다.
  - (d) Given 외부화 비대상(`settle-cron`, `sync-schedule`), Then `--app.jobs.settle-cron=-`, `--app.dbs.sync-schedule=-`.
  - (e) Given JobRunr 외부화 대상 cron, Then `--<key>=0 0 1 1 *`. interval이면 `P365D`.
  - (f) 공유 모드 진입점에는 `shared_overrides[]`가 같은 규칙으로 채워지되 외부화 dbjob 스케줄 인자는 넣지 않는다. 대신 `shared_schedule_overrides[]`에 앱의 외부화 recurring마다 `{property, entry, disable_value, target_value}`를 기록하고, `target_value`는 자신이 `serialized` recurring 대상일 때만 채운다. 합성 `shared_sut.compose_schedule_overrides(maps)`: 같은 property에서 run의 공유 진입점 자신의 `target_value`가 다른 진입점의 `disable_value`를 이기고, 그 밖은 `disable_value`다(외부화 recurring 2개가 모두 `serialized`인 selftest — 둘 다 자기 값, run에 없는 진입점은 `-`).
- 검증 레벨: selftest + 하네스(#2)

### REQ-324 — 판정 결과 필드
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `generation_reasons`의 각 항목은 닫힌 집합 `unsupported_version:`, `nudge_failed:`, `unresolved_property:`, `no_isolation:`, `injection_unavailable:`, `coexisting_conflict:`, `target_reexec:`, `persistent_schedule:`, `non_sql_storage:`, `schedule_disabled:`, `unsupported_time_type:` 중 하나로 시작한다(selftest가 모든 사유 경로를 순회하고, 집합 밖 접두가 0건임을 확인).
  - (c) `injection_unavailable:`의 하위 사유는 `unprobed`, `json`, `loader`, `override` 중 하나다.
  - (b) batch-map에 `adapter`, `adapter_java_class`, `version{value, source, confirmed}`, `meta`가 있다.
- 검증 레벨: selftest

### REQ-325 — `injection.supported` 정의
- 유형: Functional / 우선순위: Must
- 설명: Boot 로더 레이아웃 ∧ override.jar 기동 ∧ JSON 바인딩 가능(G-I3).
- 수용기준:
  - (a) Given `dbjob-startup.json`의 `injection_ok=true`, `injection_json_ok=true`, Then `injection.supported == true`.
  - (b) Given `injection_json_ok=false`, Then `false`이고 `java_custom` 진입점은 `injection_unavailable: json`.
  - (c) Given `dbjob-startup.json` 없음, Then `injection.supported == "unknown"` + 경고 "`run-dbjob-tests --probe-startup` 필요".
  - (d) Given (c) 상태의 `java_custom` 진입점(잠정 판정), Then `generation == "unsupported"`, 사유 `injection_unavailable: unprobed`. 프로브 뒤 재판정에서 (a)·(b) 규칙으로 다시 정해진다.
- 검증 레벨: selftest

### REQ-326 — 프로브 결과 반영 재판정
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given `libs.jobrunr.nudge_ok=false`, When `--dbjob jobrunr:settle-daily` 재실행, Then `unsupported`, 사유 접두 `nudge_failed:`.
  - (b) Given 프로브 기록이 있음, Then `version.confirmed == true`, `version.source == "probe"`.
  - (c) Given `libs.dbscheduler.far_future == "TIMESTAMP '2037-12-31 00:00:00'"`, Then batch-map `meta.far_future`가 그 값이다.
  - (d) Given `libs.<lib>.time_type`이 `datetime`/`timestamp`가 아님, Then 그 lib의 DB 경로 진입점이 `unsupported`, 사유 접두 `unsupported_time_type:`.
- 검증 레벨: selftest + E2E-D10(a)

### C. 환경 (`prepare-test-env`)

### REQ-327 — compose 서비스
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given fixture(MySQL), Then 산출 compose에 `dbjob`(profiles `[dbjob]`, entrypoint `java -jar /app/app.jar`, `TZ: UTC`, jacoco 볼륨)과 `dbjob-isolated`(`./bbtg-override:/bbtg:ro`, PropertiesLauncher entrypoint, `restart: "no"`)가 있다.
  - (b) Given PostgreSQL 프로젝트(selftest 임시), Then `dbjob-isolated`가 없고 경고가 있으며, `SPRING_DATASOURCE_URL`이 `?options=-c%20TimeZone=UTC`를 포함한다.
  - (c) 산출물에 `dbjob.present`, `libs[]`, `ddl`, `datasource_separate`가 있다.
- 검증 레벨: 하네스(#7) + selftest

### REQ-328 — DDL 산출
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given fixture + `--write-ddl docker/init-db`, Then `04-dbscheduler-mysql.sql`이 생성되고 어댑터 `ddl().rendered`와 같다.
  - (b) Given 앱 마이그레이션에 `scheduled_tasks`, Then 파일을 쓰지 않고 `ddl.strategy == "app_migration"`.
  - (c) JobRunr용 DDL 파일은 쓰지 않는다.
  - (d) `isolation.db_per_test.ddl_files`에 업무 DDL과 `04-dbscheduler-<db>.sql`이 들어간다.
  - (e) `INFRA_DDL_MARKERS`(Python `startup_probe`·Java `TestSchema`)에 `dbscheduler`가 있어 `app_migration` 전략에서도 `04-…` 파일이 적용된다(두 언어 selftest).
- 검증 레벨: selftest + 하네스(#7)

### D. 지원 클래스·오버라이드 (`generate-dbjob-tests/templates`)

### REQ-329 — `DbJobEnv` 어댑터 디스패치와 단계 해석
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given batch-map `adapter_java_class == "DbScheduler16Adapter"`, Then `DbJobEnv`가 같은 패키지의 그 클래스를 `Class.forName`으로 얻는다. 없는 이름이면 `AssertionError("어댑터 클래스 없음: …")`.
  - (b) `DbJobEnv`는 `capabilities().trigger_steps`를 순서대로 실행한다: `--dry-run`이 `jobrunr_v9` recurring에 대해 `await_row → guard_original → nudge`, `dbscheduler_v16` recurring nudge에 대해 `nudge → repark_after` 계획을 출력한다.
  - (c) `DbJobEnv.json(literal)`은 UTF-8 바이트를 돌려준다.
- 검증 레벨: selftest(`generate-dbjob-tests`)

### REQ-330 — JobRunr 트리거
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `trigger()`는 `targetRow`가 1행을 돌려줄 때까지 500ms 간격으로 기다린다. 시한은 `max(allowance, test.dbjob.startup-allowance) + 2 × meta.poll_seconds + 10초`(`jobrunr_v9`는 `meta.poll_seconds = 5`)이고, 넘기면 `AssertionError("JobRunr SCHEDULED 행 미생성: recurringJobId=… backgroundjobservers=<n>")`.
  - (b) nudge SQL은 `version` 컬럼을 바꾸지 않는다(SQL 문자열 검사).
  - (c) 갱신 0행이면 1초 간격으로 최대 5회 재시도하고, 끝내 0행이면 `AssertionError("nudge 0행 …")`.
  - (d) 런타임: 당긴 행이 SUCCEEDED가 된다(E2E-D3).
- 검증 레벨: selftest(가짜 DB 응답 순수 함수) + E2E-D3

### REQ-331 — JobRunr 완료 해석
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `interpret("jobrunr.recurring", {state:SUCCEEDED}, null)` → `DONE_OK`(완료 열거는 중립 이름 `DONE_OK`·`DONE_ERR`·`PENDING`·`GONE`).
  - (b) `{state:FAILED}` → `DONE_ERR`.
  - (c) `{state:SCHEDULED, failed_once:1}` → `DONE_ERR`.
  - (d) `{state:SCHEDULED, failed_once:0}`·`ENQUEUED`·`PROCESSING` → `PENDING`.
  - (e) `{state:DELETED}`·행 없음 → `GONE`, `awaitCompletion`이 `AssertionError("잡 행 소실: …")`.
  - (f) 런타임: `@Job(retries=2)` 실패 잡이 (c) 경로로 `failed()`가 된다(E2E-D3).
- 검증 레벨: selftest + E2E-D3

### REQ-332 — db-scheduler recurring 트리거·완료
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) 트리거 직전 `last_success`, `last_failure`, `consecutive_failures`를 기준선으로 저장한다.
  - (b) nudge 갱신 0행(`picked=1`)이면 1초 × 최대 5회 재시도.
  - (c) `picked=0`이고 `last_success`가 기준선과 다르면(NULL → 값 포함) `DONE_OK`, `last_failure`가 다르면 `DONE_ERR`, 그 밖은 `PENDING`(순수 함수 selftest 3건).
  - (d) `startup` 모드는 nudge 없이 기준선 NULL에서 같은 판정을 쓴다.
- 검증 레벨: selftest + E2E-D4

### REQ-333 — db-scheduler one-time INSERT·완료·정리
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `insertOneTime` SQL은 `consecutive_failures`를 0으로, `execution_time`을 `far_past`로, `picked=0`, `version=1`로 넣고 `priority`를 넣지 않는다(SQL 문자열 검사).
  - (b) Given 프로브 ②의 `column_flags`에서 `priority` NOT NULL, Then 어댑터가 `priority`를 포함한 변형을 쓴다.
  - (c) 완료: 행 없음 → `DONE_OK`, `consecutive_failures ≥ 1` → `DONE_ERR`, `picked=1` → `PENDING`.
  - (d) `cleanup`은 `picked = 0`인 그 행만 지운다. recurring 핸들에는 no-op.
  - (e) 런타임: 실패 케이스 teardown 뒤 그 `task_instance` 행이 0건이다(E2E-D5).
- 검증 레벨: selftest + E2E-D5

### REQ-334 — 주차 SQL과 수렴 규칙
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) keep 목록이 비면 `park`·`unparkedCount`에 `NOT IN` 절이 없다(두 어댑터).
  - (b) `unparkedCount`는 이미 `far_future`인 행을 세지 않는다(`<> far_future` 조건).
  - (c) 주차 루프는 spec §2.5 의사코드(`park → count → 0이면 streak+1, 아니면 streak=0 → streak == 2면 종료`)를 따른다. 가짜 count 응답 `[1, 0, 1, 0, 0]`에서 park 실행 횟수는 5회다(순수 함수 selftest).
  - (c2) count 조회가 SQL 오류를 내면 0이 아닌 값으로 센다: 응답 `[0, 오류, 0, 0]`에서 park 실행 4회.
  - (d) 시한(준비 시한)을 넘기면 미준비 항목 `park:<n>`을 보고한다.
- 검증 레벨: selftest(`generate-dbjob-tests`, `run-dbjob-tests`)

### REQ-335 — `far_future` 선택
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given 시각 컬럼 `DATA_TYPE`이 `datetime` 또는 PostgreSQL `timestamp with time zone`/`timestamp without time zone`, Then 프로브가 `far_future = TIMESTAMP '2099-01-01 00:00:00'`을 기록한다.
  - (b) Given `"timestamp"`, Then `TIMESTAMP '2037-12-31 00:00:00'`.
  - (c) Given 그 밖의 형(예: `bigint`), Then `libs.<lib>.time_type`에 그 값을 기록하고 REQ-326d로 이어진다.
- 검증 레벨: selftest(`run-dbjob-tests` 프로브 순수 함수)

### REQ-336 — 테스트별 인스턴스 수명 (`startInstance`)
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `--dry-run`이 조립하는 명령은 `docker compose … run -d --name bbtg-<RUN>-<tid> --label bbtg.run=<RUN> -e TZ=UTC -e JAVA_TOOL_OPTIONS=… dbjob --spring.datasource.url=<schema.containerJdbcUrl()> <trigger.overrides…> <extraArgs…>`다.
  - (b) 준비 조건은 컨테이너 running + `required_tables` + 활성 recurring 행 전부 + 주차 수렴이다. 하나라도 시한을 넘기면 `AssertionError("인스턴스 미준비: 미충족=<항목> …")` 후 정리된다.
  - (c) `close()`는 `docker stop -t 10` → `docker rm` → run record이고, 두 번 불러도 안전하다.
  - (d) 런타임: E2E-D3·D4 종료 후 `bbtg-<RUN>-T…` 컨테이너 0건.
- 검증 레벨: selftest + E2E-D3·D4

### REQ-337 — 런타임 가드
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) 동거 하드코딩 cron의 다음 발화가 "기동~주차" 구간(allowance + 2 × poll + 10초) 안이면 컨테이너를 띄우지 않고 `AssertionError("동거 하드코딩 스케줄 <id> 이 주차 전에 발화 …")`(`BBTG_NOW` 주입 dry-run selftest).
  - (b) JobRunr 대상: 당기기 직전 `originalScheduledAt(row)`가 관측 창 안이면 당기지 않고 즉시 실패하며 메시지에 "환경적 — 다른 시각에 재실행"이 있다.
  - (c) db-scheduler nudge 대상: 다음 발화가 관측 창 안이면 같은 방식으로 즉시 실패.
  - (d) db-scheduler nudge 대상: 완료 뒤 `parkTarget`이 실행돼 대상 행 `execution_time == far_future`(selftest 순서 검사 + E2E-D4 행 조회).
  - (e) `DbJobEnv.invoke`도 (a) 가드를 거친다(C-I11).
  - (f) 런타임: 사본 batch-map의 `cron6`를 리스트 `["*/10 * * * * *"]`(10초마다 발화)로 바꾼 실행에서 컨테이너 미기동 + (a) 메시지(E2E-D9②). 고정 오프셋(지금+20초)은 mvn·실행기 기동 지연 뒤 가드 창을 벗어날 수 있어 쓰지 않는다.
- 검증 레벨: selftest + E2E-D4·D9

### REQ-338 — `InvokeLauncher` 매개변수화와 2차 불변
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `InvokeLauncher.buildCommand(tid, Spec, extraArgs)`와 `launch(tid, Spec, extraArgs, timeout)`가 있다.
  - (b) 기존 `buildCommand(tid, target, extraArgs)`의 `--dry-run` 출력이 변경 전 2차 selftest 기대값과 바이트 단위로 같다(`@Scheduled`·Quartz 대상 각 1건).
  - (c) dbjob 주입 argv는 서비스 `test.dbjob.inject-service`, `--spring.main.sources=io.bbtg.override.BbtgOverrideConfig,io.bbtg.override.DbJobInvokeRunner`, `--bbtg.invoke.mode=block-only`, `--bbtg.dbjob.task=…`, `--bbtg.dbjob.instance=<tid>-1`, `--bbtg.dbjob.data-b64=…`, `trigger.overrides[]`를 담고 `--bbtg.invoke.target`·`--bbtg.invoke.exit`을 담지 않는다.
- 검증 레벨: selftest(`generate-dbjob-tests`, `generate-scheduled-tests`)

### REQ-339 — `BbtgOverrideConfig` `block-only` 모드
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `bbtg.invoke.mode` 미지정(기본 `invoke`)이면 2차 동작과 출력이 그대로다(2차 selftest·E2E-S1 불변).
  - (b) `block-only`이면 `@Scheduled` no-op 차단은 유지하고 ready 리스너가 `BBTG_INVOKE` 줄을 출력하지 않는다(최소 컨텍스트 selftest의 stdout에 `BBTG_INVOKE` 0건).
- 검증 레벨: selftest(`generate-scheduled-tests`) + E2E-D17(2차 S1)

### REQ-340 — `parseInvoke` 접두 필터
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given stdout에 `BBTG_INVOKE target=none result=OK`와 `BBTG_INVOKE target=dbscheduler:send-mail result=ERROR exception=TaskFailed`가 차례로 있음, When `parseInvoke(stdout, "dbscheduler:")`, Then `ok() == false`, `exceptionFqn() == "TaskFailed"`.
  - (b) Given 접두 일치 줄이 없음, Then `AssertionError("호출기 미기동 …")`.
  - (c) 기존 `parseInvoke(stdout)`(접두 없음)는 첫 줄을 고르는 2차 동작이 그대로다.
- 검증 레벨: selftest(`generate-scheduled-tests`)

### REQ-341 — `DbJobInvokeRunner`
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) db-scheduler jar 없이 컴파일된다(리플렉션 전용).
  - (b) 대상 태스크가 없으면 `BBTG_INVOKE target=dbscheduler:<name> result=ERROR exception=TaskNotFound`(message 에 `candidates: [<…>]`) + exit 1. 이미 같은 인스턴스 행이 있으면 `exception=InstanceExists` + exit 1.
  - (c) 스케줄러가 30초 안에 시작하지 않으면 `exception=SchedulerNotStarted` + exit 1.
  - (d) 성공 시 `result=OK` + exit 0, 실행 행이 사라진 뒤에만 출력한다.
  - (e) `consecutive_failures ≥ 1`이면 `exception=TaskFailed` + exit 1. 시한 초과면 `exception=InvokeTimeout`.
  - (f) 호출 전에 비대상 recurring 실행을 `far_future`로 reschedule한다(E2E-D7에서 `EXPIRING_ITEM` 불변). reschedule 이 던지면(picked·동시 삭제) 행마다 재시도해 수렴시키고, 시한(`bbtg.dbjob.park-timeout-ms`) 후에도 남으면 `exception=ParkFailed` + exit 1. 기동 대기(`min(30s, timeout-ms)`)·주차 수렴·`InvokeTimeout`은 서로 별도 예산이다.
  - (g) `--bbtg.dbjob.probe=json`이면 호출 없이 `json=bean|class` 결과를 출력하고 exit 0, 바인딩 불가면 exit 1.
  - (h) 주입 컨텍스트에 들어가는 `io.bbtg.override` 빈 정의는 4개이고 빈 이름은 `bbtgLastSchedulingConfigurer`, `bbtgLastSchedulingConfigurerRegistrar`, `bbtgOverrideConfig`, `dbJobInvokeRunner`다(예상값 — 구현 전에 2차 최소 컨텍스트로 실측해 고정, 다르면 실측값으로 이 문장을 고치고 변경 이력에 남긴다).
- 검증 레벨: (a)(b)(c)(e)(g)(h)는 러너 단위 selftest — db-scheduler와 같은 리플렉션 이름을 가진 가짜 `Scheduler`·`SchedulerClient`·`Task` 스텁으로 실행(`TaskNotFound`, `SchedulerNotStarted`, `TaskFailed`, `InvokeTimeout`, `json=class`/바인딩 불가 각 1건). (d)(f)는 E2E-D7, (g)의 실제 SUT 경로는 E2E-D2a.

### REQ-342 — `JavaSerial`
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `JavaSerial.of("abc")`를 `ObjectInputStream`으로 읽으면 `"abc"`.
  - (b) `java.`로 시작하지 않는 클래스 인스턴스를 넘기면 `IllegalArgumentException`.
- 검증 레벨: selftest

### REQ-343 — 잡 완료 대기 헬퍼 (`awaitJobsDone`)
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) 서명이 일치하는 비-recurring 잡이 1건 이상이고 모두 SUCCEEDED/FAILED가 되면 반환한다.
  - (b) 시한까지 `ENQUEUED`에 머물면 `AssertionError`에 "서버 미기동 가능성(jobrunr.background-job-server.enabled)"이 들어간다(`--dry-run` 순수 함수).
  - (c) 런타임: `chain-kickoff` 테스트가 후속 잡 완료 후 `CHAIN_LOG` 2행을 확인한다(E2E-D15).
  - (d) `generate-tests` 지시서에 `enqueue` 탐지 시 이 헬퍼 안내 문장이 있다.
- 검증 레벨: selftest + E2E-D15·D16

### E. 실행기 (`run-dbjob-tests`)와 공유 SUT 골격

### REQ-344 — CLI 계약과 종료 코드
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) spec §6.5의 인자를 받는다(`--help`에 전부 등장).
  - (b) 종료 코드: 0 green, 1 테스트 실패(타임아웃·0건 포함), 3 precheck·준비·프로브 실패·예기치 않은 예외(정리 후), 4 누수, 130 중단(가짜 docker selftest 경로별 1건).
  - (c) 실행 건수 0이면 exit 1 + "실행 건수 0".
  - (d) 우선순위는 130 > 3·1(먼저 정해진 값) > 4다: 중단 중 누수가 있어도 130, 테스트 실패와 누수가 함께면 1, 누수는 다른 결과가 0일 때만 4.
  - (e) 공유 SUT 사망은 0을 1로 올리고, 1·3은 그대로 둔다.
  - (f) 가짜 docker selftest가 겹친 경로 4건(중단+누수, 실패+누수, 사망+green, 사망+precheck 실패)을 확인한다. 같은 입력에서 `run-listener-tests` `main`과 같은 코드를 낸다.
- 검증 레벨: selftest

### REQ-345 — 정적 precheck
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) batch-map(kind `db_job`)이 없으면 exit 3.
  - (b) compose에 `dbjob`이 없으면 exit 3. 주입 테스트가 있는데 `dbjob-isolated`·`/bbtg` 볼륨·PropertiesLauncher·`override.jar` 중 하나라도 없으면 exit 3.
  - (c) `dbjob-startup.json`이 없으면 exit 3("`--probe-startup` 먼저").
  - (d) 대상 진입점 중 `generation != "supported"`가 있으면 exit 3 + 사유.
  - (e) batch-map `version.value` ≠ `dbjob-startup.json` 실측이면 exit 3("inspect-batch 재실행").
- 검증 레벨: selftest

### REQ-346 — 공유 SUT 수명주기
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) 공유 모드 테스트가 있으면 run 스키마 `<base>_T<runId>dbj`를 만들기 전에 레지스트리에 `+`를 기록한다.
  - (b) 공유 SUT 명령은 `… run -d --name bbtg-<RUN>-dbjob --label bbtg.run=<RUN> … dbjob --spring.datasource.url=<run 스키마> <shared_overrides 합집합> <--prop>`이다.
  - (c) 테스트 JVM sys prop에 `test.dbjob.shared.db-url`, `test.dbjob.shared.container`, `test.db.url`(= run 스키마), `test.dbjob.batch-map-dir`, `test.dbjob.service`, `test.dbjob.inject-service`, `test.dbjob.startup-allowance`, `test.dbjob.launcher-class`가 있다.
  - (d) 정상 종료 시 `docker stop -t 10` → `docker rm` → run 스키마 DROP → 레지스트리 `-`.
  - (e) 공유 SUT exec 이름은 `batch-T<runId>DBJS0000.exec`이고 머지 대상에 포함된다.
  - (f) `--no-shared`인데 공유 모드 테스트가 있으면 exit 3.
- 검증 레벨: selftest + E2E-D5

### REQ-347 — 준비 게이트
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) 게이트는 ① 컨테이너 running ② `Started … in N seconds` ③ 공유 대상 lib의 `required_tables` ④ 활성 recurring 행 ⑤ 주차 수렴(REQ-334c)과 `serialized` recurring 대상 `picked=0`을 모두 확인한다(가짜 docker selftest가 각 항목 미충족 시 그 항목 이름을 보고).
  - (b) 시한을 넘기면 "준비 게이트 시한 초과" + 미준비 항목 + 로그 tail, exit 3, 컨테이너·run 스키마 정리.
  - (c) 게이트 중 컨테이너가 죽으면 즉시 exit 3 + 로그 tail.
  - (d) 런타임: `--ready-timeout 1`에서 (b)와 잔존 0(E2E-D14).
- 검증 레벨: selftest + E2E-D14

### REQ-348 — `--probe-startup`
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) batch-map(kind `db_job`)이 없으면 exit 3("inspect-batch --dbjob 을 먼저").
  - (b) 결과 파일에 `startup_seconds`, `recommended_allowance_seconds`, `grant_ok`, `tables_ok`, `libs.<lib>.{version, adapter, time_type, far_future, column_flags, nudge_ok, fire_seconds}`, `injection_ok`, `injection_json_ok`, `injection_loader_ok`, `injection_override_ok`, `loader_path`, `launcher_class`가 있다(`injection_ok` = loader ∧ override)). 실행하지 않은 ⑤의 `injection_override_ok`·`injection_json_ok`는 `null`(사유 `injection_skipped`), `false`는 실측 실패다. `JacksonMissing`은 `override_ok=true`·`json_ok=false`·exit 0. `failed_step`(null|startup|grant|jar|inject|tables|nudge)·`probe_fatal`(startup·grant·jar·inject만 true)을 가지며 소비자는 fatal 파일만 프로브 없음으로 본다. 프로브 대상은 `trigger.mode`가 nudge/insert인 진입점이고, nudge는 영향 행 0이면 최대 5번 재시도하고 어댑터 완료 해석의 종단 상태까지 본다.
  - (c) 라이브러리 버전은 `BOOT-INF/lib`의 어댑터 `jar_pattern` 일치로 정한다.
  - (d) ④ 발화 실측이 실패하면 `nudge_ok=false`, `error`를 기록하고 exit 3.
  - (e) 비-Boot jar이면 ⑤를 건너뛰고 `injection_ok=false`로 exit 0.
  - (f) 프로브 compose 프로젝트·컨테이너·`<base>_probe` 스키마는 종료 후 0건.
  - (h) ①②③⑤ 중 하나라도 실패하면(Boot 레이아웃 기준) 해당 필드를 `false`(①은 `startup_seconds: null`)와 `error`로 기록하고 exit 3이다(경로별 selftest 4건).
  - (i) (d)(h)의 실패 뒤에도 프로브 compose 프로젝트·컨테이너·`<base>_probe` 스키마는 0건이다.
  - (j) 프로브 중 SIGINT·SIGTERM이면 같은 정리 후 exit 130이다.
  - (g) 런타임: fixture에서 `libs.jobrunr.version == "9.0.1"`, `libs.dbscheduler.version == "16.12.0"`, 두 `nudge_ok == true`, `injection_ok == true`, `injection_json_ok == true`(E2E-D2).
- 검증 레벨: selftest + E2E-D2·D10

### REQ-349 — `--build-override`
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `jar tf override.jar`의 클래스 목록에 `io/bbtg/override/BbtgOverrideConfig.class`, `NoopTaskScheduler.class`, `InvokeRunner.class`, `DbJobInvokeRunner.class`가 있고, Quartz가 classpath에 있으면 `QuartzTriggerRunner.class`가 있다(빈 수 4개는 REQ-341h로 따로 단언).
  - (b) 3a `ListenerIsolationConfig` 소스가 있으면 함께 들어간다.
  - (c) db-scheduler jar가 SUT classpath에 없어도 컴파일된다.
  - (d) `javac`가 실패하면 컴파일 로그 마지막 40줄을 출력하고 exit 3이다.
- 검증 레벨: selftest(JDK 17·fixture jar 없으면 SKIP — SKIP은 green 아님, REQ-395) + E2E-D7

### REQ-350 — 누수 검사 (exit 4)
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) 정상 종료 후 라벨 `bbtg.run=<RUN>` 컨테이너, 레지스트리 잔존 스키마, tid 형식 스키마, 정확히 `<base>_T<runId>dbj`인 스키마를 누수로 보고 exit 4.
  - (b) 누수는 삭제하지 않는다(컨테이너는 정리).
  - (c) 런타임: `TestSchema.close()`를 우회한 diagnostic 테스트에서 exit 4 + 스키마 이름 출력 + 미삭제(E2E-D13). 하네스의 사후 직접 삭제는 try/finally 안에 있다.
- 검증 레벨: selftest + E2E-D13

### REQ-351 — 중단 시 정리
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) SIGINT/SIGTERM/테스트 타임아웃/예기치 않은 예외 시 순서: 프로세스 그룹 kill → 컨테이너 정리 → 레지스트리 스키마 DROP.
  - (b) SIGINT·SIGTERM 모두 exit 130, 예기치 않은 예외면 exit 3.
  - (c) 런타임: diagnostic 테스트가 컨테이너 running·스키마 생성 뒤 `BBTG_E2E_MARK ready`를 찍고, 하네스가 그 줄을 본 뒤 SIGINT를 보낸다. 이후 공유 SUT·인스턴스 컨테이너·스키마(`dbj` 포함) 잔존 0, exit 130(E2E-D12).
- 검증 레벨: selftest + E2E-D12

### REQ-352 — `shared_sut.py` 추출과 3a 불변
- 유형: Non-functional / 우선순위: Must
- 수용기준:
  - (a) spec §6.10 표의 함수·클래스가 `skills/common_lib/shared_sut.py`에 있고, `run-listener-tests/cli.py`는 같은 이름(밑줄 별칭 포함)으로 다시 import한다. `run-listener-tests` selftest가 옮긴 이름마다 `rlt.<이름> is shared_sut.<이름>` 동일성을 검사한다.
  - (b) 추출 커밋 전후 `run-listener-tests` selftest 케이스 수와 통과 수가 같다.
  - (c) 하네스 리스너 10케이스가 green이다.
  - (d) 3a E2E 부분집합(`--case E2E-L1 --case E2E-L3 --case E2E-L12 --case E2E-L13 --case E2E-L19`)이 green이다.
  - (e) 스크립트 검사: `skills/common_lib/shared_sut.py`를 처음 추가한 커밋이 `skills/run-dbjob-tests/cli.py`를 처음 추가한 커밋(`git log --diff-filter=A`)보다 먼저다.
- 검증 레벨: selftest + 하네스 + E2E-D17

### REQ-353 — 공유 스키마 누수 접미사 매개변수화
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `leak_scan_base(st, ("dbj",))`는 `SHOW DATABASES` 결과의 `<base>_T<runId>dbj`를 보고한다.
  - (b) `("shr",)`이면 `<base>_T<runId>shr`을 보고한다(3a 동작 불변).
  - (c) 다른 run-id의 `…shr`/`…dbj`, 접두가 겹치는 `<base>_T<runId>dbjx`는 보고하지 않는다.
  - (d) 레지스트리에 `+<base>_T<runId>dbj`만 남은 상태(크래시)에서 중단 경로가 그 스키마를 DROP한다.
- 검증 레벨: selftest(`common_lib` `shared_sut`)

### REQ-354 — DB 방언 분기 (PostgreSQL)
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `--db-url jdbc:postgresql:…`이면 run 스키마를 만들지 않고 공유 SUT에 `--spring.datasource.url`을 붙이지 않는다(compose 기본 URL 사용).
  - (b) 호스트 URL에 `options=-c TimeZone=UTC`가 없으면 경고 후 부착한다.
  - (c) 런타임 precheck가 정확히 `docker compose -f <compose> -p <project> exec -T db psql -U <admin> -d <db> -tA -c "SELECT 1 FROM information_schema.tables WHERE table_name = '<meta.tables.tasks>'"`(`-tA`·`-c` 별도 인자, SQL은 마지막 인자 하나)를 실행하고(가짜 docker가 argv를 기록해 대조), 결과가 비면 exit 3 + "볼륨 재생성(`down -v`) 또는 DDL 수동 적용".
  - (d) 게이트·주차 SQL은 `db_exec_command("postgresql")`가 만든 `docker compose -f <compose> -p <project> exec -T db psql -U <admin> -d <db> -tA -c <sql>` 명령으로 실행된다(argv 대조).
  - (e) 스키마 권한 precheck를 생략하고, `isolated_instance` 테스트가 있으면 exit 3.
  - (f) 누수 검사는 컨테이너만 본다.
- 검증 레벨: selftest(가짜 docker). **런타임 미검증** — 실제 PostgreSQL E2E는 REQ-394(🔵)다.

### REQ-355 — 스키마 권한 precheck
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) MySQL에서 공유 run 스키마 또는 `isolated_instance` 테스트가 있고 `CREATE DATABASE bbtg_precheck_<run>`이 실패하면 exit 3.
  - (b) 메시지에 `inspect-batch --dbjob-isolation serialized` 안내와 "JobRunr recurring 은 대안 없음"이 있다.
- 검증 레벨: selftest

### REQ-356 — 공유 SUT 테스트 중 사망
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) 테스트가 모두 통과해도 공유 SUT 컨테이너가 `running`이 아니면 exit 1이고, exit code·OOMKilled·로그 tail을 출력한다(가짜 docker selftest).
- 검증 레벨: selftest

### F. 정적 검사 (`check-test-code --profile dbjob`)

### REQ-357 — DB1 인프로세스·SUT 결합 금지
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `@SpringBootTest`, `SpringApplication.run`, `@EnableScheduling`, `--base-package` 클래스 import(지원 클래스 패키지 제외), `org.jobrunr.`/`com.github.kagkarlsson.` import가 각각 `[DB1]` 위반.
  - (b) `JavaSerial.of(new X(…))`에서 `X`가 `java.`로 시작하지 않으면 `[DB1]` 위반(`java.*` import 또는 `java.lang` 단순 이름은 JDK 타입으로 본다).
  - (c) 음성: 지원 클래스 패키지 import와 `JavaSerial.of("x")`만 쓰는 테스트는 DB1 위반 0건.
- 검증 레벨: selftest + 하네스(#10)

### REQ-358 — DB2 관측 단언
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) 업무 DB 단언이 없는 테스트는 `[DB2]` 위반.
  - (b) 완료 결과(`succeeded()`/`failed()` 또는 `invoke().ok()`/`error()`) 단언이 없는 테스트는 `[DB2]` 위반.
  - (c) `stdout()`·`docker logs`를 assert 인자로 쓰면 `[DB2]` 위반.
  - (d) 판정 알고리즘: 메서드별 assert 인자 집합에 업무 DB 조회 수신자 ∃ ∧ 완료 결과 메서드 ∃ ∧ 로그 인자 ∄이면 통과(spec §6.6).
  - (e) 음성: spec §8 발췌 3종은 DB2 위반 0건.
- 검증 레벨: selftest + 하네스(#10)

### REQ-359 — DB3 완료 장벽 선행
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) 부정 단언(3a LB5 판별 목록) 앞에 같은 메서드에서 `awaitCompletion(`, `invoke(`, `awaitJobsDone(` 중 어느 것도 없으면 `[DB3]` 위반(`awaitJobsDone`은 일치 잡 ≥1건이어야 반환하므로 장벽으로 인정).
  - (b) 음성: 장벽 뒤 부정 단언은 위반이 아니다.
- 검증 레벨: selftest + 하네스(#10)

### REQ-360 — DB4 setup 선행·수명
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) setup 호출이 트리거 호출(`startInstance(`·`insertOneTime(`·`nudge(`·`invoke(`) 뒤에 오면 `[DB4]` 위반. `finally` 블록 안 호출은 제외한다.
  - (b) `TestSchema`·`Instance`를 try-with-resources·`finally close()` 밖에서 쓰면 `[DB4]` 위반.
  - (c) `insertOneTime` 핸들을 `finally`에서 `cleanup(`하지 않으면 `[DB4]` 위반.
  - (d) 음성: setup → 트리거 → 단언 → `finally` teardown 순서는 위반 0건.
- 검증 레벨: selftest + 하네스(#10)

### REQ-361 — DB5 모드별 락·스코프
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `batch:global` READ가 없으면 위반.
  - (b) `shared_correlated`: `dbjob:<lib>:<name>` READ와 `parallel_safety.tables`마다 `table:<T>` READ가 없으면 위반. `insertOneTime` 인스턴스 인자 또는 DB 단언 SQL·바인딩에 `tid`가 없으면 위반.
  - (c) `serialized`: `dbjob:<lib>:<name>` READ_WRITE와 `table:<T>` READ_WRITE가 없으면 위반. 기준선 변수가 없으면 위반.
  - (d) 공유 모드에서 1차 정적 `Db.` 호출은 위반.
  - (e) `isolated_instance`에서 `TestSchema.create(`가 없으면 위반.
  - (f) 판정 알고리즘: 필요 (키, 모드) 집합 ⊆ 선언 집합이면 통과(spec §6.6). 음성: 모드별 올바른 선언 3종은 위반 0건.
- 검증 레벨: selftest + 하네스(#10)

### REQ-362 — DB6 메타 SQL 직접 기재 금지
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) 테스트 소스 문자열 리터럴(텍스트 블록 포함)에 batch-map `meta.tables` 값이 단어 경계·대소문자 무시로 나오면 `[DB6]` 위반.
  - (b) 같은 진입점의 `sql/{file_stem}-*.sql`에 나와도 위반.
  - (c) 금지 목록은 batch-map에서 읽는다: `meta.tables.tasks == "my_tasks"`인 batch-map이면 `my_tasks`는 위반이고 `scheduled_tasks`는 위반이 아니다(음성).
  - (d) `--profile dbjob`인데 `--batch-map`이 없거나 읽을 수 없으면 exit 2와 "dbjob 프로필은 --batch-map 필요".
  - (e) `--sql-dir`을 줄 때 `isolation.mode == isolated_instance`면 teardown SQL 부재는 위반이 아니다(테스트별 스키마째 폐기, 스케줄 `db_per_test`와 같은 취급). 공유 모드는 teardown을 요구한다.
- 검증 레벨: selftest + 하네스(#10)

### REQ-363 — DB7 대기 시한 리터럴
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) 대상 호출의 `Duration.ofX(N)`이 상수·계산식이면 `[DB7]` 위반.
  - (b) 10분 초과 리터럴은 위반.
  - (c) 대상 메서드는 `startInstance`, `trigger`, `awaitCompletion`, `insertOneTime`, `nudge`, `invoke`, `awaitJobsDone`이다(각각 위반 1건 selftest).
  - (d) 음성: `Duration.ofSeconds(60)`은 위반 0건.
- 검증 레벨: selftest + 하네스(#10)

### G. 계획·분석 스킬 확장

### REQ-364 — `plan-tests --entry-kind dbjob` 케이스
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) 모든 진입점에 `success_<x>`.
  - (b) throw·검증 실패 경로가 있으면 `failure_<x>`.
  - (c) `parallel_safety.tables`에 read/read_write가 있으면 `noTarget_<x>`. insert 전용이면 만들지 않는다.
  - (d) 외부 호출이 있으면 `externalDependencyError_<x>_<ext>`.
  - (e) one-time + 데이터 필드(`json`/`java_builtin`)면 `dataVariant_<x>_<variant>` 최대 2개.
  - (f) `path == "inject"`면 `injectSuccess_<x>`·`injectFailure_<x>`.
  - (g) `serialized`면 `serializedDelta_<x>`.
  - (h) `generation == "unsupported"`면 케이스 0개 + 사유 note.
- 검증 레벨: 하네스(#8) + selftest

### REQ-365 — `dependency-map --entry-kind dbjob`
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given `notify-user` batch-map, Then 호출 트리가 `NotifyService#notify`에서 시작해 `NotificationMapper` 호출에 도달한다.
- 검증 레벨: 하네스(#6)

### REQ-366 — `derive-test-data`·`scan-test-assets` 진입점 매칭
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `--entry dbscheduler:notify-user`가 batch-map `file_stem`과 매칭된다.
  - (b) `derive-test-data`가 상관 필드 값을 `${TID}` 기반으로 만든다. `instance_id` 상관이면 `<tid>-<n>`.
- 검증 레벨: selftest

### H. 생성·라우팅·문서

### REQ-367 — `generate-dbjob-tests` 지시서
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) SKILL.md에 Pre-Step 순서(`prepare-test-env` → `--list` + 잠정 `--dbjob` → 패키징 → `--build-override` → `--probe-startup` → `--dbjob` 재판정)와 D0~D6 단계가 있다.
  - (b) 템플릿 복사 지시는 진입점들의 `adapter_java_class`에 해당하는 어댑터만 복사하라고 쓴다.
  - (c) `pending_choice` 확인 질문과 무응답 시 `serialized` 규칙이 있다.
  - (d) `generation: unsupported` 진입점은 사유만 보고한다는 문장이 있다.
- 검증 레벨: E2E-D16(문자열 grep)

### REQ-368 — 라우팅
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `commands/create.md`에 `db_job` → `generate-dbjob-tests` 행과 "배치 → 스케줄 → 리스너 → db_job" 순서 문구가 있다.
  - (b) `commands/run.md`에 `*DbJobBlackBoxTest` → `run-dbjob-tests`와 4개 실행기 순서, "dbjob `--build-override`를 마지막에" 문구가 있다.
- 검증 레벨: E2E-D16

### REQ-369 — 고정 산출물과 발췌 컴파일
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `examples/dbjob/`에 batch-map `generation == "supported"`인 fixture 진입점(8개 — `jobrunr:heartbeat`는 `target_reexec`로 제외) 각각의 테스트 클래스·SQL·WireMock 스텁이 커밋돼 있고(절대경로 없음), heartbeat batch-map은 `generation_reasons[0]`이 `target_reexec:`로 시작한다.
  - (b) 모든 고정 테스트 클래스가 `check-test-code --profile dbjob`에서 exit 0.
  - (c) 지원 클래스(어댑터 2종 포함)가 fixture classpath에서 컴파일된다.
  - (d) spec §8 발췌 3종이 `tests/validate-fixtures/dbjob-valid/`에 있고 컴파일·`check-test-code` exit 0이다.
- 검증 레벨: E2E-D1 + 하네스(#9)

### REQ-370 — 문서·버전
- 유형: Non-functional / 우선순위: Must
- 수용기준:
  - (a) README KO/EN에 지원 라이브러리·버전 표(어댑터 id), 격리 모드 3종 표, 그레이박스 한계 문단("bbtg 빈 4개")이 있다.
  - (b) `.claude-plugin/plugin.json` `version == "1.5.0"`, keywords에 `jobrunr`, `db-scheduler`.
  - (c) `ci.yml` 주석이 70케이스/21스위트다.
  - (d) `tests/e2e/dbjob/README.md`가 있다.
  - (e) 1·2·3a E2E의 docs_check 기대값이 1.5.0·70·21로 갱신돼 통과한다.
  - (f) README KO/EN의 스킬 수 문장이 "29개(오케스트레이션 6, 분석·실행·운영 20, 부하 테스트 3)"(EN: "29 skills (6 orchestration, 20 analysis/execution/operations, 3 load testing)")이고, 설치 절 목록에 `generate-dbjob-tests`·`run-dbjob-tests`가 있으며, 라우팅·사전 준비 문구에 dbjob 파이프라인이 있다.
- 검증 레벨: E2E-D16·D17

### I. 런타임 행위 (Docker E2E)

### REQ-371 — JobRunr 테스트별 인스턴스 경로
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `settle-daily` success·noTarget green.
  - (b) `weekly-report` 첫 실패 관측(`@Job(retries=2)`) green.
  - (c) `weekly-report` externalDependencyError green.
- 검증 레벨: E2E-D3

### REQ-372 — 주차 실효
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) E2E-D3 각 테스트 종료 시 비대상 테이블 `HEARTBEAT`, `CHAIN_LOG` 0행.
  - (b) 결정적 실측: 주차 전에 읽은 heartbeat SCHEDULED 행의 원래 `scheduledAt` ≥ 컨테이너 기동 시각 + 20초이고, 이 결과가 어댑터 `parse_schedule("PT30S").immediate_initial == False`와 일치한다. 불일치면 실패로 보고, 어댑터를 고친 뒤 다시 검증한다(변경 이력 기록).
  - (c) 각 테스트 종료 전 `nonTargetActivity`(REQ-404) 0건.
- 검증 레벨: E2E-D3

### REQ-373 — db-scheduler recurring 경로
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `purge-expired`(`nudge`) success·noTarget green.
  - (b) `partner-sync`(`startup`) success·failure green.
  - (c) 완료 뒤 대상 행을 양성 단언한다: `nudge` 모드는 `execution_time == far_future`, `startup` 모드는 `execution_time ≥ 완료 시각 + 86400초`. 이어서 3 × poll(3초) 동안 `last_success` 재변화 0건.
  - (d) `purge-expired` 완료 뒤 대상 행 `execution_time == far_future`(재주차).
- 검증 레벨: E2E-D4

### REQ-374 — one-time 공유 상관 경로와 병렬
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `notify-user` success·failure·dataVariant green(기본 프로필, `java_builtin`).
  - (b) 병렬도 4로 3회 반복 green, run record의 시작·종료 구간이 겹치는 테스트 쌍이 1개 이상(`max_concurrency ≥ 2`, 결정적 중첩 판정).
  - (c) 다른 tid 행 변경 0건(교차 오염 0).
- 검증 레벨: E2E-D5

### REQ-375 — json 인코딩 경로
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `--spring-profile json` 재판정에서 `send-mail`·`notify-user`가 `encoding == "json"`, `send-mail`이 `shared_correlated`.
  - (b) `--prop spring.profiles.active=json` 실행에서 두 진입점 테스트 green.
- 검증 레벨: E2E-D6

### REQ-376 — 주입 폴백 경로
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `injectSuccess_sendMail` green(`invoke().ok()`, `MAIL_LOG` SENT).
  - (b) `injectFailure_sendMail` green(WireMock 5xx → `exception=TaskFailed`, 프로세스 exit 1).
  - (c) 두 테스트의 stdout에 `BBTG_INVOKE target=none` 줄이 없다(`block-only` 실효).
- 검증 레벨: E2E-D7

### REQ-377 — serialized 경로
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `rebuild-cache` serialized 강제 4개 테스트의 run record 구간이 서로 겹치지 않는다.
  - (b) 차분 단언 green.
  - (c) 같은 run의 isolated `rebuild-cache` 테스트는 집계값 정확 일치 green.
- 검증 레벨: E2E-D8

### REQ-378 — 프로브 발화 실패 경로
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `--prop jobrunr.background-job-server.enabled=false` 강제 프로브 → exit 3, `libs.jobrunr.nudge_ok == false`.
  - (b) 이어서 `inspect-batch --dbjob jobrunr:settle-daily` → `generation_reasons`에 `nudge_failed:`.
- 검증 레벨: E2E-D10

### J. 품질 게이트·회귀·비기능

### REQ-380 — 커버리지·뮤테이션 게이트
- 유형: Non-functional / 우선순위: Must
- 수용기준:
  - (a) `run-dbjob-tests` 전체 green(비-diagnostic 테스트 ≥ 20).
  - (b) 커버리지 ≥ 70% PASS.
  - (c) `assess-mutation`(notify-user 핸들러) 판정이 `mutation/`에 기록된다. 판정은 정보용이며 green 조건이 아니다(1·2·3a와 같음). 기록 존재만 단언한다.
  - (d) (a)(b)는 D3~D8이 `--server-dir`로 공유 머지한 exec로 판정하고(E2E-D2b), 테스트를 다시 실행하지 않는다.
- 검증 레벨: E2E-D2b

### REQ-381 — 하네스·selftest·컴파일 회귀
- 유형: Non-functional / 우선순위: Must
- 설명: `run_e2e.py --regression`(E2E-D17)이 수행하는 빠른 회귀다. 기준값은 부록 C(3a HEAD `9401c69` 실측)다.
- 수용기준:
  - (a) `tests/run_tests.py` 70/70.
  - (b) `tests/run_selftests.py` 21/21(JDK 17).
  - (c) tree-sitter 없는 venv에서도 21/21.
  - (d) Python 3.9 `compileall -q skills tests` exit 0.
  - (e) 1·2·3a selftest 기대값 불변: 부록 C의 스위트별 check 수 이상이고 기존 check는 모두 통과한다(증가분은 REQ-338·339·352·353처럼 이 명세가 정한 추가 케이스뿐).
- 검증 레벨: E2E-D17

### REQ-382 — 3a E2E 전체 회귀
- 유형: Non-functional / 우선순위: Must
- 수용기준:
  - (a) PR 전 정본 회귀 게이트에서 `tests/e2e/listener/run_e2e.py --all` 실패 0(공유 SUT 추출 후, docs_check 기대값 1.5.0 갱신).
  - (b) 소요 시간을 측정해 매트릭스 Coverage 근거에 기록한다(측정·기록만, 상한 없음).
- 검증 레벨: E2E(3a 스크립트)

### REQ-383 — 2차 E2E 전체 회귀
- 유형: Non-functional / 우선순위: Must
- 수용기준:
  - (a) PR 전 정본 회귀 게이트에서 `tests/e2e/scheduled/run_e2e.py --all` PASS(`InvokeLauncher`·`BbtgOverrideConfig` 변경 후).
  - (b) 소요 시간을 측정해 기록한다(측정·기록만).
- 검증 레벨: E2E(2차 스크립트)

### REQ-384 — 1차 E2E 전체 회귀
- 유형: Non-functional / 우선순위: Must
- 수용기준:
  - (a) PR 전 정본 회귀 게이트에서 `tests/e2e/batch/run_e2e.py --all` PASS.
  - (b) 소요 시간을 측정해 기록한다(측정·기록만).
- 검증 레벨: E2E(1차 스크립트)

### REQ-385 — 누수 0
- 유형: Non-functional / 우선순위: Must
- 수용기준:
  - 범위: 이 E2E 세션이 쓴 RUN_ID 집합(하네스가 실행마다 기록)과 세션이 만든 compose 프로젝트 이름 목록만 본다. 세션 전부터 있던 자원은 누수로 세지 않고 지우지도 않는다.
  - (a) 3b `--all`·`--regression`과 REQ-382~384 실행이 끝난 뒤 각 기록 RUN_ID에 대해 `docker ps -a --filter label=bbtg.run=<RUN>`이 0건이다.
  - (b) 기록한 compose 프로젝트 이름이 `docker compose ls -a`에 0건이다.
  - (c) 각 RUN_ID에 대해 `<base>_T<RUN_ID>`로 시작하는 스키마가 0건이다(`SHOW DATABASES LIKE '<base>\_T<RUN_ID>%'`).
- 검증 레벨: E2E(실행 후 점검, D17 기록)

### REQ-386 — 3b E2E 소요 시간
- 유형: Non-functional / 우선순위: Should
- 수용기준:
  - (a) `tests/e2e/dbjob/run_e2e.py --all`(D1~D16, `--regression` 제외) 소요 ≤ 1500초.
  - (b) 첫 측정 후 1회만, 상한 2400초까지 개정할 수 있고 개정 근거를 변경 이력에 남긴다. 개정해도 이 REQ는 분모에 남는다.
  - (c) 케이스별 실측을 spec §10.3 예산표(D1 40, D2a 90, D2b 200, D3+D15 220, D4 160, D5 140, D6 120, D7 110, D8 110, D9 50, D10 80, D11 10, D12 50, D13 50, D14 30, D16 10)와 나란히 기록한다(측정·기록).
- 검증 레벨: E2E(전체 실행 시간)

### REQ-395 — 완료 판정 실행의 JDK 17 전제
- 유형: Non-functional / 우선순위: Must
- 수용기준:
  - (a) PR 전 게이트 실행 로그에 `java -version`이 17.x로 기록된다.
  - (b) 그 실행에서 `common_lib`·`generate-dbjob-tests`·`run-dbjob-tests` 스위트 출력의 SKIP이 0건이다(REQ-302·349 포함, SKIP은 green이 아니다).
- 검증 레벨: E2E-D17 로그

### REQ-396 — E2E 시각 회피
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) 하네스는 시작 시 fixture 하드코딩 발화 시각(`purge-expired` 매일 04:00 UTC, `weekly-report` 월 03:00 UTC)과 [지금, 지금 + 2400초]의 겹침을 계산해 로그에 남긴다.
  - (b) 겹치는 시각까지 W(640초) 이하면 그 시각 + 60초까지 기다린 뒤 시작한다(`BBTG_NOW` 주입 단위 테스트로 대기 시간 계산 확인).
  - (c) 겹치는 시각이 W보다 멀고 지평(2400초) 안이면(예: 일요일 03:30 UTC → 04:00까지 1800초) exit 3과 "fixture 하드코딩 발화 시각 HH:MM 과 겹침 — 이후 재실행"을 출력한다.
- 검증 레벨: E2E 하네스 자체 점검(`run_e2e.py --self-check`)

### REQ-397 — 완료 시한 초과 메시지
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `awaitCompletion` 시한 초과 시 `AssertionError` 메시지에 `<lib>:<id>`, 시한, 마지막 조회 행의 컬럼=값, 컨테이너 `State.Status`/`ExitCode`가 모두 있다(순수 함수 selftest).
- 검증 레벨: selftest(`generate-dbjob-tests`)

### REQ-398 — 주입 데이터 바인딩 오류 보고
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) 데이터 JSON이 데이터 클래스에 맞지 않으면 `BBTG_INVOKE … result=ERROR exception=<Jackson 예외 FQN> message=<1줄>`과 exit 1(가짜 스텁 selftest).
  - (b) ObjectMapper 빈·클래스가 모두 없으면 `exception=JacksonMissing`(방어 경로 selftest).
- 검증 레벨: selftest(`generate-dbjob-tests`)

### REQ-399 — `dbjob-startup.json` 손상·구버전
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) JSON 파싱 실패 또는 필수 필드 누락 파일이면 `inspect-batch`는 경고하고 프로브 없음과 같이 판정한다(`version.confirmed == false`).
  - (b) 같은 파일로 실행기를 부르면 exit 3과 "--probe-startup 재실행".
- 검증 레벨: selftest

### REQ-400 — 알 수 없는 id의 종료 코드
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) 존재하지 않는 `--dbjob jobrunr:nope`은 exit 1과 `ERROR:` 메시지.
  - (b) 등록되지 않은 `--adapter jobrunr=nope_v1`은 exit 2.
- 검증 레벨: selftest(`inspect-batch`)

### REQ-401 — one-time 인스턴스 중복
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `insertOneTime`이 기본키 중복(SQL 상태 23000)을 만나면 `AssertionError("one-time 인스턴스 중복: <task>/<instance> …")`로 감싸 던진다(가짜 JDBC 예외 selftest).
- 검증 레벨: selftest(`generate-dbjob-tests`)

### REQ-402 — one-time `picked=1` 고착 메시지
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) 시한까지 행이 `picked=1`이면 `AssertionError("picked=1 고착: <task>/<instance> — 실행 중 또는 dead execution, 컨테이너=<State>")`(순수 함수 selftest).
- 검증 레벨: selftest(`generate-dbjob-tests`)

### REQ-403 — 영역별 기존 동작 불변
- 유형: Non-functional / 우선순위: Must
- 수용기준:
  - (a) `entry_point.load_batch_map`이 기존 kind(`batch_job`, `runner`, `scheduled_method`, `quartz_job`, `message_listener`)의 1·2·3a fixture batch-map에서 변경 전과 같은 `StartMethod` 목록을 만든다(골든 비교).
  - (b) `INFRA_DDL_MARKERS`의 기존 항목(`shedlock`, `quartz`, `spring-batch`)이 그대로이고 `dbscheduler`만 추가된다(Python·Java).
  - (c) `check-test-code`의 기존 프로필(`http`, `batch`, `scheduled`, `listener`)이 기존 validate-fixtures에서 변경 전과 같은 위반 목록·exit 코드를 낸다(골든 비교).
  - (d) `prepare-test-env`가 1·2·3a fixture에서 내는 compose 블록(`batch`, `scheduled`, `scheduled-inject`, `kafka`, `rabbitmq`, `listener`, `listener-isolated`)이 변경 전과 같다(골든 비교). dbjob 섹션은 dbjob 신호가 없으면 산출되지 않는다.
- 검증 레벨: selftest(골든은 3a HEAD `9401c69`에서 채취)

### REQ-404 — 주차 경쟁 사후 검사
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `unparkedCount`는 picked·진행 중 행도 센다(SQL에 `picked` 조건 없음).
  - (b) 주차 완료 시각 `park_epoch`와 비대상 스냅샷(`nonTargetActivity` 행 목록)을 기록하고, 테스트 종료 전 `nonTargetActivity(keep)`를 다시 실행해 스냅샷과 비교한다(`DbJobEnv --dry-run` 순서 검사). 두 어댑터 모두 행 목록을 돌려준다 — `jobrunr_v9` `(id, recurringJobId, state)`, `dbscheduler_v16` `(task_name, last_success, last_failure)`.
  - (c) 스냅샷에 없던 행(주차 뒤 생성)이나 값이 달라진 행(예: 주차 전 `ENQUEUED` → `SUCCEEDED`)이 있으면 `AssertionError("비대상 recurring <id> 이 테스트 중 실행됨 — 주차 경쟁 …")`. 주차 전에 이미 끝나 변화가 없는 행은 위반이 아니다(순수 함수·simulate selftest: 주차 전 SUCCEEDED 유지 → 통과, ENQUEUED → SUCCEEDED → 위반, 새 행 → 위반).
  - (d) 어댑터 `capabilities.non_target_probe == false`면 대상 테이블과 겹치는 하드코딩 동거 잡은 `coexisting_conflict`로 `unsupported`다(`fake` 어댑터 변형 selftest).
  - (e) 런타임: E2E-D3·D4 각 테스트에서 0건.
- 검증 레벨: selftest + E2E-D3·D4

### REQ-405 — `--dbjob`의 외부 연동·병렬 판정 재지정
- 유형: Functional / 우선순위: Must
- 설명: spec §7 D1~D3의 `find-external-calls` → `inspect-batch --external-calls`와 `--parallel-override`를 `--dbjob`에도 1·2·3a와 같은 규칙으로 적용한다(Task 7 리뷰 판정 — 소유 `inspect-batch`).
- 수용기준:
  - (a) Given `--external-calls` 없음, Then batch-map `external_isolation == {"mode": "pending", …}`.
  - (b) Given fixture `partner-sync` + find-external-calls JSON(`RestClient` `stub_via_wiremock`, `url_properties: ["app.partner.base-url"]`), Then `external_isolation.mode == "url_prefix"`, `url_properties == ["app.partner.base-url"]`, "아직 적용되지 않음" 경고 0건.
  - (c) Given `--parallel-override shared_scan`, Then `parallel_safety.verdict == "shared_scan"`, `override.by == "user"`.
  - (d) Given (b)·(c)를 저장한 뒤 인자 없이 재실행, Then 이전 override와 `external_isolation`이 보존된다.
- 검증 레벨: selftest(`inspect-batch`)

### K. 연기·범위 제외 (🔵)

### REQ-387 — PostgreSQL run 스키마·테스트별 스키마
- 유형: Functional / 우선순위: Won't — 🔵 out-of-scope(2차·3a와 같은 한계. 현재 동작은 REQ-354)

### REQ-388 — JobRunr `enqueue`/`schedule` 잡을 진입점으로 지원
- 유형: Functional / 우선순위: Won't — 🔵 out-of-scope(사용자 결정 1. 대기 헬퍼만 REQ-343)

### REQ-389 — `recurringWithPersistentSchedule` 진입점 지원
- 유형: Functional / 우선순위: Could — 🔵 deferred(인스턴스별 영속 스케줄의 트리거·주차 모델 필요. 현재 동작은 REQ-313a)

### REQ-390 — 멀티 노드 경쟁·heartbeat 회수·priority 순서 검증
- 유형: Functional / 우선순위: Won't — 🔵 out-of-scope(spec §1.4)

### REQ-391 — JobRunr 비-SQL 스토리지
- 유형: Functional / 우선순위: Won't — 🔵 out-of-scope(현재 동작은 REQ-313b)

### REQ-392 — JobRunr Pro 기능·대시보드 트리거
- 유형: Functional / 우선순위: Won't — 🔵 out-of-scope(spec §1.4)

### REQ-393 — JSON 직렬화기 `ObjectMapper` 사용자 설정 해석
- 유형: Functional / 우선순위: Could — 🔵 deferred(명명 전략·타입 정보 해석. spec §12)

### REQ-394 — PostgreSQL·MariaDB 런타임 E2E
- 유형: Non-functional / 우선순위: Could — 🔵 deferred(분기 로직은 REQ-354·327b selftest로 검증)

> REQ-379는 초안에서 정적 버전 E2E로 잡았다가 REQ-306·307의 E2E-D11 검증으로 흡수해 폐기했다. 번호는 재사용하지 않는다.

## 추적 매트릭스

| REQ-ID | 요구사항 | 수용 테스트 | Level | Status |
|--------|----------|-------------|-------|--------|
| REQ-301 | Python 어댑터 계약 | common_lib selftest `REQ-301[a-e]` | selftest | 🟢 green |
| REQ-302 | Java 계약·SQL parity | common_lib selftest `REQ-302[a,a2,b-f]` | selftest | 🟢 green |
| REQ-303 | 버전 값 격리 lint | common_lib selftest `REQ-303[a-c]` | selftest | 🟢 green |
| REQ-304 | 능력값 기반 판정 | inspect-batch selftest `REQ-304[a-c]` | selftest | 🟢 green |
| REQ-305 | 가짜 어댑터 수용 | common_lib·inspect-batch·run-dbjob-tests·generate-dbjob-tests selftest `REQ-305[a0,a-d]` | selftest | 🟢 green |
| REQ-306 | 버전 결정 | inspect-batch selftest `REQ-306[a-d]`, E2E-D11(d) | selftest/E2E | 🟢 green |
| REQ-307 | registry.select | inspect-batch selftest `REQ-307[a-g]`, E2E-D11 | selftest/E2E | 🟢 green |
| REQ-308 | 어댑터 추가 가이드 | E2E-D16 | E2E | 🟢 green |
| REQ-309 | DDL 렌더 | common_lib selftest `REQ-309[a-d]` | selftest | 🟢 green |
| REQ-310 | 템플릿 리터럴 출처 | common_lib selftest `REQ-310[a-b]` | selftest | 🟢 green |
| REQ-311 | JobRunr 탐지 | 하네스 #1·#2, selftest `REQ-311[a-d]` | 하네스/selftest | 🟢 green |
| REQ-312 | db-scheduler 탐지 | 하네스 #1·#3·#4·#5, selftest `REQ-312[a-d]` | 하네스/selftest | 🟢 green |
| REQ-313 | 미지원 등재 | selftest `REQ-313[a-c]`, E2E-D9① | selftest/E2E | 🟢 green |
| REQ-314 | --list·EntryPoint | 하네스 #1, entry_point·inspect-batch selftest `REQ-314[a-d]` | 하네스/selftest | 🟢 green |
| REQ-315 | fail-closed 해석 | selftest `REQ-315[a-c]` | selftest | 🟢 green |
| REQ-316 | 인코딩 판정 | 하네스 #4·#5, selftest `REQ-316[a-e]`, E2E-D6 | 하네스/selftest/E2E | 🟢 green |
| REQ-317 | 상관 판정 | selftest `REQ-317[a-e]`, 하네스 #4 | selftest/하네스 | 🟢 green |
| REQ-318 | 격리 판정표 | selftest `REQ-318[a-l]`, 하네스 #2~#5 | selftest/하네스 | 🟢 green |
| REQ-319 | 강제 플래그 | selftest `REQ-319[a-f]`, E2E-D8(e) | selftest/E2E | 🟢 green |
| REQ-320 | trigger.mode | selftest `REQ-320[a-e]`, 하네스 #2·#3 | selftest/하네스 | 🟢 green |
| REQ-321 | 동거 잡·충돌 | selftest `REQ-321[a-e]`, E2E-D9① | selftest/E2E | 🟢 green |
| REQ-322 | target_reexec | selftest `REQ-322[a-e]`, E2E-D9① | selftest/E2E | 🟢 green |
| REQ-323 | SUT 오버라이드 | selftest `REQ-323[a-f]`, 하네스 #2 | selftest/하네스 | 🟢 green |
| REQ-324 | 판정 결과 필드 | selftest `REQ-324[a-c]` | selftest | 🟢 green |
| REQ-325 | injection.supported | selftest `REQ-325[a-d]` | selftest | 🟢 green |
| REQ-326 | 프로브 반영 재판정 | selftest `REQ-326[a-d]`, E2E-D10 | selftest/E2E | 🟢 green |
| REQ-327 | compose 서비스 | 하네스 #7, prepare-test-env selftest `REQ-327[a-c]` | 하네스/selftest | 🟢 green |
| REQ-328 | DDL 산출 | prepare-test-env·common_lib·generate-scheduled-tests selftest `REQ-328[a-e]`, 하네스 #7 | selftest/하네스 | 🟢 green |
| REQ-329 | DbJobEnv 디스패치 | generate-dbjob-tests selftest `REQ-329[a-c]` | selftest | 🟢 green |
| REQ-330 | JobRunr 트리거 | generate-dbjob-tests selftest `REQ-330[a-c]`, E2E-D3(d) | selftest/E2E | 🟢 green |
| REQ-331 | JobRunr 완료 해석 | generate-dbjob-tests selftest `REQ-331[a-e]`, E2E-D3(f) | selftest/E2E | 🟢 green |
| REQ-332 | dbs recurring 트리거·완료 | generate-dbjob-tests selftest `REQ-332[a-d]`, E2E-D4 | selftest/E2E | 🟢 green |
| REQ-333 | one-time INSERT·완료·정리 | generate-dbjob-tests selftest `REQ-333[a-d]`, E2E-D5(e) | selftest/E2E | 🟢 green |
| REQ-334 | 주차 SQL·수렴 | generate-dbjob-tests·run-dbjob-tests selftest `REQ-334[a,b,c,c2,d]` | selftest | 🟢 green |
| REQ-335 | far_future 선택 | run-dbjob-tests selftest `REQ-335[a-c]` | selftest | 🟢 green |
| REQ-336 | 인스턴스 수명 | generate-dbjob-tests selftest `REQ-336[a-c]`, E2E-D3·D4(d) | selftest/E2E | 🟢 green |
| REQ-337 | 런타임 가드 | generate-dbjob-tests selftest `REQ-337[a-e]`, E2E-D4(d)·D9②(f) | selftest/E2E | 🟢 green |
| REQ-338 | InvokeLauncher Spec | generate-scheduled-tests selftest `REQ-338[a,b]`, generate-dbjob-tests selftest `REQ-338c` | selftest | 🟢 green |
| REQ-339 | block-only 모드 | generate-scheduled-tests selftest `REQ-339[a-b]`, E2E-D17(2차 S1) | selftest/E2E | 🟢 green |
| REQ-340 | parseInvoke 접두 | generate-scheduled-tests selftest `REQ-340[a-c]` | selftest | 🟢 green |
| REQ-341 | DbJobInvokeRunner | generate-dbjob-tests selftest `REQ-341[a,b,c,e,g,h]`(가짜 스텁), E2E-D7(d,f), E2E-D2a(g 실 SUT) | selftest/E2E | 🟢 green |
| REQ-342 | JavaSerial | generate-dbjob-tests selftest `REQ-342[a-b]` | selftest | 🟢 green |
| REQ-343 | awaitJobsDone | generate-dbjob-tests selftest `REQ-343[a-b]`, E2E-D15(c), E2E-D16(d) | selftest/E2E | 🟢 green |
| REQ-344 | CLI·종료 코드 | run-dbjob-tests selftest `REQ-344[a-f]` | selftest | 🟢 green |
| REQ-345 | 정적 precheck | run-dbjob-tests selftest `REQ-345[a-e]` | selftest | 🟢 green |
| REQ-346 | 공유 SUT 수명주기 | run-dbjob-tests selftest `REQ-346[a-f]`, E2E-D5 | selftest/E2E | 🟢 green |
| REQ-347 | 준비 게이트 | run-dbjob-tests selftest `REQ-347[a-c]`, E2E-D14(d) | selftest/E2E | 🟢 green |
| REQ-348 | --probe-startup | run-dbjob-tests selftest `REQ-348[a-f,h-j]`, E2E-D2a(g), E2E-D10(d) | selftest/E2E | 🟢 green |
| REQ-349 | --build-override | run-dbjob-tests selftest `REQ-349[a-d]`(JDK 17 필수), E2E-D7 | selftest/E2E | 🟢 green |
| REQ-350 | 누수 검사 exit 4 | run-dbjob-tests selftest `REQ-350[a-b]`, E2E-D13(c) | selftest/E2E | 🟢 green |
| REQ-351 | 중단 정리 | run-dbjob-tests selftest `REQ-351[a-b]`, E2E-D12(c) | selftest/E2E | 🟢 green |
| REQ-352 | shared_sut 추출 3a 불변 | run-listener-tests selftest `REQ-352a`(동일성)·(b), 하네스 리스너 10(c), E2E-D17(d), 커밋 순서 스크립트(e) | selftest/하네스/E2E | 🟢 green |
| REQ-353 | 누수 접미사 매개변수화 | common_lib selftest `REQ-353[a-d]` | selftest | 🟢 green |
| REQ-354 | PostgreSQL 분기(런타임 미검증) | run-dbjob-tests selftest `REQ-354[a-f]`(가짜 docker argv) | selftest | 🟢 green |
| REQ-355 | 스키마 권한 precheck | run-dbjob-tests selftest `REQ-355[a-b]` | selftest | 🟢 green |
| REQ-356 | 공유 SUT 사망 | run-dbjob-tests selftest `REQ-356a` | selftest | 🟢 green |
| REQ-357 | DB1 | check-test-code selftest `REQ-357[a-c]`, 하네스 #10 | selftest/하네스 | 🟢 green |
| REQ-358 | DB2 | check-test-code selftest `REQ-358[a-e]`, 하네스 #10 | selftest/하네스 | 🟢 green |
| REQ-359 | DB3 | check-test-code selftest `REQ-359[a-b]`, 하네스 #10 | selftest/하네스 | 🟢 green |
| REQ-360 | DB4 | check-test-code selftest `REQ-360[a-d]`, 하네스 #10 | selftest/하네스 | 🟢 green |
| REQ-361 | DB5 | check-test-code selftest `REQ-361[a-f]`, 하네스 #10 | selftest/하네스 | 🟢 green |
| REQ-362 | DB6 | check-test-code selftest `REQ-362[a-e]`, 하네스 #10 | selftest/하네스 | 🟢 green |
| REQ-363 | DB7 | check-test-code selftest `REQ-363[a-d]`, 하네스 #10 | selftest/하네스 | 🟢 green |
| REQ-364 | plan-tests 케이스 | 하네스 #8, plan-tests selftest `REQ-364[a-h]` | 하네스/selftest | 🟢 green |
| REQ-365 | dependency-map | 하네스 #6 | 하네스 | 🟢 green |
| REQ-366 | 진입점 매칭 | derive-test-data·scan-test-assets selftest `REQ-366[a-b]` | selftest | 🟢 green |
| REQ-367 | 지시서 | E2E-D16 | E2E | 🟢 green |
| REQ-368 | 라우팅 | E2E-D16 | E2E | 🟢 green |
| REQ-369 | 고정 산출물·발췌 | E2E-D1, 하네스 #9 | E2E/하네스 | 🟢 green |
| REQ-370 | 문서·버전 | E2E-D16(a-d,f), E2E-D17(e) | E2E | 🟢 green |
| REQ-371 | JobRunr 인스턴스 경로 | E2E-D3 | E2E | 🟢 green |
| REQ-372 | 주차 실효·heartbeat 실측 | E2E-D3 | E2E | 🟢 green |
| REQ-373 | dbs recurring 경로 | E2E-D4 | E2E | 🟢 green |
| REQ-374 | 공유 상관·병렬 | E2E-D5 | E2E | 🟢 green |
| REQ-375 | json 경로 | E2E-D6 | E2E | 🟢 green |
| REQ-376 | 주입 폴백 | E2E-D7 | E2E | 🟢 green |
| REQ-377 | serialized 경로 | E2E-D8 | E2E | 🟢 green |
| REQ-378 | 프로브 발화 실패 | E2E-D10 | E2E | 🟢 green |
| REQ-380 | 커버리지·뮤테이션(뮤테이션은 정보용) | E2E-D2b | E2E | 🟢 green |
| REQ-381 | 하네스·selftest 회귀 | E2E-D17(`--regression`) | E2E | 🟢 green |
| REQ-382 | 3a E2E --all | `tests/e2e/listener/run_e2e.py --all` | E2E | 🟢 green |
| REQ-383 | 2차 E2E --all | `tests/e2e/scheduled/run_e2e.py --all` | E2E | 🟢 green |
| REQ-384 | 1차 E2E --all | `tests/e2e/batch/run_e2e.py --all` | E2E | 🟢 green |
| REQ-385 | 누수 0(세션 RUN_ID 범위) | 실행 후 점검(D17 로그) | E2E | 🟢 green |
| REQ-386 | E2E ≤ 1500초(개정 상한 2400) | `tests/e2e/dbjob/run_e2e.py --all` 소요 + 케이스별 실측 | E2E | 🟢 green |
| REQ-395 | JDK 17 전제 | E2E-D17 로그(`java -version`, SKIP 0) | E2E | 🟢 green |
| REQ-396 | E2E 시각 회피 | `run_e2e.py --self-check` `REQ-396[a-c]` | E2E 하네스 | 🟢 green |
| REQ-397 | 완료 시한 메시지 | generate-dbjob-tests selftest `REQ-397a` | selftest | 🟢 green |
| REQ-398 | 바인딩 오류 보고 | generate-dbjob-tests selftest `REQ-398[a-b]` | selftest | 🟢 green |
| REQ-399 | startup.json 손상 | inspect-batch·run-dbjob-tests selftest `REQ-399[a-b]` | selftest | 🟢 green |
| REQ-400 | 알 수 없는 id | inspect-batch selftest `REQ-400[a-b]` | selftest | 🟢 green |
| REQ-401 | 인스턴스 중복 | generate-dbjob-tests selftest `REQ-401a` | selftest | 🟢 green |
| REQ-402 | picked 고착 메시지 | generate-dbjob-tests selftest `REQ-402a` | selftest | 🟢 green |
| REQ-403 | 영역별 기존 동작 불변 | entry_point·common_lib·check-test-code·prepare-test-env selftest `REQ-403[a-d]`(골든) | selftest | 🟢 green |
| REQ-404 | 주차 경쟁 사후 검사 | generate-dbjob-tests selftest `REQ-404[a-d]`, E2E-D3·D4(e) | selftest/E2E | 🟢 green |
| REQ-405 | --dbjob 외부 연동·병렬 재지정 | inspect-batch selftest `REQ-405[a-d]` | selftest | 🟢 green |
| REQ-387 | PostgreSQL 스키마 격리 | — | — | 🔵 out-of-scope |
| REQ-388 | enqueue 잡 진입점 | — | — | 🔵 out-of-scope |
| REQ-389 | persistent schedule | — | — | 🔵 deferred |
| REQ-390 | 멀티 노드 등 | — | — | 🔵 out-of-scope |
| REQ-391 | 비-SQL 스토리지 | — | — | 🔵 out-of-scope |
| REQ-392 | Pro·대시보드 | — | — | 🔵 out-of-scope |
| REQ-393 | ObjectMapper 설정 해석 | — | — | 🔵 deferred |
| REQ-394 | PostgreSQL·MariaDB 런타임 E2E | — | — | 🔵 deferred |

Coverage: 96/96 green (100%) — target 100% (대상: Must 95 + 미연기 Should 1(REQ-386) = 96; Could 3 deferred(🔵): REQ-389, 393, 394; Won't 5(🔵): REQ-387, 388, 390, 391, 392; 폐기 1: REQ-379). 완료 판정 실행은 JDK 17이며 SKIP은 green이 아니다(REQ-395). 근거(2026-10-20, JDK corretto-17.0.18, Task 18 최종 게이트, 직렬 실행): ① `run_tests.py` 70/70, 스위트별 selftest 직접 실행 21스위트 실패 0(common_lib 381, inspect-batch 569, run-dbjob-tests 174, generate-dbjob-tests 143, generate-scheduled-tests 138, check-test-code 305, prepare-test-env 156, plan-tests 181 등. SKIP은 3b 밖의 기준선 2건 — run-listener-tests REQ-234·run-scheduled-job 픽스처 jar — 뿐이고 3b 세 스위트는 0). ② `tests/e2e/listener/run_e2e.py --all` 실패 0, 2326초, RUN_ID `334f83`(REQ-382, `shared_sut` live-echo 변경 후 `echo=None` 3a 경로 포함). ③ `tests/e2e/scheduled/run_e2e.py --all` 실패 0, 936초, RUN_ID `ee6a67`(REQ-383). ④ `tests/e2e/batch/run_e2e.py --all` 실패 0, 1001초, RUN_ID `cef67d`(REQ-384). ⑤ `tests/e2e/dbjob/run_e2e.py --all` D1~D16 실패 0(PASS 59줄), 850초(상한 1500초), RUN_ID `b385ac`; 케이스별 실측/예산 D2a 34/90, D1 6/40, D11 1/10, D9① 1/20, D3(+D15) 90/220, D4 28/160, D5 38/140, D6 24/120, D7 17/110, D8 33/110, D9② 10/30, D10 144/80, D14 6/30, D12 17/50, D13 10/50, D16 0/10, D2b 386/200(케이스 예산은 정보용, REQ-386 게이트는 총 소요). D2b 비-diagnostic 테스트 28건 green, 커버리지 8개 진입점 70% 이상, 뮤테이션 기록 존재(판정 FAIL — 정보용). ⑥ `--regression`(E2E-D17) 전 단계 PASS, 1551초, 하위 RUN_ID `019892`·`86e2a7`·`aaacc1`·`bfa0d1`(java 17.0.18, run_tests 70/70, run_selftests 21/21, 세 스위트 SKIP 0, venv 21/21, compileall, lint.missing_targets [], 추출 커밋 순서, 3a·2차·1차 부분집합). ⑦ `--self-check` 32건 PASS(REQ-396 포함). ⑧ 누수(REQ-385): 이 세션 RUN_ID 12개(위 + 첫 `--regression` `2bd1af`·`577637`·`bd867a`·`dd2ed2`)에 대해 라벨·이름 컨테이너 0, compose 프로젝트 0, 볼륨·네트워크 0, E2E/SUT 프로세스 0. 각 행은 selftest check 이름·E2E 로그 줄의 REQ-ID와 대조했다(근거 1125건, 근거 없는 행 0, 실패 근거 0).

## E2E 케이스 ↔ REQ 색인

| E2E | REQ |
|---|---|
| E2E-D1 | REQ-369a~d |
| E2E-D2 | D2a: REQ-341g, REQ-348g / D2b: REQ-380 |
| E2E-D3 | REQ-330d, REQ-331f, REQ-336d, REQ-371, REQ-372, REQ-404e (D15 묶음 실행) |
| E2E-D4 | REQ-332, REQ-336d, REQ-337d, REQ-373, REQ-404e |
| E2E-D5 | REQ-333e, REQ-346, REQ-374 |
| E2E-D6 | REQ-316d, REQ-375 |
| E2E-D7 | REQ-341d, REQ-341f, REQ-349, REQ-376 |
| E2E-D8 | REQ-319e, REQ-377 |
| E2E-D9 | ① REQ-313, REQ-321, REQ-322 / ② REQ-337f |
| E2E-D10 | REQ-326a, REQ-348d, REQ-378 |
| E2E-D11 | REQ-306d, REQ-307 |
| E2E-D12 | REQ-351c |
| E2E-D13 | REQ-350c |
| E2E-D14 | REQ-347d |
| E2E-D15 | REQ-343c |
| E2E-D16 | REQ-308, REQ-343d, REQ-367, REQ-368, REQ-370a~d, REQ-370f |
| E2E-D17 (`--regression`) | REQ-339a, REQ-352c·d, REQ-370e, REQ-381, REQ-395 |
| 하네스 자체 점검 | REQ-396 |
| 1·2·3a `--all` | REQ-382, REQ-383, REQ-384, REQ-385 |

## 부록 A. 하네스 신규 케이스 (10건, 총 70 — **이 표가 정본**. spec §10.2는 요약)

| # | id | 명령 | 단언 |
|---|---|---|---|
| 1 | `inspect-batch(dbjob-list)` | `inspect-batch --path tests/springboot-dbjob --list` | exit 0, `db_job` 9행, `index.json` `kinds.db_job == 9`, 각 행 한 줄 JSON |
| 2 | `inspect-batch(settle-daily)` | `--dbjob jobrunr:settle-daily`(fixture `dbjob-startup.json` 사본) | `adapter == "jobrunr_v9"`, `isolation.mode == "isolated_instance"`, `trigger.mode == "nudge"`, `trigger.overrides`에 `enabled=true`·`--app.dbs.sync-schedule=-` |
| 3 | `inspect-batch(purge-expired)` | `--dbjob dbscheduler:purge-expired` | `trigger.kind == "dbscheduler.recurring"`, `trigger.mode == "nudge"`, `isolation.mode == "isolated_instance"` |
| 4 | `inspect-batch(notify-user)` | `--dbjob dbscheduler:notify-user` | `data.encoding == "java_builtin"`, `correlation.mode == "payload_field"`, `isolation.mode == "shared_correlated"` |
| 5 | `inspect-batch(send-mail)` | `--dbjob dbscheduler:send-mail` | `data.encoding == "java_custom"`, `trigger.path == "inject"` |
| 6 | `dependency-map(dbjob)` | `dependency-map --entry-kind dbjob --batch-map <notify-user>` | `NotificationMapper` 호출 도달 |
| 7 | `prepare-test-env(dbjob)` | `prepare-test-env --path tests/springboot-dbjob` | compose 블록에 `dbjob`/`dbjob-isolated`, `dbjob.libs`에 두 lib, `ddl.strategy` 기록 |
| 8 | `plan-tests(dbjob)` | `plan-tests --entry-kind dbjob --batch-map <notify-user>` | `success_`, `failure_`, `dataVariant_` 케이스 |
| 9 | `check-test-code(dbjob-valid)` | `check-test-code --profile dbjob` valid fixture(`dbjob-valid/`) | exit 0 |
| 10 | `check-test-code(dbjob-invalid)` | `check-test-code --profile dbjob` invalid fixture | exit 1, `[DB1]`~`[DB7]` 위반 각 1건 이상 |

## 부록 B. selftest 스위트 (신규 2 → 총 21)

- `skills/run-dbjob-tests/selftest.py`(신규): REQ-305b·c, 334c·c2·d, 335, 344~351, 354~356, 399b.
- `skills/generate-dbjob-tests/selftest.py`(신규): REQ-305d, 329~334, 336, 337a~e, 338c, 341a·b·c·e·g·h(가짜 스텁), 342, 343a·b, 397, 398, 401, 402, 404a~c.
- 확장 스위트별 담당:
  - `common_lib`: 301~303, 305a0, 309, 310, 314c, 328e(Python), 353, 403b
  - `inspect-batch`: 304, 305a, 306, 307, 311~326(하네스 겸용 항목 포함), 314a·b·d, 399a, 400, 404d(정적 판정), 405
  - `prepare-test-env`: 327, 328a~d, 403d
  - `entry_point`(common_lib 내): 403a
  - `generate-scheduled-tests`: 328e(Java `TestSchema`), 338a·b, 339, 340(`InvokeLauncher` 정본 위치 — 단일 소유)
  - `check-test-code`: 357~363, 403c
  - `plan-tests`: 364
  - `derive-test-data`·`scan-test-assets`: 366
  - `run-listener-tests`: 352a(동일성 검사)·352b(기존 케이스 불변)

## 부록 C. 회귀 기준선 (3a HEAD `9401c69`, 2026-10-19 실측, JDK 17)

REQ-381e·403의 기준값이다. 3b 구현 뒤 각 스위트의 check 수는 이 값 이상이어야 하고, 기존 check는 모두 통과해야 한다.

| 항목 | 기준값 |
|---|---|
| `tests/run_tests.py` | 60/60 |
| `tests/run_selftests.py` | 19/19 스위트(단, 새 worktree에서는 `run_tests.py`를 먼저 돌려야 함 — 아래 주) |
| assess-coverage | 55/55 |
| assess-mutation | 통과(요약 줄 없음, Docker 케이스는 `--with-docker` 때만) |
| check-test-code | 203/203 |
| common_lib | 137/137 |
| dependency-map | 50/50 |
| derive-test-data | 55/55 |
| find-external-calls | 37/37 |
| generate-listener-tests | 108/108, SKIP 0 |
| generate-scheduled-tests | 131/131, SKIP 0 |
| inspect-batch | 378/378 |
| mutate-red-params | 54/54 |
| plan-tests | 163/163 |
| prepare-test-env | 107/107 |
| run-batch-job | 67/67, SKIP 0 |
| run-listener-tests | 102/102, SKIP 1 |
| run-scheduled-job | 87/87, SKIP 1 |
| scan-test-assets | 통과(요약 줄 없음) |
| server-coverage | 38/38 |
| troubleshoot-failures | 33/33 |

주: 새 worktree에서 `run_selftests.py`를 먼저 돌리면 `plan-tests`·`derive-test-data`·`run-listener-tests`가 실패한다(16/19). 세 스위트가 `run_tests.py`가 만드는 fixture의 `.bbtg/artifacts/batch-map/*.json`(gitignore 대상)을 읽기 때문이다. 기존부터 있던 순서 의존이며, 기준선은 `run_tests.py` → `run_selftests.py` 순서로 잰 값이다. 3b의 회귀 실행(REQ-381)도 같은 순서를 쓴다. 이미 SKIP 1이던 두 스위트(`run-listener-tests`, `run-scheduled-job`)의 SKIP은 3b 범위 밖이다. REQ-395b의 "SKIP 0"은 `common_lib`·`generate-dbjob-tests`·`run-dbjob-tests` 세 스위트 출력 전체에 적용한다(REQ-302·349 포함, 사전 점검 #26).

## 부록 D. 요구사항명세 3-슬롯 리뷰 반영 (2026-10-19)

Claude Sonnet(C), GPT kiro gpt-5.6-terra(G), glm-5 체인 실패 → Claude Sonnet 폴백(F). 전 건 수용.

| 지적 | 반영 |
|---|---|
| C-I1 | REQ-341 (b)(c)(e)(g)(h)를 가짜 스텁 러너 selftest로, 매트릭스·색인 정정. 다른 "범위 → 단일 E2E" 묶음도 점검(REQ-348·380 분리) |
| C-I2 | 사유 접두 닫힌 집합 + `schedule_disabled:`·`unsupported_time_type:`(REQ-313c·324a·326d·307f) |
| C-I3 | jar 클래스 목록(REQ-349a)과 빈 4개(REQ-341h) 분리 |
| C-I4 | REQ-334c 의사코드·park 5회, c2 SQL 오류 |
| C-I5 | REQ-305a0 위치·능력표 |
| C-I6 | REQ-325d `injection_unavailable: unprobed` |
| C-I7 / G-I2 | REQ-302a·a2·f 정규 형식·키 집합·음성 |
| C-I8 / F-I15 | REQ-323b, REQ-330a `meta.poll_seconds` |
| C-I9 / F-I2 | REQ-372b 결정적 양성 비교, 372c |
| C-I10 / F-I12 | 머리말 `--all`/`--regression` 정의, REQ-381·382~386 문구 |
| C-I11 | REQ-395, REQ-302e·349 SKIP ≠ green |
| C-I12 | REQ-352a 동일성 검사, 352e 커밋 순서 스크립트 |
| G-I1 | REQ-301e nullable |
| G-I3 | REQ-404 |
| G-I4 | REQ-370f |
| G-I5 / F-I9 | REQ-385 세션 RUN_ID 범위 |
| F-I1 | REQ-396 |
| F-I3 | REQ-373c 양성 단언, REQ-374b 결정적 중첩 |
| F-I4 | REQ-386b·c, REQ-380d(D2b 재실행 없음) |
| F-I5 | REQ-344d~f, REQ-351b |
| F-I6 | REQ-348h~j, REQ-349d |
| F-I7 | REQ-397~402. 의도적 제외는 없다 |
| F-I8 | REQ-351c 마커, REQ-350c try/finally |
| F-I10 | REQ-357~363 음성 케이스·알고리즘·DB7 대상, REQ-362d, 하네스 #10 DB1~DB7 |
| F-I11 | 부록 C 기준선, REQ-381e, REQ-403 |
| F-I13 | REQ-354 런타임 미검증 표기, psql argv 정확 문자열 |
| F-I14 | REQ-380c 정보용 |

## 변경 이력

- 2026-10-19: 최초 작성(spec 커밋 `3c7f180` 기준, 3-벤더 리뷰 반영본). REQ-301~394, 대상 85. REQ-379는 작성 중 REQ-306·307로 흡수해 폐기했다(번호 재사용 금지).
- 2026-10-19 (3-슬롯 리뷰): 부록 D 전 건 반영. 신규 REQ-395~404(전부 Must), 하위 기준 추가(301e, 302a2·f, 305a0, 324c, 325d, 334c2, 341h, 344d~f, 348h~j, 349d, 357c, 358d·e, 360d, 361f, 362d, 363c·d, 370f, 372c, 380d, 382~384b, 386b·c). 기존 ID 재번호 없음. 분모 85 → 95. 부록 C에 3a HEAD 기준선을 기록했다. design spec §2.1·§2.3·§2.5·§2.7·§4.1·§4.2·§4.5·§6.2·§6.5·§6.6·§6.10·§9·§10.3·§11·§15를 같은 커밋에서 동기화했다.
- 2026-10-19 (plan 3-벤더 리뷰 동기화): 완료 열거 이름을 `DONE_OK`/`DONE_ERR`/`PENDING`/`GONE`으로(REQ-331·332c·333c), REQ-301a 멤버에 `startup_fires_immediately`·`trigger_steps`, REQ-335a에 PostgreSQL 시각 형, REQ-354c psql `-tA`·`-c` 분리, REQ-395b SKIP 0 범위를 세 스위트로, REQ-396c 예시(03:30 일요일), REQ-340 소유 스위트를 `generate-scheduled-tests`로·REQ-338c를 `generate-dbjob-tests`로(매트릭스·부록 B). ID·분모 불변(95).
- 2026-10-19 (SDD 사전 점검 동기화): REQ-341h 빈 이름(예상값, 구현 전 실측 고정), REQ-348b에 `injection_loader_ok`·`injection_override_ok`, REQ-369a 기대 집합을 `generation == supported`(8개)로, 부록 B REQ-404d 소유를 `inspect-batch`로, 부록 C 주석을 REQ-395b와 일치시켰다. ID·분모 불변(95).
- 2026-10-20 (Task 9 리뷰 역전파): REQ-404b·c — JobRunr `nonTargetActivity`를 개수에서 행 목록으로 바꿔 두 어댑터 모두 스냅샷 비교(주차 전에 끝난 비대상 행은 위반 아님). 주입 러너 이름은 어댑터 hints `inject_runner`(REQ-338c argv 불변). 분모 변화 없음. design spec §2.3·§2.5·§15 동기화.
- 2026-10-20 (Task 7 리뷰 역전파): REQ-319f(쓰기 불가 데이터에 shared_correlated·serialized 강제 exit 2), REQ-323f를 `shared_schedule_overrides[]` 구조화 기록 + `compose_schedule_overrides` 합성 규칙으로 구체화, 신규 REQ-405(Must, `--dbjob`의 `--external-calls`·`--parallel-override`). 분모 95 → 96. design spec §2.6·§3.1·§3.2·§6.1·§7·§15를 같은 커밋에서 동기화했다.
- 2026-10-20 (Task 11 리뷰 동기화): REQ-359a 장벽에 `awaitJobsDone(` 추가, REQ-357b JDK 단순 이름 해석, 신규 하위 기준 REQ-362e(isolated_instance teardown 면제). 구현이 먼저 들어간 동작을 문서에 맞춘 것이며 ID·분모 불변(96). design spec §6.6 동기화.
- 2026-10-20 (Task 15 리뷰 반영): REQ-348b에 `failed_step`·`probe_fatal`, 미실행 ⑤의 `null`, `JacksonMissing` 처리, 프로브 대상 모드·재시도·종단 판정을 추가했다(spec §2.7 동기화). ID·분모 불변.
- 2026-10-20 (Task 17 고정 산출물·E2E 실측 역전파): `examples/dbjob/` 고정 산출물로 `run_e2e.py --all`을 처음 측정했다 — D1~D15 green, D16은 문서 단계(Task 18) 전이라 REQ-370a·b·c·f red, 총 878초(REQ-386a 상한 1500초 이내, 개정 없음). 케이스별 실측/예산: D2a 37/90, D1 6/40, D11 1/10, D9① 1/20, D3(+D15) 95/220, D4 30/160, D5 41/140, D6 28/120, D7 20/110, D8 35/110, D9② 10/30, D10 144/80, D14 6/30, D12 17/50, D13 10/50, D16 0/10, D2b 392/200(assess-mutation 포함). 실측 대상 확인(어댑터 변경 없음): JobRunr nudge는 `version` 불변으로 SUCCEEDED, `@Job(retries=2)` 첫 실패는 `state=SCHEDULED` + `FailedState`, heartbeat(PT30S) 원래 `scheduledAt` − 컨테이너 기동 ≈ 32~33초(`immediate_initial=False` 일치), db-scheduler `picked=0` ∧ `last_success` 변화 판정 일치. 계약 보강 3건(ID·분모 불변): ① REQ-373c·d — 테스트가 스케줄러 테이블 SQL 없이(DB6) 재주차·다음 실행 시각을 양성 단언하도록 `dbscheduler_v16` `completionProbe`에 `execution_time` 열을 더했다(Python·Java parity 동일, 판정에는 쓰지 않음). ② REQ-375b — 직렬화기가 프로필에 묶인 one-time 진입점의 같은 고정 테스트가 기본(java_builtin)·json 프로필 모두에서 돌도록 `DbJobEnv.data(stem, jsonLiteral, jdkValue)`(batch-map `data.encoding`으로 선택)를 추가했다. ③ REQ-351c — 하네스가 진단 표지 줄을 실행 중에 보려면 실행기가 테스트 stdout을 실시간으로 흘려야 해서 `shared_sut.run_tests_interruptible(echo=…)`를 추가하고 `run-dbjob-tests`만 켰다(3a 호출은 기본값 그대로). E2E 단언 이름은 `plan-tests` 계획 이름(`success_jobrunrSettleDaily` 등)으로 맞췄고, weekly-report 첫 실패 관측은 계획 케이스 `externalDependencyError_jobrunrWeeklyReport_partner`가 `state=SCHEDULED`까지 단언한다(요구 테스트 수는 늘었다). `rebuild-cache` 고정 batch-map은 serialized 강제 판정이며, D8 비중첩 판정용 4번째 테스트(`serializedDelta_…_burst`)는 계획 3케이스에 더한 E2E 사례다. design spec §2.1·§6.3 동기화.
- 2026-10-20 (Task 17 리뷰 수정 1회차): ① REQ-375b — E2E-D6의 send-mail green이 주입 경로 재실행이 아니라 json 경로에서 오도록, json 프로필 판정(`--spring-profile json` → `encoding=json`, `shared_correlated`)의 계획 4케이스를 별도 클래스 `DbschedulerSendMailJsonDbJobBlackBoxTest`(insertOneTime + `DbJobEnv.data`, `@DisplayName("REQ-375b: …")`)로 생성했다. `run_e2e.py` D6은 이 클래스의 4케이스가 실제로 돌아 green이어야 통과하고(notify-user 성공·실패 케이스 포함, 강화만), D1은 이 클래스를 json 판정으로 검사한다. `DbJobEnv.invoke`가 `trigger.path`와 무관하게 주입하는 것은 결함으로 보지 않았다 — 주입 가능 여부는 어댑터 능력값(`supports_inject`)이 정하고 경로 선택은 생성 단계 몫이다(spec §2.3·§6.3에 거부 규칙 없음). ② weekly-report·partner-sync·send-mail의 `external_isolation`을 `url_prefix`로 재판정했다 — `find-external-calls`가 생성자 `@Value("${app.partner.base-url}")`를 놓쳐 `lock`이 나왔으므로 그 산출물에 `url_properties`를 보정한 입력(`*.url-corrected.json`)으로 `inspect-batch --external-calls`를 다시 실행했다(락 없음). 이 판정에서 partner-sync 외부 케이스 이름이 `externalDependencyError_dbschedulerPartnerSync_partner`로 바뀌어 테스트·스텁·E2E 이름을 맞췄다. `find-external-calls` 탐지 보강은 후속 과제다. ③ 경미 수정: notify-user 빈 문자열 변형의 범위 불변식·`DELETE … LIMIT 1`, WireMock 스텁 `remove`를 `finally`에, `_run_echoing` 시한 초과 selftest와 스냅샷 join, heartbeat 진단의 시한 처리. 재실행: D1·D3·D4·D5·D6·D7 PASS(RUN_ID 65b0b1, 누수 0). ID·분모 불변.
- 2026-10-20 (Task 18 최종 게이트·문서): 매트릭스 96/96 🟢(Coverage 줄에 근거). 문구 정정(ID·분모 불변): REQ-337f D9② 가드를 고정 오프셋 "지금+20초"에서 cron6 `"*/10 * * * * *"` 리스트로(기동 지연 뒤 가드 창 이탈 방지, 하네스는 Task 17부터 이 값), REQ-340 검증 레벨을 매트릭스와 같은 `generate-scheduled-tests` selftest로. E2E-D17의 REQ-395b SKIP 판정이 요약 줄 `0 skipped`를 SKIP으로 오인하던 매칭을 `skip_problems()`(양수 skipped·SKIP 줄·⏭만 검출)로 고쳤다(출력 형식 가정 오류, 단언 강도 불변 — self-check 추가). design spec §6.3(`Handle` 필드), §10.3(D8 클래스 이름·D9② 문구), §12(`cron_min_gap` DST 한계) 동기화.
