# 스케줄 배치(`@Scheduled` · Quartz) 블랙박스 테스트 지원 구현 계획 (2차)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** bbtg가 `@Scheduled` 메서드와 Quartz Job을 진입점으로 탐지하고, 주입 호출기(`scheduled-inject`)와 1회 발화 프로퍼티 오버라이드(`scheduled`) 두 경로로 트리거해, 테스트별 DB 스키마 격리 아래 병렬로 블랙박스 테스트를 생성·실행·검증한다.

**Architecture:** 1차(`worktree-batch-blackbox-support`, HEAD `aba363c`)의 `EntryPoint`·`inspect-batch`·`run-batch-job`·`BatchLauncher`·`check-test-code` BB 규칙을 확장한다. 신설은 `run-scheduled-job`(실행기), `generate-scheduled-tests`(지시서 + 같은 패키지 지원 클래스 템플릿 — 1차 3종 + 신설 7종 = 10종 — + 고정 패키지 오버라이드 소스 4종, 부록 A.1), fixture `tests/springboot-scheduled`, E2E `tests/e2e/scheduled/run_e2e.py`. 오버라이드 설정은 `spring.main.sources` + `PropertiesLauncher loader.path`로 SUT 프로세스에 들어가 no-op 스케줄러로 실 cron을 차단하고 대상을 1회 호출한 뒤 `System.exit`한다. 프로퍼티 경로는 SUT 원래 entrypoint를 장기 실행 컨테이너로 띄워 업무 DB 폴링으로 발화를 관측한다.

**Tech Stack:** Python 3.9+(스킬), Java 17(템플릿·fixture), Spring Boot 3.2.5, Spring Framework 6(`SchedulingConfigurer`, `ApplicationReadyEvent`), Quartz(Boot 관리 버전, JDBC JobStore), ShedLock(`shedlock-spring` + `shedlock-provider-jdbc-template`), MySQL 8, Docker compose v2, JUnit 5 병렬, JaCoCo 0.8.12, H2(selftest).

**Spec:** `docs/superpowers/specs/2026-10-17-scheduled-blackbox-support-design.md`
**요구사항명세:** `docs/superpowers/requirements/2026-10-17-scheduled-blackbox-support-requirements.md` (REQ-101~171, 대상 69)

## Global Constraints

- 1차 산출물 불변: `tests/run_tests.py` 기존 40케이스(HTTP 23 + 배치 17) 기대값과 1차 selftest 기준값(JDK 17: run-batch-job 67/67, server-coverage 38/38, inspect-batch ≥ 88, check-test-code ≥ 106, plan-tests ≥ 114, common_lib ≥ 64, prepare-test-env ≥ 34, dependency-map ≥ 39)은 그대로 통과한다(REQ-148).
- 최종 수치: `tests/run_tests.py` 50/50(23 + 17 + 10), `tests/run_selftests.py` 17/17(tree-sitter 유/무 모두 — 폴백에서 못 하는 판정은 SKIP 표시), `python3 -m compileall -q skills tests` 0(REQ-152).
- Python 3.9 문법(`list[str]` 어노테이션은 `from __future__ import annotations` 아래에서만, `match` 금지, `|` 타입 합집합 금지). Java 템플릿은 Java 17(record 허용), 오버라이드 소스는 `javac --release <SUT java.version>`로 컴파일되므로 SUT 대상 버전 이하 문법만(17 기준 record 허용).
- 산문·주석 한국어, 식별자·커밋 메시지 영어. 커밋 트레일러 2줄 필수.
- 스킬 디렉터리는 하이픈 이름(`run-scheduled-job`)이라 import 불가 — 공유 코드는 `skills/common_lib/`에 둔다. 1차 `precheck_compose`는 `common_lib/coverage_tools.py`로 이동하고 `service="batch"` 기본값을 유지한다.
- 같은 패키지 지원 클래스 템플릿 10종(부록 A.1)은 `package ${PACKAGE};` 1행으로 시작하고 테스트 패키지에 복사된다(`BatchLauncher.nextTid()`는 package-private). 오버라이드 jar 소스 4종은 고정 패키지 `io.bbtg.override`로 치환하지 않는다. 지원 범위 Spring Boot 3.x / Spring 6.x / JDK 17+. sys prop 이름은 부록 A.2가 정본.
- 비밀값은 출력 전 `redact_sys_props`/`redact_text`(Python)·`BatchLauncher.redact`(Java)로 마스킹.
- compose 서비스명 고정: `db`, `wiremock`, `batch`(1차), `scheduled`, `scheduled-inject`. 컨테이너 이름 `bbtg-<RUN_ID>-<tid>`, 라벨 `bbtg.run=<RUN_ID>`.
- 스키마 격리는 MySQL/MariaDB만(`db_per_test`); PostgreSQL은 `lock` 모드 자동(REQ-106c).
- 시계 규칙: DB `--default-time-zone=+00:00`, 앱 `TZ=UTC`, JDBC URL `connectionTimeZone=UTC`.
- 테스트 자원 정리: 테스트가 띄운 compose 프로젝트는 모든 종료 경로에서 `down -v --remove-orphans`; 누수 게이트(컨테이너 label + run 범위 스키마) 0이 아니면 green으로 주장하지 않는다.
- Java 단계는 JDK 17+ 필요(이식성: `JAVA_HOME`이 17+를 가리키면 그대로, CI는 `setup-java`). 이 작업 환경은 기본 `java`가 11이라 `JAVA_HOME=/Users/changjoonbaek/Library/Java/JavaVirtualMachines/corretto-17.0.18/Contents/Home PATH="$JAVA_HOME/bin:$PATH"`를 접두한다. Docker E2E 포트 13307(MySQL)/9091(WireMock).

## Review Focus

spec이 명시하지 않지만 사용자가 만날 입력·조건과, 그것을 못 박는 테스트의 위치:

1. **같은 메서드에 `@Scheduled`가 두 개(`@Schedules`)이고 하나는 외부화, 하나는 하드코딩** — 사용자는 외부화된 쪽으로 프로퍼티 경로가 가능하다고 기대하지만 하드코딩 쪽이 테스트 창 안에 발화하면 오염된다 → Task 3 selftest `REQ-102d` + `REQ-108b`(대표가 외부화여도 alternatives에 창 안 하드코딩이 있으면 `property_path == "unsupported"`).
2. **`@Scheduled` 메서드가 `private`(프록시 불필요한 평범한 빈) 또는 비공개 메서드를 가진 프록시 빈** — 비공개 메서드는 프록시를 거쳐 호출할 수 없으므로 호출기가 대상 객체로 내려가 호출해야 하고(어드바이스 미적용), JDK 프록시의 비공개 메서드는 호출 불가를 명확한 ERROR로 알려야 한다 → Task 7 selftest `REQ-121b`(비-public, 평범한 빈), `REQ-121f`(CGLIB 프록시 + 비공개 → `getSingletonTarget` 경로), `REQ-121g`(JDK 프록시 + 비공개 → `exception=MethodNotOnInterface`).
3. **SUT가 `spring.main.sources`를 `SpringApplicationBuilder`로 덮어쓰는 커스텀 Main** — 주입 무시 → `BBTG_INVOKE` 미출력 → Task 7 `REQ-126f`(프로브 exit 3) + `REQ-127b`(런처 "호출기 미기동").
4. **테스트 DB에 `settledb_T<runId>…` 스키마가 이전 중단 실행에서 남아 있음** — 새 실행은 그것을 자기 run의 것으로 오인하지 않아야 하고(run-id 다름) 같은 run-id 재사용 시에는 `+` 예약 뒤 `CREATE`가 "already exists"로 실패할 수 있다 → Task 7 `REQ-130` 보조 체크: `CREATE DATABASE`가 already-exists면 `DROP IF EXISTS` 후 1회 재시도(selftest `REQ-130g`).
5. **Quartz `JobDetail`이 `storeDurably()`이고 트리거가 DB에만 존재(빈 없음)** — 정적 탐지 불가 → `inspect-batch`는 Job만 등재하고 `trigger.kind == "quartz.jdbc"`, `quartz.trigger_key == null`, `paths == ["inject"]`(triggerJob은 JobKey만 필요) → Task 3 selftest `REQ-104e`.

## 파일 구조

| 경로 | 책임 | 변경 |
|---|---|---|
| `skills/common_lib/entry_point.py` | kind 2종, `load_batch_map` 분기, 저장값 우선 `file_stem`/`pascal_name` | 수정 |
| `skills/common_lib/coverage_tools.py` | `precheck_compose(compose_path, docker_cmd, service="batch")` 이동 | 수정 |
| `skills/common_lib/cron_eval.py` | 6필드 Spring cron 다음 발화 계산(런타임 가드와 `inspect-batch` 정적 판정 공용; Java 쪽은 템플릿에 동일 알고리즘) | 신설 |
| `skills/inspect-batch/detect_sched.py` | `@Scheduled`/ShedLock/Quartz 탐지, `trigger`/`injection`/`isolation`/`coexisting`/`overrides` 산출 | 신설 |
| `skills/inspect-batch/{cli,safety,render}.py` | `--scheduled`/`--quartz`/`--prefer-property`/`--isolation`, `--list` 집계, 렌더 | 수정 |
| `skills/prepare-test-env/cli.py` | `detect_scheduling()`, `scheduled` 레시피, DDL 산출, `isolation.db_per_test` | 수정 |
| `skills/plan-tests/cli.py` | `--entry-kind scheduled`, `_scheduled_cases()` | 수정 |
| `skills/dependency-map/cli.py` | `--entry-kind scheduled` | 수정 |
| `skills/derive-test-data/cli.py`, `skills/scan-test-assets/cli.py` | `--entry "scheduled …"/"quartz …"` | 수정 |
| `skills/check-test-code/cli.py` | `--profile scheduled`, `analyze_scheduled_rules()` SB1~SB7 | 수정 |
| `skills/run-scheduled-job/{cli,selftest}.py`, `SKILL.md`, `selftest_support/` | 실행기(`--build-override`, `--probe-startup`, 레지스트리·누수·SIGINT) | 신설 |
| `skills/generate-scheduled-tests/SKILL.md`, `templates/{TestSchema,ScheduledLauncher,InvokeLauncher,QuartzMeta}.java`, `templates/override/io/bbtg/override/*.java`, `selftest.py`, `selftest_support/` | 지시서·템플릿·오버라이드 소스·JVM selftest | 신설 |
| `tests/springboot-scheduled/` | fixture(진입점 6종) | 신설 |
| `tests/run_tests.py` | fixture 등록 + 10케이스 | 수정 |
| `tests/validate-fixtures/scheduled-valid/`, `scheduled-invalid/` | SB 규칙 fixture | 신설 |
| `tests/e2e/scheduled/run_e2e.py`, `README.md` | E2E-S1~S14 + docs_check | 신설 |
| `commands/create.md`, `commands/run.md` | 라우팅 | 수정 |
| `examples/scheduled/` | 고정 산출물 | 신설(Task 9) |
| `README.md`, `README.en.md`, `.claude-plugin/plugin.json`, `.github/workflows/ci.yml` | 문서·1.3.0·주석 | 수정 |

---

### Task 0: `entry_point.py` — kind 2종과 `load_batch_map` 분기

**REQ-IDs:** REQ-144a, REQ-144b

**Files:**
- Modify: `skills/common_lib/entry_point.py`
- Test: `skills/common_lib/selftest.py`(기존 파일에 체크 추가)

**Interfaces:**
- Consumes: 1차 `EntryPoint`, `StartMethod`, `load_batch_map(path)`. batch-map JSON 스키마는 spec §3.1(정본)이며 Task 3이 산출한다 — 이 task의 selftest는 그 스키마의 최소 부분집합을 임시 JSON으로 만든다.
- Produces: `load_batch_map`이 `kind in ("scheduled_method", "quartz_job")`일 때 `StartMethod(class_fqn, method_name, role)` 1개(role `scheduled`/`quartz`); `EntryPoint.file_stem()`/`pascal_name()`은 `extra["file_stem"]`/`extra["pascal_name"]`이 있으면 그 값을 반환. Task 3·5가 의존.

- [ ] **Step 1: 실패하는 selftest 추가** — `skills/common_lib/selftest.py` 끝(기존 `REQ-148` 체크 근처)에 추가:

```python
# REQ-144a/b: scheduled_method / quartz_job batch-map → StartMethod 1개, 저장된 file_stem/pascal_name 우선
import tempfile as _tf
from common_lib.entry_point import load_batch_map as _lbm
_d = Path(_tf.mkdtemp())
(_d / "s.json").write_text(json.dumps({
    "kind": "scheduled_method", "name": "com.example.settle.schedule.SettleScheduler#settleDaily",
    "source_file": "src/main/java/com/example/settle/schedule/SettleScheduler.java",
    "file_stem": "settle-scheduler-settle-daily", "pascal_name": "SettleSchedulerSettleDaily",
    "start_method": {"class": "com.example.settle.schedule.SettleScheduler", "method": "settleDaily", "signature": "void settleDaily()"},
    "input_axes": []}), encoding="utf-8")
(_d / "q.json").write_text(json.dumps({
    "kind": "quartz_job", "name": "settle.nightly", "source_file": "src/main/java/com/example/settle/quartz/NightlyReportJob.java",
    "file_stem": "settle-nightly", "pascal_name": "SettleNightly",
    "quartz": {"job_key": "settle.nightly", "job_class": "com.example.settle.quartz.NightlyReportJob", "job_class_kind": "QuartzJobBean"},
    "start_method": {"class": "com.example.settle.quartz.NightlyReportJob", "method": "executeInternal"},
    "input_axes": []}), encoding="utf-8")
_s, _q = _lbm(_d / "s.json"), _lbm(_d / "q.json")
check("REQ-144a: scheduled_method → StartMethod 1개 role=scheduled",
      [(m.class_fqn, m.method_name, m.role) for m in _s.start_methods],
      [("com.example.settle.schedule.SettleScheduler", "settleDaily", "scheduled")])
check("REQ-144a: quartz_job → StartMethod 1개 role=quartz executeInternal",
      [(m.class_fqn, m.method_name, m.role) for m in _q.start_methods],
      [("com.example.settle.quartz.NightlyReportJob", "executeInternal", "quartz")])
check("REQ-144b: 저장된 file_stem/pascal_name 우선", (_s.file_stem(), _s.pascal_name(), _q.file_stem(), _q.pascal_name()),
      ("settle-scheduler-settle-daily", "SettleSchedulerSettleDaily", "settle-nightly", "SettleNightly"))
# 1차 Job/Runner 는 저장값이 없으면 기존 파생 규칙 유지
(_d / "r.json").write_text(json.dumps({"kind": "runner", "name": "PurgeRunner", "source_file": "x.java", "runner": {"class": "com.example.PurgeRunner", "start_method": "run"}}), encoding="utf-8")
check("REQ-144b: 저장값 없으면 기존 파생", (_lbm(_d / "r.json").file_stem(), _lbm(_d / "r.json").pascal_name()), ("PurgeRunner", "PurgeRunner"))
```

- [ ] **Step 2: 실패 확인** — `python3 skills/common_lib/selftest.py` → `REQ-144a` 2건 FAIL(start_methods 비어 있음), `REQ-144b` FAIL(`#`가 `_`로 파생됨).

- [ ] **Step 3: 구현** — `skills/common_lib/entry_point.py`:

```python
    def file_stem(self) -> str:
        stored = self.extra.get("file_stem") if isinstance(self.extra, dict) else None
        if stored:
            return stored                                   # inspect-batch 가 저장한 값 우선 (scheduled '#'·quartz '.' 이름은 파생 규칙과 다름)
        return re.sub(r"[^A-Za-z0-9_.-]", "_", self.name)

    def pascal_name(self) -> str:
        stored = self.extra.get("pascal_name") if isinstance(self.extra, dict) else None
        if stored:
            return stored
        parts = [p for p in re.split(r"[^A-Za-z0-9]+", self.name) if p]
        return "".join(p[0].upper() + p[1:] for p in parts)
```

그리고 `load_batch_map`의 분기:

```python
    kind = data.get("kind", "batch_job")
    starts = []
    if kind == "runner":
        r = data.get("runner", {})
        starts.append(StartMethod(r.get("class", ""), r.get("start_method", "run"), "runner"))
    elif kind == "scheduled_method":
        sm = data.get("start_method") or {}
        if sm.get("class") and sm.get("method"):
            starts.append(StartMethod(sm["class"], sm["method"], "scheduled"))
    elif kind == "quartz_job":
        sm = data.get("start_method") or {}
        qz = data.get("quartz") or {}
        cls = sm.get("class") or qz.get("job_class", "")
        method = sm.get("method") or ("executeInternal" if qz.get("job_class_kind") == "QuartzJobBean" else "execute")
        if cls:
            starts.append(StartMethod(cls, method, "quartz"))
    else:
        for step in data.get("steps", []):
            ...  # 기존 코드 그대로
```

`StartMethod.role` 주석을 `reader | processor | writer | tasklet | runner | handler | scheduled | quartz`로, `EntryPoint.kind` 주석을 `http | batch_job | runner | scheduled_method | quartz_job`으로 갱신. `extra` 산출은 기존 그대로(`file_stem`/`pascal_name`이 `extra`에 남는다).

- [ ] **Step 4: 통과 확인** — `python3 skills/common_lib/selftest.py` → 기존 64 + 4 = 68/68.

- [ ] **Step 5: 커밋**

```bash
git add skills/common_lib/entry_point.py skills/common_lib/selftest.py
git commit -m "feat(common_lib): EntryPoint kind scheduled_method/quartz_job, load_batch_map 분기, 저장된 file_stem 우선 (REQ-144)"
```

---

### Task 1: fixture `tests/springboot-scheduled` + 하네스 10케이스(red)

**REQ-IDs:** REQ-157, REQ-152(부분), REQ-101a·104a·109a(하네스 red 상태 등록)

**Files:**
- Create: `tests/springboot-scheduled/pom.xml`, `db/init-schema.sql`, `src/main/resources/application.yml`, `src/main/resources/mapper/OrderMapper.xml`, `src/main/java/com/example/settle/{SettleApplication,schedule/SettleScheduler,schedule/CleanupScheduler,schedule/RateRefresher,schedule/ReportMailer,quartz/NightlyReportJob,quartz/HealthPingJob,quartz/QuartzConfig,config/ShedLockConfig,config/AsyncConfig,external/RateClient,mapper/OrderMapper,model/Order}.java`
- Modify: `tests/run_tests.py`(fixture 등록, `SCHED_PRE_CASES`, 체커 10개)
- Test: `python3 tests/run_tests.py` (신규 10케이스 red, 기존 40 green)

**Interfaces:**
- Produces: fixture 진입점 6종(spec §9.1 표) — `com.example.settle.schedule.SettleScheduler#settleDaily`(cron `${app.settle.cron}`, `@SchedulerLock(name="settleDaily", lockAtMostFor="PT10M")`, `@Transactional`; ORDERS PENDING → SETTLEMENT INSERT + ORDERS status DONE), `CleanupScheduler#purgeExpired`(cron `"0 0 3 * * *"` 하드코딩; `DELETE FROM ORDERS WHERE status='EXPIRED'`), `RateRefresher#refresh`(`fixedDelayString="${app.rate.delay}", initialDelayString="${app.rate.initial}"`; `RateClient.getRate("USD")` → `RATE_CACHE` upsert), `ReportMailer#sendAsync`(cron `${app.report.cron}`, `@Async`; `REPORT` INSERT 500ms 뒤), `NightlyReportJob extends QuartzJobBean`(JobDetail `settle.nightly`, CronTrigger `settle.nightlyTrigger` cron `${app.quartz.cron}`; `REPORT` INSERT), `HealthPingJob implements Job`(JobDetail `health.ping`, cron `"0 0 4 * * ?"` 하드코딩; `RATE_CACHE`에 ping 행). 테이블 ORDERS/SETTLEMENT/RATE_CACHE/REPORT + `shedlock`(앱이 만들지 않음 — DDL은 bbtg가 적용) + `QRTZ_*`(`spring.quartz.jdbc.initialize-schema=never`).
- `application.yml` 기본값: `app.settle.cron: "0 0 2 * * *"`, `app.rate.delay: PT1H`, `app.rate.initial: PT30S`, `app.report.cron: "0 30 2 * * *"`, `app.quartz.cron: "0 0 1 * * ? *"`, `spring.quartz.job-store-type: jdbc`, `spring.quartz.jdbc.initialize-schema: never`, `spring.quartz.properties.org.quartz.jobStore.tablePrefix: QRTZ_`, `settlement.rate-url: https://rate.example.com/api`, `spring.main.web-application-type: none`, `spring.batch` 없음.

- [ ] **Step 1: pom.xml** — 1차 `tests/springboot-batch/pom.xml`을 복사해 `artifactId` `settle-scheduled`, 의존성 교체: `spring-boot-starter`(batch 제외), `spring-boot-starter-jdbc`, `spring-boot-starter-quartz`, `mybatis-spring-boot-starter 3.0.3`, `mysql-connector-j 8.0.33`, `net.javacrumbs.shedlock:shedlock-spring:5.13.0`, `net.javacrumbs.shedlock:shedlock-provider-jdbc-template:5.13.0`, test: `spring-boot-starter-test`, `org.wiremock:wiremock-standalone:3.5.4`. `spring-boot-maven-plugin` 유지(fat jar, `Main-Class: …launch.JarLauncher`).

- [ ] **Step 2: DDL `db/init-schema.sql`**

```sql
CREATE TABLE IF NOT EXISTS ORDERS (
  order_id VARCHAR(32) PRIMARY KEY, partner_id VARCHAR(20) NOT NULL, amount_usd DECIMAL(15,2) NOT NULL,
  status VARCHAR(16) NOT NULL, created_at TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3), processed_at TIMESTAMP(3) NULL);
CREATE TABLE IF NOT EXISTS SETTLEMENT (
  settlement_id BIGINT AUTO_INCREMENT PRIMARY KEY, order_id VARCHAR(32) NOT NULL, partner_id VARCHAR(20) NOT NULL,
  amount_krw DECIMAL(15,2) NOT NULL, status VARCHAR(16) NOT NULL, processed_at TIMESTAMP(3) NOT NULL);
CREATE TABLE IF NOT EXISTS RATE_CACHE (currency VARCHAR(8) PRIMARY KEY, rate DECIMAL(12,4) NOT NULL, refreshed_at TIMESTAMP(3) NOT NULL);
CREATE TABLE IF NOT EXISTS REPORT (report_id BIGINT AUTO_INCREMENT PRIMARY KEY, kind VARCHAR(32) NOT NULL, body VARCHAR(255), created_at TIMESTAMP(3) NOT NULL);
```

- [ ] **Step 3: Java 소스** — 핵심 클래스 본문(나머지는 1차 fixture 관례를 따른다):

```java
// schedule/SettleScheduler.java
@Component
public class SettleScheduler {
    private final OrderMapper orderMapper; private final JdbcTemplate jdbc;
    public SettleScheduler(OrderMapper orderMapper, JdbcTemplate jdbc) { this.orderMapper = orderMapper; this.jdbc = jdbc; }

    @Scheduled(cron = "${app.settle.cron}")
    @SchedulerLock(name = "settleDaily", lockAtMostFor = "PT10M")
    @Transactional
    public void settleDaily() {
        Timestamp now = Timestamp.from(Instant.now());
        for (Order o : orderMapper.findPending()) {
            BigDecimal krw = o.amountUsd().multiply(new BigDecimal("1350")).setScale(2, RoundingMode.HALF_UP);
            jdbc.update("INSERT INTO SETTLEMENT(order_id, partner_id, amount_krw, status, processed_at) VALUES (?,?,?,?,?)",
                    o.orderId(), o.partnerId(), krw, "DONE", now);
            jdbc.update("UPDATE ORDERS SET status = 'DONE', processed_at = ? WHERE order_id = ?", now, o.orderId());
        }
    }
}
// schedule/CleanupScheduler.java — @Scheduled(cron = "0 0 3 * * *") public void purgeExpired() { jdbc.update("DELETE FROM ORDERS WHERE status = 'EXPIRED'"); }
// schedule/RateRefresher.java — @Scheduled(fixedDelayString = "${app.rate.delay}", initialDelayString = "${app.rate.initial}")
//   public void refresh() { BigDecimal r = rateClient.getRate("USD"); jdbc.update("INSERT INTO RATE_CACHE(currency, rate, refreshed_at) VALUES ('USD', ?, ?) ON DUPLICATE KEY UPDATE rate = VALUES(rate), refreshed_at = VALUES(refreshed_at)", r, now); }
//   RateClient 는 RestClient 로 `${settlement.rate-url}/rates/USD` GET, 5xx 면 RateUnavailableException.
// schedule/ReportMailer.java — @Scheduled(cron = "${app.report.cron}") @Async public void sendAsync() { Thread.sleep(500); jdbc.update("INSERT INTO REPORT(kind, body, created_at) VALUES ('mail', 'daily', ?)", now); }
// quartz/NightlyReportJob.java — public class NightlyReportJob extends QuartzJobBean { @Autowired JdbcTemplate jdbc; @Override protected void executeInternal(JobExecutionContext ctx) { jdbc.update("INSERT INTO REPORT(kind, body, created_at) VALUES ('nightly', 'ok', ?)", now); } }
// quartz/HealthPingJob.java — public class HealthPingJob implements Job { ... RATE_CACHE 'PING' upsert }
// quartz/QuartzConfig.java
@Configuration
public class QuartzConfig {
    @Bean JobDetail nightlyDetail() { return JobBuilder.newJob(NightlyReportJob.class).withIdentity("nightly", "settle").storeDurably().build(); }
    @Bean Trigger nightlyTrigger(JobDetail nightlyDetail, @Value("${app.quartz.cron}") String cron) {
        return TriggerBuilder.newTrigger().forJob(nightlyDetail).withIdentity("nightlyTrigger", "settle")
                .withSchedule(CronScheduleBuilder.cronSchedule(cron)).build(); }
    @Bean JobDetail pingDetail() { return JobBuilder.newJob(HealthPingJob.class).withIdentity("ping", "health").storeDurably().build(); }
    @Bean Trigger pingTrigger(JobDetail pingDetail) {
        return TriggerBuilder.newTrigger().forJob(pingDetail).withIdentity("pingTrigger", "health")
                .withSchedule(CronScheduleBuilder.cronSchedule("0 0 4 * * ?")).build(); }
}
// config/ShedLockConfig.java — @Configuration @EnableSchedulerLock(defaultLockAtMostFor = "PT10M") { @Bean LockProvider lockProvider(DataSource ds) { return new JdbcTemplateLockProvider(ds); } }   // usingDbTime 미사용
// config/AsyncConfig.java — @Configuration @EnableAsync { @Bean(name = "applicationTaskExecutor") ThreadPoolTaskExecutor … }
// SettleApplication.java — @SpringBootApplication @EnableScheduling
```

- [ ] **Step 4: 빌드 확인** — `cd tests/springboot-scheduled && JAVA_HOME=… mvn -q -DskipTests package` → `target/settle-scheduled-1.0.0-SNAPSHOT.jar`; `unzip -p target/*.jar META-INF/MANIFEST.MF | grep Main-Class` → `org.springframework.boot.loader.launch.JarLauncher`.

- [ ] **Step 5: 하네스 등록(red)** — `tests/run_tests.py`에 fixture 추가(1차 `springboot-batch` 항목을 본떠):

```python
    "springboot-scheduled": {
        "build_system": "maven", "framework": "spring-boot", "orm": "mybatis", "src_root": "src/main/java",
        "base_package": "com.example.settle",
        "skills": [],                       # 기존 스킬 루프는 쓰지 않고 pre_cases 10건만 — 1차 체커의 Controller 전제가 맞지 않는다
        "controller": "src/main/java/com/example/settle/schedule/SettleScheduler.java", "controller_method": "settleDaily",
        "service": "src/main/java/com/example/settle/schedule/SettleScheduler.java", "service_method": "settleDaily",
        "batch_map": ".bbtg/artifacts/batch-map/settle-scheduler-settle-daily.json", "entry_kind": "scheduled",
        "expected_java_version": "17", "expected_boot_version": "3.2.5", "expected_rdbms": "mysql",
        "expected_artifact_file": "settle-scheduled-1.0.0-SNAPSHOT.jar",
        "pre_cases": [], "extra_cases": [],
    },
```

체커(각각 `_extract_json(output)` 후 REQ 라벨이 붙은 오류 문자열 리스트 반환):

하네스 공통 변경 2줄: 모듈 상단에 `TESTS = Path(__file__).resolve().parent`; `run_cases` 실행 직전에 `fixture["_project_dir"] = str(project_dir)`(체커가 산출물을 읽을 수 있게). `dependency-map` 호출은 `--src-root <p>/src/main/java`를 쓴다(이 CLI에 `--path`는 없다).

```python
def _chk_s_list(output, fixture):            # #1 REQ-101a, 109a
    d = _extract_json(output) or {}
    names = sorted(e["name"] for e in d.get("entry_points", []) if e.get("kind") == "scheduled_method")
    quartz = sorted(e["name"] for e in d.get("entry_points", []) if e.get("kind") == "quartz_job")
    errs = []
    if names != ["com.example.settle.schedule.CleanupScheduler#purgeExpired", "com.example.settle.schedule.RateRefresher#refresh",
                 "com.example.settle.schedule.ReportMailer#sendAsync", "com.example.settle.schedule.SettleScheduler#settleDaily"]:
        errs.append("REQ-101a scheduled: %s" % names)
    if quartz != ["health.ping", "settle.nightly"]:
        errs.append("REQ-101a quartz: %s" % quartz)
    if (d.get("kinds") or {}).get("scheduled_method") != 4 or (d.get("kinds") or {}).get("quartz_job") != 2:
        errs.append("REQ-109a kinds: %s" % d.get("kinds"))
    return errs

def _chk_s_settle(output, fixture):          # #2 REQ-102a, 103a, 108a, 110a, 164a
    d = _extract_json(output) or {}; t = d.get("trigger") or {}; e = []
    if t.get("kind") != "scheduled.externalized" or t.get("property") != "app.settle.cron": e.append("REQ-102a trigger: %s" % t)
    sl = d.get("shedlock") or {}
    if sl.get("name") != "settleDaily" or sl.get("provider") != "JdbcTemplateLockProvider" or sl.get("using_db_time") is not False: e.append("REQ-103a shedlock: %s" % sl)
    co = d.get("coexisting") or []
    if len(co) != 5 or {c["name"] for c in co} != {"com.example.settle.schedule.RateRefresher#refresh", "com.example.settle.schedule.CleanupScheduler#purgeExpired",
                                                    "com.example.settle.schedule.ReportMailer#sendAsync", "settle.nightly", "health.ping"}: e.append("REQ-108a coexisting: %s" % [c.get("name") for c in co])
    ps = d.get("parallel_safety") or {}
    if ps.get("verdict") != "shared_scan" or {x["name"] for x in ps.get("tables", [])} != {"ORDERS", "SETTLEMENT"}: e.append("REQ-110a safety: %s" % ps)
    ov = set(t.get("overrides") or [])
    for need in ("--app.settle.cron=${FIRE_CRON}", "--spring.batch.job.enabled=false", "--app.rate.delay=PT24H", "--app.rate.initial=PT24H", "--app.report.cron=-", "--spring.quartz.auto-startup=false"):
        if need not in ov: e.append("REQ-164a overrides 누락: %s" % need)
    return e

def _chk_s_purge(output, fixture):           # #3 REQ-102b
    t = (_extract_json(output) or {}).get("trigger") or {}
    return [] if t.get("kind") == "scheduled.hardcoded" and t.get("value") == "0 0 3 * * *" else ["REQ-102b trigger: %s" % t]

def _chk_s_refresh(output, fixture):         # #4 REQ-164b
    t = (_extract_json(output) or {}).get("trigger") or {}; ov = set(t.get("overrides") or [])
    return [] if {"--app.rate.delay=PT1H", "--app.rate.initial=${FIRE_INITIAL_DELAY}"} <= ov else ["REQ-164b overrides: %s" % sorted(ov)]

def _chk_s_quartz(output, fixture):          # #5 REQ-104a
    d = _extract_json(output) or {}; q = d.get("quartz") or {}; e = []
    if (d.get("trigger") or {}).get("kind") != "quartz.jdbc": e.append("REQ-104a kind")
    if not q.get("job_class", "").endswith("NightlyReportJob") or q.get("trigger_key") != "settle.nightlyTrigger" or q.get("cron_property") != "app.quartz.cron" or q.get("table_prefix") != "QRTZ_": e.append("REQ-104a quartz: %s" % q)
    if d.get("file_stem") != "settle-nightly" or d.get("pascal_name") != "SettleNightly": e.append("REQ-104a stem/pascal")
    return e

def _chk_s_env(output, fixture):             # #6 REQ-145a
    d = _extract_json(output) or {}; q = d.get("quartz") or {}; sl = d.get("shedlock") or {}; iso = (d.get("isolation") or {}).get("db_per_test") or {}; e = []
    if (q.get("job_store_type"), q.get("table_prefix"), q.get("clustered"), q.get("datasource")) != ("jdbc", "QRTZ_", False, "primary"): e.append("REQ-145a quartz: %s" % q)
    if (sl.get("present"), sl.get("provider"), sl.get("using_db_time"), sl.get("datasource")) != (True, "JdbcTemplateLockProvider", False, "primary"): e.append("REQ-145a shedlock: %s" % sl)
    if (iso.get("supported"), iso.get("ddl_strategy")) != (True, "files"): e.append("REQ-145a isolation: %s" % iso)
    if (d.get("scheduled") or {}).get("launcher_class") != "org.springframework.boot.loader.launch.PropertiesLauncher": e.append("REQ-145a launcher_class")
    return e

def _chk_s_plan(output, fixture):            # #7 REQ-143a
    d = _extract_json(output) or {}; ids = {tc["id"]: tc for tc in d.get("test_cases", [])}; e = []
    for need in ("happyPath_settleDaily_invoke", "happyPath_settleDaily_property", "noTarget_settleDaily", "lockHeld_settleDaily"):
        if need not in ids: e.append("REQ-143a missing %s" % need)
    if ids.get("lockHeld_settleDaily", {}).get("path") != "inject": e.append("REQ-143a lockHeld path")
    return e

def _chk_s_depmap(output, fixture):          # #8 REQ-144c
    d = Path(fixture["_project_dir"]) / ".bbtg/artifacts/dependency-map"
    files = sorted(d.glob("*.md"), key=lambda f: f.stat().st_mtime) if d.exists() else []
    text = files[-1].read_text(encoding="utf-8") if files else ""
    e = []
    if "SettleScheduler.settleDaily" not in text: e.append("REQ-144c root")
    if "[Table] ORDERS" not in text or "[Table] SETTLEMENT" not in text: e.append("REQ-144c tables")
    return e

def _chk_s_ctc_valid(output, fixture):       # #9 REQ-137, 142
    return [] if '"valid": true' in output else ["REQ-142 scheduled-valid 가 통과하지 않음: %s" % output[-400:]]

def _chk_s_ctc_invalid(output, fixture):     # #10 REQ-137
    need = ("[SB1]", "[SB2]", "[SB3]", "[SB4]", "[SB5]", "[SB6]", "[SB7]")
    missing = [n for n in need if n not in output]
    return [] if not missing else ["REQ-137 scheduled-invalid 누락 규칙: %s" % missing]
```

`#8`은 `fixture["_project_dir"]`(위 공통 변경)로 산출물 디렉터리를 찾는다. **프로브 파일**: `tests/springboot-scheduled/.bbtg/artifacts/test-env/scheduled-startup.json`(`{"injection_ok": true, "startup_seconds": 4.0, "recommended_allowance_seconds": 16, "loader_path": "/bbtg,BOOT-INF/classes,BOOT-INF/lib", "launcher_class": "org.springframework.boot.loader.launch.PropertiesLauncher", "grant_ok": true, "shedlock_lock_held_ok": true}`)을 fixture에 커밋하고 `.gitignore`에 `!tests/springboot-scheduled/.bbtg/`, `!tests/springboot-scheduled/.bbtg/**`를 추가한다 — 하네스는 `batch-map`만 지우므로 유지되며, 이것이 없으면 `injection.supported == "unknown"`이라 #7의 `*_invoke`/`lockHeld` 케이스가 생성되지 않는다(Task 3 REQ-163g).

```python
_SP = lambda s, n: [sys.executable, str(s / n / "cli.py")]
SCHED_PRE_CASES = [
    {"id": "inspect-batch(sched-list)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--list"), "check": _chk_s_list},
    {"id": "inspect-batch(settleDaily)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--scheduled", "com.example.settle.schedule.SettleScheduler#settleDaily"), "check": _chk_s_settle},
    {"id": "inspect-batch(purgeExpired)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--scheduled", "com.example.settle.schedule.CleanupScheduler#purgeExpired"), "check": _chk_s_purge},
    {"id": "inspect-batch(refresh)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--scheduled", "com.example.settle.schedule.RateRefresher#refresh"), "check": _chk_s_refresh},
    {"id": "inspect-batch(quartz-nightly)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--quartz", "settle.nightly"), "check": _chk_s_quartz},
    {"id": "prepare-test-env(scheduled)", "cmd": lambda s, p, f: _SP(s, "prepare-test-env") + ["--path", str(p)], "check": _chk_s_env},
    {"id": "plan-tests(scheduled)", "cmd": lambda s, p, f: _SP(s, "plan-tests") + ["--entry-kind", "scheduled", "--batch-map", str(p / f["batch_map"]), "--output", str(p / ".bbtg/artifacts/test-plan")], "check": _chk_s_plan},
    {"id": "dependency-map(scheduled)", "cmd": lambda s, p, f: _SP(s, "dependency-map") + ["--entry-kind", "scheduled", "--batch-map", str(p / f["batch_map"]), "--src-root", str(p / "src/main/java")], "check": _chk_s_depmap},
    {"id": "check-test-code(scheduled-valid)", "cmd": lambda s, p, f: _SP(s, "check-test-code") + ["--profile", "scheduled", "--batch-map", str(p / f["batch_map"]), "--java-file", str(TESTS / "validate-fixtures/scheduled-valid/SettleSchedulerSettleDailyScheduledBlackBoxTest.java"), "--internal-package", "com.example.settle"], "check": _chk_s_ctc_valid},
    {"id": "check-test-code(scheduled-invalid)", "cmd": lambda s, p, f: _SP(s, "check-test-code") + ["--profile", "scheduled", "--batch-map", str(p / f["batch_map"]), "--java-file", str(TESTS / "validate-fixtures/scheduled-invalid/BadScheduledBlackBoxTest.java"), "--internal-package", "com.example.settle"], "check": _chk_s_ctc_invalid, "expect_exit_nonzero": True},
]
FIXTURES["springboot-scheduled"]["pre_cases"] = SCHED_PRE_CASES
```

`prepare-test-env`·`plan-tests`·`dependency-map` 인자명은 각 CLI의 `--help`로 재확인한다(위 라인은 현재 `--help` 기준). 하네스가 pre_cases 전에 `.bbtg/artifacts/batch-map`를 지우는 1차 로직은 fixture 공통이므로 그대로 적용된다.

- [ ] **Step 6: red 확인** — `python3 tests/run_tests.py` → `Results: 40/50 passed, 10 failed`(신규 10건만 FAIL: `--scheduled` 미지원 argparse 오류 등). 기존 40 green 유지 확인.

- [ ] **Step 7: 커밋**

```bash
git add tests/springboot-scheduled tests/run_tests.py .gitignore
git commit -m "test(fixture): springboot-scheduled fixture(진입점 6종) + 프로브 파일 + 하네스 10케이스 red (REQ-157)"
```

**Task 7 selftest 전제**: 이 fixture 빌드가 Quartz·ShedLock·Spring jar를 `~/.m2`에 내려받는다. Task 7 selftest는 `mvn -q -f tests/springboot-scheduled/pom.xml dependency:build-classpath -Dmdep.outputFile=<scratch>/cp.txt`로 classpath를 얻어(캐시, 60초) 버전 혼합을 피한다.

---

### Task 2: E2E 스켈레톤 `tests/e2e/scheduled/run_e2e.py` (red)

**REQ-IDs:** REQ-153(스크립트 골격), REQ-156·158·159·160·165·167(케이스 정의, red)

**Files:**
- Create: `tests/e2e/scheduled/run_e2e.py`, `tests/e2e/scheduled/README.md`
- Modify: `docs/superpowers/requirements/2026-10-17-scheduled-blackbox-support-requirements.md`(E2E 행 🔴→🟡)

**Interfaces:**
- Consumes: 1차 `tests/e2e/batch/run_e2e.py`의 구조(`log/sh/prepare_workspace/leaked_containers/docker_available/load_runs/_ts/surefire_counts/CASES/NO_WORKSPACE/main`)를 복사해 상수만 바꾼다: `FIXTURE = REPO/"tests/springboot-scheduled"`, `EXAMPLES = REPO/"examples/scheduled"`, `DB_URL = "jdbc:mysql://localhost:13307/settledb?connectionTimeZone=UTC"`, `ADMIN_USER/ADMIN_PASS = "root"/"root_pass"`, `COMPOSE_PROJECT = "bbtg-e2e-s-" + RUN_ID`.
- Produces: `run_scheduled_job(ws, test_classes, extra=())`(1차와 같이 `--wiremock-url http://localhost:9091`을 넘기고 `--db-admin-user/--db-admin-password`를 더함), `mysql(ws, sql, …)`·`leaked_schemas(ws)`(`docker compose exec -T db mysql … -e "SHOW DATABASES LIKE 'settledb\\_T<RUN_ID>%'"`), `registry_residual(ws)`, `surefire_method_result/surefire_failure_text`, 케이스 함수 `case_s1..case_s14`, `case_docs` — 모두 부록 C 코드가 정본.

- [ ] **Step 1: 스크립트 작성** — 1차 파일을 복사한 뒤 CASES를 다음 정의로 교체(각 케이스는 요구사항명세 E2E↔REQ 색인의 REQ-ID를 `log`의 첫 인자로 쓴다):

```python
def case_s1(ws):   # REQ-118, 119, 126, 156a
    bb = "src/test/java/com/example/settle/blackbox/"
    expected = [bb + c + ".java" for c in ("SettleSchedulerSettleDailyScheduledBlackBoxTest", "CleanupSchedulerPurgeExpiredScheduledBlackBoxTest",
                "RateRefresherRefreshScheduledBlackBoxTest", "ReportMailerSendAsyncScheduledBlackBoxTest", "SettleNightlyQuartzBlackBoxTest",
                "HealthPingQuartzBlackBoxTest", "BatchLauncher", "BatchMeta", "Db", "SchemaDb", "TestSchema", "ScheduledLauncher", "InvokeLauncher", "QuartzMeta", "MiniJson", "CronEval", "WireMockStubs")] + [
                "docker/docker-compose.yml", "docker/bbtg-override/override.jar", "docker/init-db/02-shedlock.sql", "docker/init-db/03-quartz-mysql.sql",
                ".bbtg/artifacts/test-env/scheduled-startup.json"]
    missing = [e for e in expected if not (ws / e).exists()]
    if missing:
        return log(["REQ-156"], "E2E-S1", "frozen artifacts present", "FAIL missing=%s" % missing)
    cfg = json.loads(sh(["docker", "compose", "-f", "docker/docker-compose.yml", "config", "--no-interpolate", "--format", "json"], ws, check=True).stdout)
    inj = cfg["services"].get("scheduled-inject") or {}
    ep = " ".join(inj.get("entrypoint") or [])
    ok_ep = "-Dloader.path=/bbtg,BOOT-INF/classes,BOOT-INF/lib" in ep and "PropertiesLauncher" in ep and any("/bbtg" in v for v in map(str, inj.get("volumes") or []))
    log(["REQ-119"], "E2E-S1", "scheduled-inject entrypoint/loader.path/volume", "PASS" if ok_ep else "FAIL %s" % ep)
    probe = json.loads((ws / ".bbtg/artifacts/test-env/scheduled-startup.json").read_text())
    ok_probe = all(k in probe for k in ("injection_ok", "startup_seconds", "loader_path", "launcher_class", "grant_ok", "shedlock_lock_held_ok")) and probe["injection_ok"] is True and probe["startup_seconds"] > 0
    log(["REQ-126"], "E2E-S1", "probe file 6 fields", "PASS" if ok_probe else "FAIL %s" % probe)
    absolute = sh(["grep", "-rln", "/Users/", str(ws / "src/test"), str(ws / "docker"), str(ws / ".bbtg")], ws).stdout.strip()
    for cls in ("SettleSchedulerSettleDaily", "CleanupSchedulerPurgeExpired", "RateRefresherRefresh", "ReportMailerSendAsync"):
        p = sh([sys.executable, str(SKILLS / "check-test-code/cli.py"), "--profile", "scheduled",
                "--batch-map", str(ws / ".bbtg/artifacts/batch-map" / (kebab(cls) + ".json")),
                "--java-file", str(ws / (bb + cls + "ScheduledBlackBoxTest.java")), "--wiremock-dir", str(ws / "src/test/resources/wiremock"),
                "--sql-dir", str(ws / "src/test/resources/sql"), "--internal-package", "com.example.settle"], ws)
        if p.returncode != 0:
            return log(["REQ-156"], "E2E-S1", "check-test-code --profile scheduled " + cls, "FAIL\n" + p.stdout[-1500:])
    for cls, stem in (("SettleNightly", "settle-nightly"), ("HealthPing", "health-ping")):
        p = sh([sys.executable, str(SKILLS / "check-test-code/cli.py"), "--profile", "scheduled", "--batch-map", str(ws / ".bbtg/artifacts/batch-map" / (stem + ".json")),
                "--java-file", str(ws / (bb + cls + "QuartzBlackBoxTest.java")), "--internal-package", "com.example.settle"], ws)
        if p.returncode != 0:
            return log(["REQ-156"], "E2E-S1", "check-test-code " + cls, "FAIL\n" + p.stdout[-1500:])
    log(["REQ-156"], "E2E-S1", "frozen artifacts pass scheduled profile; no absolute paths", "PASS" if not absolute else "FAIL abs=%s" % absolute)
```

`kebab(cls)`는 `SettleSchedulerSettleDaily → settle-scheduler-settle-daily`(1차 `check-test-code._job_kebab`와 같은 규칙)를 스크립트 안에 둔다.

```python
def case_s2(ws):   # REQ-147e, 156b, 166
    classes = ",".join(c + "ScheduledBlackBoxTest" for c in ("SettleSchedulerSettleDaily", "CleanupSchedulerPurgeExpired", "RateRefresherRefresh", "ReportMailerSendAsync")) \
              + ",SettleNightlyQuartzBlackBoxTest,HealthPingQuartzBlackBoxTest"
    p = run_scheduled_job(ws, classes); out = p.stdout + p.stderr
    if p.returncode != 0:
        return log(["REQ-156"], "E2E-S2", "run green", "FAIL rc=%s\n%s" % (p.returncode, out[-3000:]))
    n, bad = surefire_counts(out)
    if n < 14 or bad != 0:
        return log(["REQ-156"], "E2E-S2", "tests run>=14 failures=0", "FAIL run=%s bad=%s" % (n, bad))
    q = sh([sys.executable, str(SKILLS / "assess-coverage/cli.py"), "--project-dir", ".", "--dependency-map", ".bbtg/artifacts/dependency-map", "--server-dir", "target/server"], ws)
    log(["REQ-156"], "E2E-S2", "assess-coverage >=70% PASS", "PASS" if q.returncode == 0 and re.search(r"Overall: (\d+)/\1 PASS, 0/\1 FAIL", q.stdout) else "FAIL\n" + q.stdout[-1500:])
    neg = run_scheduled_job(ws, "NoSuchTest", extra=["--no-coverage"])
    log(["REQ-147"], "E2E-S2", "zero tests -> exit 1 + '실행 건수 0'", "PASS" if neg.returncode == 1 and "실행 건수 0" in (neg.stdout + neg.stderr) else "FAIL rc=%s" % neg.returncode)
```

```python
def case_s3(ws):   # REQ-116d, 132c, 165
    p = run_scheduled_job(ws, "SettleSchedulerSettleDailyScheduledBlackBoxTest", extra=["--no-coverage"])
    out = p.stdout + p.stderr; n, bad = surefire_counts(out)
    runs, _ = load_runs(ws)
    prop = [r for r in runs if any("app.settle.cron=" in a for a in r["args"])]
    ok = p.returncode == 0 and bad == 0 and n >= 2 and prop and all(r["state"] == "STOPPED" for r in prop) and not leaked_containers()
    log(["REQ-165", "REQ-116", "REQ-132"], "E2E-S3", "invoke+property both green, property record STOPPED, no leaked containers",
        "PASS" if ok else "FAIL rc=%s n=%s bad=%s states=%s" % (p.returncode, n, bad, [r.get("state") for r in prop]))

```

S4~S14와 공용 헬퍼(`surefire_method_result`, `surefire_failure_text`, `mysql`, `leaked_schemas`, `registry_residual`, `kebab`)는 **부록 C의 코드 그대로** 쓴다(`--test-classes "Class#method"`는 1차 `build_test_command`가 값을 `-Dtest=`로 그대로 넘기므로 메서드 단위 선택이 된다). 아래 표는 각 케이스의 PASS 조건 요약이다:

| 케이스 | 실행 | PASS 조건 |
|---|---|---|
| S4 | `SettleSchedulerSettleDailyScheduledBlackBoxTest` | `lockHeld_settleDaily == "pass"` |
| S5 | `SettleNightlyQuartzBlackBoxTest`(1회) + 같은 `RUN_ID`로 `#quartzJdbcNudge_nightly`(`--include-tags nudge`) 5회 | `quartzHappyPath_nightly_invoke`·`_property`·`triggerStateRestored_nightly` pass; nudge 5회 중 pass ≥ 4, flake율 출력 |
| S6 | 6클래스 `--batch-parallelism 4` 5회 반복(`RUN_ID` 고정) | 5/5 rc 0, `summary.max_concurrency >= 3`, 끝에 `leaked_schemas(ws) == []`, `registry_residual(ws) == ∅`, 생성 평균 시간(stdout `TestSchema created <name> in Nms` 집계) 출력 |
| S7 | `CleanupSchedulerPurgeExpiredScheduledBlackBoxTest,ReportMailerSendAsyncScheduledBlackBoxTest` | `happyPath_purgeExpired_invoke`·`asyncPath_sendAsync` pass |
| S8 | `TimeoutDiagnosticTest`(`--include-tags diagnostic`) — 테스트가 `ScheduledLauncher.startExact(…, Duration.ofSeconds(1))`(max 규칙을 적용하지 않는 진단 전용 진입점)로 띄우고 `assertThrows(AssertionError)` 메시지를 stdout에 echo | rc 0, stdout에 "스케줄 미발화"·"실측 기동"; `leaked_containers()==[]`, `leaked_schemas(ws)==[]` |
| S9 | `Popen`으로 6클래스 실행 → 컨테이너가 1개 이상 관측되면 SIGINT | rc ≠ 0, 컨테이너 0, `leaked_schemas(RUN_ID)==[]`, `schemas.txt` 잔존 ∅ |
| S10 | 1차 `tests/e2e/batch`의 `prepare_workspace`로 배치 스크래치도 만들어 `run-batch-job`(SettlementJob) 뒤 같은 `--run-id`·`--server-dir`로 `run-scheduled-job`(SettleDaily) | 둘 다 rc 0, `server-coverage.exec` 1개, 누수 0 |
| S11 | 정적 | README/plugin/ci/commands/SKILL.md 문구(REQ-150·151·155·170·171·117d) |
| S12 | `run_tests.py`·`run_selftests.py`·compileall | "50/50", "17/17", rc 0 |
| S13 | 설정 변형: compose의 `scheduled`/`scheduled-inject` 환경에 `APP_RATE_DELAY=PT5S APP_RATE_INITIAL=PT0S`를 넣은 사본으로 `SettleSchedulerSettleDailyScheduledBlackBoxTest` 실행 | `noInterference_settleDaily`(주입 호출 뒤 `RATE_CACHE`·`REPORT` 0행 단언) pass + `happyPath_settleDaily_property` pass; 런타임 가드: `--extra-sys-prop test.scheduled.coexisting-crons=…#purgeExpired=<now+20s>`로 `#happyPath_settleDaily_property` 1건 → rc ≠ 0, surefire 실패 텍스트에 "관측 창 안에 발화", 컨테이너 0 |
| S14 | `lock-mode/` 클래스를 `src/test/java`에 복사 후 실행 → `happyPath_settleDaily_invoke` pass; `LeakDiagnosticTest`(`--include-tags diagnostic`, drop 생략) → rc 4 + 출력에 `leaked_schemas(ws)` 이름, 삭제되지 않음; 스크립트가 직접 `DROP DATABASE` |

- [ ] **Step 2: README** — 1차 `tests/e2e/batch/README.md` 형식으로 실행 전제(Docker, JDK 17, 포트 13307/9091, `examples/scheduled` 존재), 케이스↔REQ 표(요구사항명세 색인과 동일), 실행 예시.

- [ ] **Step 3: red 확인** — `python3 tests/e2e/scheduled/run_e2e.py --case E2E-S11` → FAIL(문구 없음); `--case E2E-S1`은 `examples/scheduled` 부재로 FAIL 로그 후 exit 1.

- [ ] **Step 4: 매트릭스 갱신** — 요구사항명세의 E2E 수용 테스트 행(116, 118, 119, 126, 132, 133, 134, 147, 150, 151, 152, 155~160, 162, 165~168, 170, 171 중 E2E 레벨 부분) Status를 `🟡 red`로.

- [ ] **Step 5: 커밋**

```bash
git add tests/e2e/scheduled docs/superpowers/requirements
git commit -m "test(e2e): 스케줄 배치 E2E-S1~S14 + docs_check 스켈레톤 (red)"
```

---

### Task 3: `inspect-batch` 확장 — `detect_sched.py`, `common_lib/cron_eval.py`, CLI·렌더

**REQ-IDs:** REQ-101, 102, 103, 104, 105, 106, 107c, 108, 109, 110, 111, 113, 163, 164

**Files:**
- Create: `skills/inspect-batch/detect_sched.py`, `skills/common_lib/cron_eval.py`
- Modify: `skills/inspect-batch/cli.py`, `skills/inspect-batch/detect.py`(`scan_entry_points`에 스케줄·Quartz 등재 추가), `skills/inspect-batch/render.py`(스케줄 섹션), `skills/inspect-batch/selftest.py`, `skills/common_lib/selftest.py`(cron_eval), `skills/inspect-batch/SKILL.md`
- Test: `python3 skills/inspect-batch/selftest.py`, `python3 skills/common_lib/selftest.py`, 하네스 #1~#5

**Interfaces:**
- Consumes: Task 0 `EntryPoint`; 1차 `detect._all_classes/_fqn/_source/_resolve_type/_source_tables/_mapper_call_tables/_sql_literals`, `safety.judge_parallel_safety`(쓰지 않음 — 스케줄은 항상 shared_scan), `JavaParser`(`jc.methods[].annotations/body/name/modifiers`, `jc.implements`, `jc.extends`, `jc.imports`, `jc.package`), 프로브 파일 `.bbtg/artifacts/test-env/scheduled-startup.json`, `prepare-test-env` 산출물 `.bbtg/artifacts/test-env/test-env.json`(있으면 `isolation.db_per_test.ddl_strategy`·`quartz.datasource`·`shedlock.datasource`를 읽는다; 없으면 자체 탐지).
- Produces:
  - `common_lib.cron_eval.next_fire(cron6: str, now: datetime, zone: str = "UTC", dialect: str = "spring") -> datetime | None` — Spring 6필드(`초 분 시 일 월 요일`) / Quartz(`dialect="quartz"`: 7번째 연도 선택, 숫자 요일 1=SUN) 지원 문법 `*`, `?`, `*/n`, `a-b`, `a,b`, `a-b/n`, 요일 `MON-SUN`·`0-7`; 미지원 토큰(`L`, `W`, `#`, step 0, 범위 밖) → `CronUnsupported` 예외. `fires_within(cron6, now, window_seconds, zone="UTC", dialect="spring") -> bool`(미지원 → True 보수).
  - `detect_sched.scan_scheduled(src_root, parser) -> list[dict]`(`--list` 행: `kind/name/trigger_kind/source_file`), `detect_sched.analyze_scheduled(name, src_root, parser, build_text, root, prefer_property=False, isolation=None) -> dict`, `detect_sched.analyze_quartz(job_key, …) -> dict` — spec §3.1 JSON 스키마 전부(`trigger{kind,attribute,value,property,default,zone,zone_property,alternatives,prefer,paths,property_path,unsupported_reason,extra_await_seconds,overrides}`, `start_method{class,method,signature,async,transactional}`, `shedlock{…,datasource}`, `quartz{…}`, `injection{supported,hint,launcher_class,loader_path,boot_version}`, `isolation{mode,supported,reason,components,ddl_strategy,schema_template,ddl}`, `parallel_safety`, `coexisting[]`, `warnings[]`, `file_stem`, `pascal_name`).
  - `detect_sched.OBS_WINDOW_SECONDS = 10 + 600 + 30`(정적 판정용 최대 창: 최소 allowance + SB3 최대 awaitDb 10분 + 30초).

- [ ] **Step 1: `cron_eval` selftest(red)** — `skills/common_lib/selftest.py`에:

```python
from common_lib import cron_eval as _ce
from datetime import datetime as _dt, timezone as _tz
_now = _dt(2026, 10, 17, 9, 0, 0, tzinfo=_tz.utc)
check("REQ-162: cron next_fire 일 1회", _ce.next_fire("0 0 3 * * *", _now, "UTC").isoformat(), "2026-10-18T03:00:00+00:00")
check("REQ-162: cron next_fire 초 단위 */5", _ce.next_fire("*/5 * * * * *", _now, "UTC").isoformat(), "2026-10-17T09:00:05+00:00")
check("REQ-162: cron zone", _ce.next_fire("0 0 18 * * *", _now, "Asia/Seoul").isoformat(), "2026-10-18T09:00:00+00:00")   # KST 18:00 == UTC 09:00 == now → strictly after → 다음 날
check("REQ-162: 요일 이름에 L/W 포함(WED) 허용", _ce.next_fire("0 0 3 * * WED", _now, "UTC").isoformat(), "2026-10-21T03:00:00+00:00")
check("REQ-162: 월 이름 JUL 허용", _ce.next_fire("0 0 3 1 JUL *", _now, "UTC").isoformat(), "2027-07-01T03:00:00+00:00")
check("REQ-162: step 0 → CronUnsupported", _ce.fires_within("*/0 * * * * *", _now, 60, "UTC"), True)
check("REQ-162: quartz 7필드 연도", _ce.next_fire("0 0 4 * * ? *", _now, "UTC", dialect="quartz").isoformat(), "2026-10-18T04:00:00+00:00")
check("REQ-162: quartz 숫자 요일 2=MON", _ce.next_fire("0 0 4 ? * 2", _now, "UTC", dialect="quartz").isoformat(), "2026-10-19T04:00:00+00:00")
check("REQ-162: cron 요일 이름", _ce.next_fire("0 30 1 * * MON-FRI", _dt(2026, 10, 17, 9, 0, tzinfo=_tz.utc), "UTC").isoformat(), "2026-10-19T01:30:00+00:00")   # 10/17 토 → 월
check("REQ-162: fires_within 창 밖", _ce.fires_within("0 0 3 * * *", _now, 640, "UTC"), False)
check("REQ-162: fires_within 창 안", _ce.fires_within("0 0 3 * * *", _dt(2026, 10, 17, 2, 59, 30, tzinfo=_tz.utc), 100, "UTC"), True)
check("REQ-162: 미지원 문법 → 보수(True)", _ce.fires_within("0 0 3 L * ?", _now, 60, "UTC"), True)
_raised = False
try: _ce.next_fire("0 0 3 ? * 1#2", _now, "UTC")
except _ce.CronUnsupported: _raised = True
check("REQ-162: CronUnsupported", _raised, True)
```

(규칙: 다음 발화는 now **이후**(strictly after).)

- [ ] **Step 2: `cron_eval.py` 구현**

```python
#!/usr/bin/env python3
"""Spring 6필드 cron(초 분 시 일 월 요일)의 다음 발화 시각 — 런타임 가드(ScheduledLauncher 와 동일 알고리즘)와 inspect-batch 정적 판정용.
지원: * ? */n a-b a,b a-b/n, 요일 0-7(0·7=SUN)·MON..SUN, 월 1-12·JAN..DEC. 미지원(L W # 등) → CronUnsupported.
Python 3.9: zoneinfo 표준 모듈."""
from __future__ import annotations
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

class CronUnsupported(ValueError):
    pass

_DOW = {"SUN": 0, "MON": 1, "TUE": 2, "WED": 3, "THU": 4, "FRI": 5, "SAT": 6}
_MON = {m: i + 1 for i, m in enumerate(["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"])}
_RANGES = [(0, 59), (0, 59), (0, 23), (1, 31), (1, 12), (0, 7)]


def _expand(field: str, lo: int, hi: int, names: dict) -> set:
    out = set()
    for raw in field.split(","):
        part = raw.upper()
        for n, v in names.items():
            part = part.replace(n, str(v))                     # 이름 → 숫자 치환 후 L/W/# 검사 (WED·JUL 오탐 방지)
        if re.search(r"[LW#]", part):
            raise CronUnsupported("미지원 cron 문법: %s" % raw)
        step = 1
        if "/" in part:
            part, s = part.split("/", 1)
            step = _val(s, {})
            if step <= 0:
                raise CronUnsupported("step 0: %s" % raw)
        if part in ("*", "?"):
            a, b = lo, hi
        elif "-" in part:
            a_s, b_s = part.split("-", 1)
            a, b = _val(a_s, names), _val(b_s, names)
        else:
            a = _val(part, names)
            b = hi if step > 1 else a
        if a < lo or b > hi or a > b:
            raise CronUnsupported("범위 밖: %s" % raw)
        for v in range(a, b + 1, step):
            out.add(0 if (hi == 7 and v == 7) else v)        # 요일 7 == SUN(0)
    return out


def _val(tok: str, names: dict) -> int:
    t = tok.strip().upper()
    if t in names:
        return names[t]
    if not t.isdigit():
        raise CronUnsupported("미지원 cron 토큰: %s" % tok)
    return int(t)


def parse(cron6: str, dialect: str = "spring"):
    """반환 (sets[6], years|None). dialect quartz: 7번째 연도 필드 허용, 숫자 요일 1..7 = SUN..SAT 를 0..6 으로 변환."""
    fields = cron6.split()
    years = None
    if dialect == "quartz" and len(fields) == 7:
        years = _expand(fields[6], 1970, 2099, {})
        fields = fields[:6]
    if len(fields) != 6:
        raise CronUnsupported("6필드 cron 이 아님: %r" % cron6)
    sets = []
    for i, f in enumerate(fields):
        lo, hi = _RANGES[i]
        names = _MON if i == 4 else _DOW if i == 5 else {}
        s = _expand(f, lo, hi, names)
        if i == 5 and dialect == "quartz" and not re.search(r"[A-Za-z]", f):
            s = {(d - 1) % 7 for d in s}                       # Quartz 숫자 요일 1=SUN → 0
        sets.append(s)
    return sets, years


def next_fire(cron6: str, now: datetime, zone: str = "UTC", dialect: str = "spring") -> datetime:
    """now 이후(strictly after) 첫 발화 시각(UTC aware). 1년 안에 없으면 None."""
    (sec, minute, hour, dom, mon, dow), years = parse(cron6, dialect)
    tz = ZoneInfo(zone or "UTC")
    t = (now.astimezone(tz) + timedelta(seconds=1)).replace(microsecond=0)
    end = t + timedelta(days=366)
    while t < end:
        if years is not None and t.year not in years:
            t = t.replace(month=1, day=1, hour=0, minute=0, second=0).replace(year=t.year + 1); continue
        if t.month not in mon:
            t = (t.replace(day=1, hour=0, minute=0, second=0) + timedelta(days=32)).replace(day=1); continue
        if t.day not in dom or ((t.weekday() + 1) % 7) not in dow:      # Python weekday Mon=0 → cron Sun=0
            t = (t + timedelta(days=1)).replace(hour=0, minute=0, second=0); continue
        if t.hour not in hour:
            t = (t + timedelta(hours=1)).replace(minute=0, second=0); continue
        if t.minute not in minute:
            t = (t + timedelta(minutes=1)).replace(second=0); continue
        if t.second not in sec:
            t = t + timedelta(seconds=1); continue
        return t.astimezone(ZoneInfo("UTC"))
    return None


def fires_within(cron6: str, now: datetime, window_seconds: int, zone: str = "UTC", dialect: str = "spring") -> bool:
    """관측 창 안에 발화하는가. 미지원 문법은 보수적으로 True."""
    try:
        nf = next_fire(cron6, now, zone, dialect)
    except CronUnsupported:
        return True
    return nf is not None and (nf - now.astimezone(ZoneInfo("UTC"))).total_seconds() <= window_seconds
```

- [ ] **Step 3: `cron_eval` 통과 확인** — `python3 skills/common_lib/selftest.py` → 신규 13건 green.

- [ ] **Step 4: `inspect-batch` selftest(red)** — `skills/inspect-batch/selftest.py`에 소스 스니펫 기반 체크를 추가한다. 기존 selftest의 `_job(...)` 헬퍼(임시 디렉터리에 Java 소스를 쓰고 `detect.analyze_job`을 부르는 패턴)를 본떠 `_sched(java_files: dict, name, **kw)`와 `_quartz(java_files, job_key, **kw)` 헬퍼를 두고(`ib_detect_sched` 모듈을 `cli.py`와 같은 `importlib` 방식으로 로드), 다음을 추가한다(각 체크 이름은 `REQ-1xx<letter>: …`):

```python
SCHED_SRC = {
 "com/example/s/SettleScheduler.java": '''package com.example.s;
import org.springframework.scheduling.annotation.Scheduled; import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Transactional; import net.javacrumbs.shedlock.spring.annotation.SchedulerLock;
import org.springframework.jdbc.core.JdbcTemplate;
@Component public class SettleScheduler {
  private final JdbcTemplate jdbc; public SettleScheduler(JdbcTemplate j){jdbc=j;}
  @Scheduled(cron = "${app.settle.cron}") @SchedulerLock(name = "settleDaily", lockAtMostFor = "PT10M") @Transactional
  public void settleDaily() { jdbc.update("INSERT INTO SETTLEMENT(order_id) SELECT order_id FROM ORDERS WHERE status = 'PENDING'"); jdbc.update("UPDATE ORDERS SET status = 'DONE' WHERE status = 'PENDING'"); }
}''',
 "com/example/s/Cleanup.java": '''package com.example.s;
import org.springframework.scheduling.annotation.Scheduled; import org.springframework.stereotype.Component; import org.springframework.jdbc.core.JdbcTemplate;
@Component public class Cleanup { private final JdbcTemplate jdbc; public Cleanup(JdbcTemplate j){jdbc=j;}
  static final String CRON_DAILY = "0 0 3 * * *";
  @Scheduled(cron = CRON_DAILY) public void purge() { jdbc.update("DELETE FROM ORDERS WHERE status = 'EXPIRED'"); }
  @Scheduled(fixedDelay = 5000) void tick() { jdbc.update("UPDATE HEARTBEAT SET ts = NOW()"); }
}''',
 "com/example/s/Mailer.java": '''package com.example.s;
import org.springframework.scheduling.annotation.*; import org.springframework.stereotype.Component;
@Component public class Mailer { @Scheduled(cron = "${app.report.cron}", zone = "${app.zone}") @Async public void sendAsync() {} }''',
 "com/example/s/App.java": '''package com.example.s;
import org.springframework.boot.autoconfigure.SpringBootApplication; import org.springframework.scheduling.annotation.EnableScheduling;
import net.javacrumbs.shedlock.spring.annotation.EnableSchedulerLock;
@SpringBootApplication @EnableScheduling @EnableSchedulerLock(defaultLockAtMostFor = "PT10M") public class App {}''',
 "com/example/s/LockCfg.java": '''package com.example.s;
import org.springframework.context.annotation.*; import javax.sql.DataSource; import net.javacrumbs.shedlock.core.LockProvider; import net.javacrumbs.shedlock.provider.jdbctemplate.JdbcTemplateLockProvider;
@Configuration public class LockCfg { @Bean LockProvider lockProvider(DataSource ds) { return new JdbcTemplateLockProvider(ds); } }''',
}
QUARTZ_SRC = {
 "com/example/q/NightlyJob.java": '''package com.example.q;
import org.quartz.JobExecutionContext; import org.springframework.scheduling.quartz.QuartzJobBean; import org.springframework.jdbc.core.JdbcTemplate; import org.springframework.beans.factory.annotation.Autowired;
public class NightlyJob extends QuartzJobBean { @Autowired JdbcTemplate jdbc; @Override protected void executeInternal(JobExecutionContext c) { jdbc.update("INSERT INTO REPORT(kind) VALUES ('nightly')"); } }''',
 "com/example/q/QuartzCfg.java": '''package com.example.q;
import org.quartz.*; import org.springframework.context.annotation.*; import org.springframework.beans.factory.annotation.Value;
@Configuration public class QuartzCfg {
  @Bean JobDetail nightlyDetail() { return JobBuilder.newJob(NightlyJob.class).withIdentity("nightly", "settle").storeDurably().build(); }
  @Bean Trigger nightlyTrigger(JobDetail nightlyDetail, @Value("${app.quartz.cron}") String cron) { return TriggerBuilder.newTrigger().forJob(nightlyDetail).withIdentity("nightlyTrigger", "settle").withSchedule(CronScheduleBuilder.cronSchedule(cron)).build(); }
}''',
}
APP_YML = "spring:\n  datasource:\n    url: jdbc:mysql://localhost:3306/settledb\n  quartz:\n    job-store-type: jdbc\n    properties:\n      org.quartz.jobStore.tablePrefix: QRTZ_\napp:\n  settle:\n    cron: '0 0 2 * * *'\n"
s = _sched({**SCHED_SRC, **QUARTZ_SRC}, "com.example.s.SettleScheduler#settleDaily", app_yml=APP_YML)
check("REQ-101a: scheduled_method 등재", s["kind"], "scheduled_method")
check("REQ-101c: async/transactional", (s["start_method"]["async"], s["start_method"]["transactional"]), (False, True))
check("REQ-102a: externalized property", (s["trigger"]["kind"], s["trigger"]["property"], s["trigger"]["default"]), ("scheduled.externalized", "app.settle.cron", None))
check("REQ-103a: shedlock", (s["shedlock"]["name"], s["shedlock"]["lock_at_most_for"], s["shedlock"]["provider"], s["shedlock"]["using_db_time"], s["shedlock"]["datasource"]), ("settleDaily", "PT10M", "JdbcTemplateLockProvider", False, "primary"))
check("REQ-110a: shared_scan + tables", (s["parallel_safety"]["verdict"], sorted(t["name"] for t in s["parallel_safety"]["tables"])), ("shared_scan", ["ORDERS", "SETTLEMENT"]))
check("REQ-108a: coexisting 4건(스케줄 3 + quartz 1)", sorted(c["name"] for c in s["coexisting"]), ["com.example.s.Cleanup#purge", "com.example.s.Cleanup#tick", "com.example.s.Mailer#sendAsync", "settle.nightly"])
check("REQ-108b: 창 안 하드코딩 fixedDelay 동거 → property_path unsupported", s["trigger"]["property_path"], "unsupported")
check("REQ-105a: 프로브 파일 없음 → unknown + 경고", (s["injection"]["supported"], any("probe" in w for w in s["warnings"])), ("unknown", True))
check("REQ-163g: unknown → paths 에 inject 없음", s["trigger"]["paths"], [])      # property 도 unsupported(108b) 라 빈 목록
c = _sched(SCHED_SRC, "com.example.s.Cleanup#purge", app_yml=APP_YML)
check("REQ-102c: 상수 해석", (c["trigger"]["kind"], c["trigger"]["value"]), ("scheduled.hardcoded", "0 0 3 * * *"))
check("REQ-108c: 하루 1회 하드코딩 동거(tick 제외 시) 정적 허용", _sched({k: v for k, v in SCHED_SRC.items() if k != "com/example/s/Cleanup.java"} | {"com/example/s/Cleanup.java": SCHED_SRC["com/example/s/Cleanup.java"].replace('@Scheduled(fixedDelay = 5000) void tick() { jdbc.update("UPDATE HEARTBEAT SET ts = NOW()"); }', '')}, "com.example.s.SettleScheduler#settleDaily", app_yml=APP_YML)["trigger"]["property_path"], "supported")
m = _sched(SCHED_SRC, "com.example.s.Mailer#sendAsync", app_yml=APP_YML)
check("REQ-101c: @Async", m["start_method"]["async"], True)
check("REQ-102e: zone 외부화", m["trigger"]["zone_property"], "app.zone")
check("REQ-110b: DB 미사용 → unknown", m["parallel_safety"]["verdict"], "unknown")
q = _quartz({**SCHED_SRC, **QUARTZ_SRC}, "settle.nightly", app_yml=APP_YML)
check("REQ-104a: quartz.jdbc", (q["trigger"]["kind"], q["quartz"]["trigger_key"], q["quartz"]["cron_property"], q["quartz"]["table_prefix"], q["file_stem"], q["pascal_name"]), ("quartz.jdbc", "settle.nightlyTrigger", "app.quartz.cron", "QRTZ_", "settle-nightly", "SettleNightly"))
check("REQ-104a: start_method executeInternal", q["start_method"]["method"], "executeInternal")
# 프로브 파일이 있을 때
s2 = _sched(SCHED_SRC, "com.example.s.SettleScheduler#settleDaily", app_yml=APP_YML, probe={"injection_ok": True, "loader_path": "/bbtg,BOOT-INF/classes,BOOT-INF/lib", "launcher_class": "org.springframework.boot.loader.launch.PropertiesLauncher"})
check("REQ-105b: 프로브 true", (s2["injection"]["supported"], s2["injection"]["launcher_class"]), (True, "org.springframework.boot.loader.launch.PropertiesLauncher"))
check("REQ-163e: supported → inject+property (tick 없는 소스)", _sched({k: v for k, v in SCHED_SRC.items() if k != "com/example/s/Cleanup.java"}, "com.example.s.SettleScheduler#settleDaily", app_yml=APP_YML, probe={"injection_ok": True})["trigger"]["paths"], ["inject", "property"])
check("REQ-164a: overrides", set(_sched({k: v for k, v in SCHED_SRC.items() if k != "com/example/s/Cleanup.java"} | QUARTZ_SRC, "com.example.s.SettleScheduler#settleDaily", app_yml=APP_YML, probe={"injection_ok": True})["trigger"]["overrides"]) >= {"--app.settle.cron=${FIRE_CRON}", "--spring.batch.job.enabled=false", "--app.report.cron=-", "--spring.quartz.auto-startup=false"}, True)
check("REQ-111a: --prefer-property", _sched(SCHED_SRC, "com.example.s.SettleScheduler#settleDaily", app_yml=APP_YML, prefer_property=True)["trigger"]["prefer"], "property")
check("REQ-106c: postgresql → lock", _sched(SCHED_SRC, "com.example.s.SettleScheduler#settleDaily", app_yml=APP_YML.replace("mysql://localhost:3306", "postgresql://localhost:5432"))["isolation"]["mode"], "lock")
check("REQ-106d: --isolation lock", _sched(SCHED_SRC, "com.example.s.SettleScheduler#settleDaily", app_yml=APP_YML, isolation="lock")["isolation"]["mode"], "lock")
```

추가로 REQ-102b, 104b/c/d, 106a/b, 108d/e, 109b/c, 110c, 113a~d, 163a~d/f/h, 164b~d 각각 1건씩 같은 패턴으로 추가한다(소스 스니펫은 해당 조건만 바꾼 변형). Review Focus 1·5는 명시한다:

```python
# Review Focus 1 / REQ-102d·108b: @Schedules 로 외부화 + 창 안 하드코딩이 같은 메서드에 공존
_DUAL = {**SCHED_SRC, "com/example/s/Dual.java": '''package com.example.s;
import org.springframework.scheduling.annotation.*; import org.springframework.stereotype.Component; import org.springframework.jdbc.core.JdbcTemplate;
@Component public class Dual { private final JdbcTemplate jdbc; public Dual(JdbcTemplate j){jdbc=j;}
  @Schedules({@Scheduled(cron = "${app.dual.cron}"), @Scheduled(fixedDelay = 5000)}) public void both() { jdbc.update("UPDATE ORDERS SET status = 'X'"); } }'''}
d = _sched(_DUAL, "com.example.s.Dual#both", app_yml=APP_YML, probe={"injection_ok": True})
check("REQ-102d: @Schedules 대표 + alternatives", (d["trigger"]["kind"], len(d["trigger"]["alternatives"])), ("scheduled.externalized", 1))
check("REQ-108b: 자기 alternatives 의 창 안 하드코딩도 property_path unsupported", (d["trigger"]["property_path"], d["trigger"]["paths"]), ("unsupported", ["inject"]))
# Review Focus 5 / REQ-104e: Trigger 빈 없는 durable Job
_Q_NOTRIG = {**SCHED_SRC, "com/example/q/OrphanJob.java": QUARTZ_SRC["com/example/q/NightlyJob.java"].replace("NightlyJob", "OrphanJob"),
             "com/example/q/QuartzCfg.java": '''package com.example.q;
import org.quartz.*; import org.springframework.context.annotation.*;
@Configuration public class QuartzCfg { @Bean JobDetail orphanDetail() { return JobBuilder.newJob(OrphanJob.class).withIdentity("orphan", "settle").storeDurably().build(); } }'''}
q2 = _quartz(_Q_NOTRIG, "settle.orphan", app_yml=APP_YML, probe={"injection_ok": True})
check("REQ-104e: 트리거 빈 없는 durable Job → trigger_key None, paths [inject]", (q2["quartz"]["trigger_key"], q2["trigger"]["paths"]), (None, ["inject"]))
```

`coexisting[]` 항목에는 `cron_dialect`(`spring`|`quartz`)를 기록하고, Quartz 트리거의 하드코딩 cron(`0 0 4 * * ?`)은 `quartz` 방언으로 `fires_within(..., dialect="quartz")`를 호출한다.

- [ ] **Step 5: `detect_sched.py` 구현** — 핵심 구조:

```python
#!/usr/bin/env python3
"""@Scheduled / ShedLock / Quartz 진입점 탐지 (spec §4.1). detect.py 의 소스·테이블 헬퍼를 재사용한다."""
from __future__ import annotations
import importlib.util, json, re, sys
from pathlib import Path
from common_lib.entry_point import EntryPoint
from common_lib import cron_eval

OBS_WINDOW_SECONDS = 10 + 600 + 30
_detect = sys.modules.get("ib_detect")        # cli.py 가 먼저 로드한다; 단독 import 시 아래에서 로드
if _detect is None:
    spec = importlib.util.spec_from_file_location("ib_detect", Path(__file__).with_name("detect.py")); _detect = importlib.util.module_from_spec(spec); sys.modules["ib_detect"] = _detect; spec.loader.exec_module(_detect)

_SCHED = re.compile(r'@Scheduled\s*\(([^)]*)\)', re.S)
_SCHEDULES = re.compile(r'@Schedules\s*\(\s*\{(.*?)\}\s*\)', re.S)
_ATTR = re.compile(r'(\w+)\s*=\s*("(?:[^"\\]|\\.)*"|[\w.]+)')
_PLACEHOLDER = re.compile(r'^\$\{([^}:]+)(?::(.*))?\}$')
_LOCK = re.compile(r'@SchedulerLock\s*\(([^)]*)\)', re.S)
_JOB_DETAIL = re.compile(r'JobBuilder\.newJob\(\s*([\w.]+)\.class\s*\)[^;]*?withIdentity\(\s*"([^"]+)"(?:\s*,\s*"([^"]+)")?', re.S)
_TRIGGER = re.compile(r'TriggerBuilder\.newTrigger\(\)[^;]*?forJob\(\s*(\w+)\s*\)[^;]*?withIdentity\(\s*"([^"]+)"(?:\s*,\s*"([^"]+)")?[^;]*?cronSchedule\(\s*([^)]+?)\s*\)', re.S)
_VALUE_PARAM = re.compile(r'@Value\s*\(\s*"\$\{([^}:]+)[^"]*"\s*\)\s*String\s+(\w+)')

def _attr_value(raw: str, jc_source: str):
    """리터럴 → 문자열, 상수 참조 → 같은 클래스 static final String 1단계 해석, 실패 → ("unknown", True)."""
    if raw.startswith('"'):
        return raw[1:-1], False
    m = re.search(r'static\s+final\s+String\s+%s\s*=\s*"([^"]*)"' % re.escape(raw.split(".")[-1]), jc_source)
    return (m.group(1), False) if m else ("unknown", True)

def _classify(attrs: dict, jc_source: str) -> dict:
    """attrs: {cron|fixedDelay|fixedDelayString|fixedRate|fixedRateString|initialDelay|initialDelayString|zone|scheduler: raw}."""
    for attr in ("cron", "fixedDelayString", "fixedRateString", "fixedDelay", "fixedRate"):
        if attr in attrs:
            value, unresolved = _attr_value(attrs[attr], jc_source)
            ph = _PLACEHOLDER.match(value) if not unresolved else None
            kind = "scheduled.externalized" if ph else "scheduled.hardcoded"
            return {"kind": kind, "attribute": attr.replace("String", ""), "value": value, "property": ph.group(1) if ph else None,
                    "default": ph.group(2) if ph and ph.group(2) is not None else None}
    return {"kind": "scheduled.hardcoded", "attribute": None, "value": "unknown", "property": None, "default": None}
```

이어서 `scan_scheduled(src_root, parser)`(모든 클래스의 메서드 어노테이션에서 `@Scheduled`/`@Schedules` 발견 → `{"kind":"scheduled_method","name":FQN#method,"trigger_kind":…,"source_file":…}`; Quartz는 `JobDetail` 빈 → `{"kind":"quartz_job","name":"<group>.<name>", …}`), `analyze_scheduled(...)`:

1. 대상 클래스·메서드 찾기(`_detect._all_classes`, `_detect._fqn`); 없으면 `_detect.JobNotFound`.
2. `trigger` 분류 + `initialDelay` 결정표(REQ-113: `extra_await_seconds`, `property_path`) + `zone`/`zone_property` + `alternatives`(`@Schedules` 나머지).
3. `start_method{class, method, signature, async(@Async 메서드 또는 클래스), transactional}`.
4. `shedlock`: 메서드 `@SchedulerLock` 속성 + 저장소 전체에서 `LockProvider` 빈 생성식(`new JdbcTemplateLockProvider(` → provider, `.usingDbTime()` 포함 여부, 인자 변수의 타입이 `DataSource`/`JdbcTemplate`이고 `@Qualifier`가 없으면 `datasource="primary"` 아니면 `"separate"`).
5. `parallel_safety`: `_detect._source_tables(method_body_and_class_source, src_root)` + 1단계 호출 트리(같은 패키지 트리에서 메서드 본문의 `field.method(` 호출을 `_resolve_type`으로 따라가 그 메서드 본문의 테이블도 합산) → tables(`access` = SQL verb로 read/insert/read_write) → verdict `shared_scan`(tables ≥ 1) / `unknown`(0).
6. `coexisting[]`: 저장소의 다른 `scheduled_method`(trigger 분류 포함)·`quartz_job`(cron) + `JobBuilder` 사용(Spring Batch Job 존재) + 가드 없는 Runner(`_detect._unguarded_runner_warnings`).
7. `injection`: 프로브 파일(`root/.bbtg/artifacts/test-env/scheduled-startup.json`) → `supported`(`injection_ok` 또는 `"unknown"`), `loader_path`, `launcher_class`; `hint` = 빌드 텍스트에 `spring-boot-maven-plugin`→`boot-maven-plugin`, `org.springframework.boot` Gradle 플러그인→`boot-gradle`, `maven-shade-plugin`/`shadowJar`→`shade`, 없으면 `none`; `boot_version` = `_detect._batch_version`과 같은 방식으로 `spring-boot-starter-parent` 버전.
8. `isolation`: `prepare-test-env` 산출물(`root/.bbtg/artifacts/test-env/<project>.json` — `scheduled-startup.json`을 제외한 유일한 `*.json`; 여러 개면 경고 후 자체 탐지)이 있으면 `isolation.db_per_test.ddl_files`와 `isolation.db_per_test.{supported,reason,ddl_strategy}`·`quartz.datasource`·`shedlock.datasource`를 읽고, 없으면 자체 판정(DB URL이 `postgresql` → `supported=false, reason="postgresql db_per_test 미지원"`; `@QuartzDataSource` 또는 둘 이상의 `DataSource` 빈 → `separate`). `mode` = `isolation` 인자 > `supported`에 따른 기본(`db_per_test`/`lock`); `supported=false`인데 `db-per-test` 강제면 경고 "격리 미보장 강제".
9. `paths`/`property_path`/`prefer`(REQ-163·111): `property_path = "unsupported"` 조건 = (hardcoded) or (fixedDelay/fixedRate delay 하드코딩) or (`initialDelay` 리터럴 > 30s) or (동거 하드코딩 작업 중 `fires_within(cron, now, OBS_WINDOW_SECONDS, zone, dialect)`가 True이거나 `fixedDelay/fixedRate ≤ OBS_WINDOW_SECONDS*1000` 또는 `initialDelay` 0인 것이 있음 — **단 하루 1회 cron은 `fires_within`로 판정하지 않고 허용**(런타임 가드로 넘김): 구현은 "분 필드와 시 필드가 모두 고정값(와일드카드·`/`·`,`·`-` 없음)이면 하루 ≤ 1회로 보고 허용, 아니면 창 안 발화 가능으로 `unsupported`"). `paths`: `supported is True` → `["inject"]` + (`externalized` and `property_path == "supported"` → `"property"`); `supported is False` → externalized면 `["property"]`(property_path supported일 때), hardcoded면 `[]` + `unsupported_reason` + 외부화 가이드 경고(`@Scheduled(cron = "${app.<name>.cron:<value>}")` 형태로 — `<name>`은 메서드명 kebab); `"unknown"` → inject 제외 + 경고 "probe 필요".
10. `overrides[]`(REQ-164): 대상 — `cron` 외부화 → `--<property>=${FIRE_CRON}`; `fixedDelay/Rate` 외부화 → `--<delayProp>=PT1H` + (`initialDelayString` 외부화면 `--<initProp>=${FIRE_INITIAL_DELAY}`); `zone_property` → `--<zone_property>=UTC`. 동거 무력화 — 항상 `--spring.batch.job.enabled=false`; 다른 scheduled externalized cron → `--<prop>=-`, fixedDelay/Rate → `--<prop>=PT24H`(+ initialDelay 외부화 `PT24H`); Quartz: 대상이 Quartz가 아니면 `--spring.quartz.auto-startup=false`, Quartz면 다른 Quartz cron_property에 `--<prop>=0 0 0 1 1 ? 2099`.
11. `warnings`: `@EnableScheduling` 부재, `scheduler` 속성, Runner, 비-Spring `@Async` 실행기(`@Async("q")`의 빈 타입이 `ThreadPoolTaskExecutor`/`ThreadPoolTaskScheduler`가 아니면), Quartz `isClustered`.
12. `file_stem` = kebab(`ClassSimple` + `-` + method)(`SettleScheduler#settleDaily` → `settle-scheduler-settle-daily`), `pascal_name` = `ClassSimple + Method(첫 글자 대문자)`.

`analyze_quartz(job_key, …)`: `_JOB_DETAIL`/`_TRIGGER` 매칭(트리거의 `forJob(<bean>)`이 JobDetail 빈 메서드명과 일치), `cron` 인자가 `@Value("${…}") String cron` 파라미터면 `cron_property`, 리터럴 `"…"`이면 하드코딩, `job_class_kind`(`extends QuartzJobBean` → `executeInternal`, `implements Job` → `execute`), `job-store-type`(`spring.quartz.job-store-type`, 기본 `memory`), `table_prefix`(기본 `QRTZ_`), `clustered`, `datasource`(`@QuartzDataSource` 또는 `SchedulerFactoryBeanCustomizer`에 `setDataSource` → `separate`), `trigger.kind` = `quartz.jdbc|quartz.ram`, `paths`(inject + property(cron 외부화) + jdbc_nudge(jdbc)), `overrides`(Quartz 대상용), 테이블은 `execute*` 본문의 `_source_tables`, `file_stem = "<group>-<name>"` kebab, `pascal_name = Group + Name`.

- [ ] **Step 6: `cli.py`·`detect.py`·`render.py` 수정**

```python
# cli.py — 상호배타 그룹에 추가
    g.add_argument("--scheduled", help="@Scheduled 진입점 FQN#method")
    g.add_argument("--quartz", help="Quartz Job key group.name")
    ap.add_argument("--prefer-property", action="store_true", help="externalized 진입점의 주입 경로 테스트를 생성하지 않는다")
    ap.add_argument("--isolation", choices=["db-per-test", "lock"], help="병렬 격리 모드 강제 (기본: 판정값)")
    ...
    if a.list:
        eps = detect.scan_entry_points(src_root, parser) + detect_sched.scan_scheduled(src_root, parser)
        kinds = {k: sum(1 for e in eps if e["kind"] == k) for k in ("batch_job", "runner", "scheduled_method", "quartz_job")}
        result = {"entry_points": eps, "kinds": kinds, "warnings": list(detect.LAST_WARNINGS) + list(detect_sched.LAST_WARNINGS)}
        ...(진입점 0건 → 기존 메시지에 "@Scheduled/Quartz 포함" 추가, exit 2)
    elif a.scheduled or a.quartz:
        fn = detect_sched.analyze_scheduled if a.scheduled else detect_sched.analyze_quartz
        job = fn(a.scheduled or a.quartz, src_root, parser, build, root, prefer_property=a.prefer_property, isolation=a.isolation)
```

Fast-path(이전 override 보존)와 `--external-calls` 병합은 스케줄 진입점에도 그대로 적용. `render.to_markdown`은 `kind`가 스케줄/Quartz면 `## 트리거`(kind·속성·값·property·paths·overrides 표), `## 격리`(mode·components·ddl_strategy), `## 동거 작업`(coexisting 표), `## 경고` 섹션을 낸다.

- [ ] **Step 7: 통과 확인** — `python3 skills/inspect-batch/selftest.py` → 기존 88 + 신규(≥ 45) 전부 green; `python3 tests/run_tests.py` → 하네스 #1~#5 green(총 45/50; #6~#10은 Task 4·5·6 뒤).

- [ ] **Step 8: SKILL.md** — `skills/inspect-batch/SKILL.md`에 `--scheduled`/`--quartz`/`--prefer-property`/`--isolation` 사용법, 스케줄 JSON 필드 표, `--list` kinds, 한계(프로그램적 등록 작업 미탐지, DB 전용 Quartz 트리거, `scheduler` 속성).

- [ ] **Step 9: 커밋**

```bash
git add skills/common_lib/cron_eval.py skills/common_lib/selftest.py skills/inspect-batch tests/run_tests.py
git commit -m "feat(inspect-batch): @Scheduled/ShedLock/Quartz 진입점 탐지, trigger·injection·isolation·coexisting·overrides 판정, cron_eval (REQ-101~113, 163, 164)"
```

---

### Task 4: `prepare-test-env` 확장 — 스케줄 필드·compose 2서비스·DDL 산출

**REQ-IDs:** REQ-107a·b, 119a·b, 135, 145

**Files:**
- Modify: `skills/prepare-test-env/cli.py`(`detect_scheduling()`, `detect_datasources()`, `compute_ddl_strategy()`, `scheduled_launcher_class()`, `render_compose_scheduled()`, `write_sched_ddl()`), `skills/prepare-test-env/selftest.py`, `skills/prepare-test-env/SKILL.md`
- Test: `python3 skills/prepare-test-env/selftest.py`, 하네스 #6

**Interfaces:**
- Consumes: 1차 `detect_batch`, `DB_MATRIX`, `_has(dep)`, `_config_get(key)`, `detect_java_version()`, `inspect-batch` `detect_sched.scan_scheduled`(진입점 수).
- Produces: `analyze()["scheduling"] = {"enabled": bool, "entry_points": n}`, `analyze()["quartz"] = {"present", "job_store_type", "table_prefix", "clustered", "datasource", "ddl_resource": "org/quartz/impl/jdbcjobstore/tables_<db>.sql"}`, `analyze()["shedlock"] = {"present", "provider", "using_db_time", "datasource"}`, `analyze()["datasources"] = [{"bean": name, "qualifier": …}]`, `analyze()["isolation"] = {"db_per_test": {"supported", "reason", "create_sql": "CREATE DATABASE `{name}`", "grant_sql": "GRANT ALL ON `{name}`.* TO '{user}'@'%'", "ddl_strategy": "files|app_migration", "ddl_files": [...]}}`, `analyze()["scheduled"] = {"launcher_class", "loader_path": "/bbtg,BOOT-INF/classes,BOOT-INF/lib", "compose_services": ["scheduled", "scheduled-inject"]}`; `docker_compose.services`에 두 서비스 추가; 레시피 문자열 `recipes.compose_scheduled`(spec §4.5 YAML, `db.command`에 `--default-time-zone=+00:00`); `--write-ddl <dir>` 옵션이 `02-shedlock.sql`과 (jdbc) `03-quartz-<db>.sql`을 쓴다(quartz jar를 `~/.m2/repository/org/quartz-scheduler/quartz/*/quartz-*.jar`와 `~/.gradle/caches/**/quartz-*.jar`에서 찾아 `zipfile`로 추출; 없으면 경고 + 추출 명령 안내).

- [ ] **Step 1: selftest(red)** — `skills/prepare-test-env/selftest.py`의 기존 `check` 헬퍼로:

```python
# REQ-107a: ddl_strategy
check("REQ-107a: flyway → app_migration", pte.compute_ddl_strategy({"flyway-core": True}, {}), "app_migration")
check("REQ-107a: liquibase → app_migration", pte.compute_ddl_strategy({"liquibase-core": True}, {}), "app_migration")
check("REQ-107a: sql.init always → app_migration", pte.compute_ddl_strategy({}, {"spring.sql.init.mode": "always"}), "app_migration")
check("REQ-107a: quartz initialize-schema always → app_migration", pte.compute_ddl_strategy({}, {"spring.quartz.jdbc.initialize-schema": "always"}), "app_migration")
check("REQ-107a: 없음 → files", pte.compute_ddl_strategy({}, {}), "files")
check("REQ-107b: DataSourceInitializer 빈 → None(판정 불가)", pte.compute_ddl_strategy({}, {}, custom_init=True), None)
# REQ-119a: launcher_class
check("REQ-119a: Boot 3.2.5", pte.scheduled_launcher_class("3.2.5"), "org.springframework.boot.loader.launch.PropertiesLauncher")
check("REQ-119a: Boot 3.1.12", pte.scheduled_launcher_class("3.1.12"), "org.springframework.boot.loader.PropertiesLauncher")
# REQ-119b/135a/b: compose 레시피
rc = pte.render_compose_scheduled(db_type="mysql", launcher_class="org.springframework.boot.loader.launch.PropertiesLauncher", db_name="settledb", db_user="settle_user", db_password="settle_pass")
check("REQ-119b: scheduled-inject entrypoint", '-Dloader.path=/bbtg,BOOT-INF/classes,BOOT-INF/lib' in rc and 'org.springframework.boot.loader.launch.PropertiesLauncher' in rc, True)
check("REQ-119b: /bbtg 볼륨·profiles", './bbtg-override:/bbtg:ro' in rc and rc.count('profiles: [scheduled]') == 2, True)
check("REQ-135a: db default-time-zone", '--default-time-zone=+00:00' in rc, True)
check("REQ-135b: TZ UTC 두 서비스", rc.count('TZ: UTC') == 2, True)
# REQ-135c: shedlock DDL
ddl = pte.shedlock_ddl("mysql")
check("REQ-135c: shedlock 공식 DDL", all(x in ddl for x in ("lock_until TIMESTAMP(3)", "locked_at TIMESTAMP(3)", "locked_by VARCHAR(255)", "name VARCHAR(64)", "PRIMARY KEY")), True)
# REQ-145a/d: 스케줄 필드 (fixture 디렉터리 스냅샷으로 analyze)
env = pte.ProjectAnalyzer(FIXTURE_SCHED).analyze()      # tests/springboot-scheduled
check("REQ-145a: quartz", (env["quartz"]["job_store_type"], env["quartz"]["table_prefix"], env["quartz"]["clustered"], env["quartz"]["datasource"]), ("jdbc", "QRTZ_", False, "primary"))
check("REQ-145a: shedlock", (env["shedlock"]["present"], env["shedlock"]["provider"], env["shedlock"]["using_db_time"], env["shedlock"]["datasource"]), (True, "JdbcTemplateLockProvider", False, "primary"))
check("REQ-145a: isolation", (env["isolation"]["db_per_test"]["supported"], env["isolation"]["db_per_test"]["ddl_strategy"]), (True, "files"))
check("REQ-145a: launcher_class", env["scheduled"]["launcher_class"], "org.springframework.boot.loader.launch.PropertiesLauncher")
check("REQ-145d: postgresql → unsupported", pte.db_per_test_support("postgresql", components_primary=True), (False, "postgresql db_per_test 미지원 — lock 모드"))
check("REQ-145d: separate datasource → unsupported", pte.db_per_test_support("mysql", components_primary=False)[0], False)
check("REQ-106a 보조: mysql primary → supported", pte.db_per_test_support("mysql", components_primary=True), (True, None))
```

`pte`는 기존 selftest가 `cli.py`를 import한 별칭(1차 selftest 상단 확인). `FIXTURE_SCHED`는 `Path(__file__).resolve().parents[2] / "tests" / "springboot-scheduled"`.

- [ ] **Step 2: 구현** — `cli.py`에 모듈 수준 함수와 `ProjectAnalyzer` 메서드:

```python
def compute_ddl_strategy(deps: dict, props: dict, custom_init: bool = False):
    """앱이 스스로 스키마를 초기화하면 app_migration(테스트는 shedlock/QRTZ DDL 만), 아니면 files. 커스텀 초기화 코드만 있으면 None(판정 불가)."""
    if custom_init and not (deps.get("flyway-core") or deps.get("liquibase-core")):
        return None
    if deps.get("flyway-core") or deps.get("liquibase-core"):
        return "app_migration"
    if (props.get("spring.sql.init.mode") or "").lower() == "always" or (props.get("spring.quartz.jdbc.initialize-schema") or "").lower() == "always":
        return "app_migration"
    return "files"


def scheduled_launcher_class(boot_version: str) -> str:
    try:
        major, minor = (int(x) for x in boot_version.split(".")[:2])
    except (ValueError, AttributeError):
        major, minor = 3, 2
    return "org.springframework.boot.loader.launch.PropertiesLauncher" if (major, minor) >= (3, 2) else "org.springframework.boot.loader.PropertiesLauncher"


def db_per_test_support(db_type: str, components_primary: bool):
    if db_type not in ("mysql", "mariadb"):
        return False, "%s db_per_test 미지원 — lock 모드" % (db_type or "unknown")
    if not components_primary:
        return False, "Quartz/ShedLock/업무 코드 중 별도 DataSource 사용 — 스키마 URL 오버라이드가 미치지 않음"
    return True, None


SHEDLOCK_DDL = {
    "mysql": "CREATE TABLE IF NOT EXISTS shedlock(name VARCHAR(64) NOT NULL, lock_until TIMESTAMP(3) NOT NULL, locked_at TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3), locked_by VARCHAR(255) NOT NULL, PRIMARY KEY (name));\n",
}
SHEDLOCK_DDL["mariadb"] = SHEDLOCK_DDL["mysql"]


def shedlock_ddl(db_type: str) -> str:
    return SHEDLOCK_DDL.get(db_type, SHEDLOCK_DDL["mysql"])


def render_compose_scheduled(db_type, launcher_class, db_name, db_user, db_password) -> str:
    image = DB_MATRIX.get(db_type, DB_MATRIX["mysql"])["image"]
    if db_type == "mariadb":                                   # MariaDB 11: healthcheck.sh, 조합 이름 다름
        db_cmd = '["--character-set-server=utf8mb4", "--collation-server=utf8mb4_unicode_ci", "--max-connections=300", "--default-time-zone=+00:00"]'
        health = '{ test: ["CMD", "healthcheck.sh", "--connect", "--innodb_initialized"], interval: 3s, timeout: 3s, retries: 60 }'
    else:
        db_cmd = '["--character-set-server=utf8mb4", "--collation-server=utf8mb4_0900_ai_ci", "--max-connections=300", "--default-time-zone=+00:00"]'
        health = '{ test: ["CMD", "mysqladmin", "ping", "-h", "127.0.0.1", "-u%s", "-p%s"], interval: 3s, timeout: 3s, retries: 60 }' % (db_user, db_password)
    env = ("      TZ: UTC\n      SPRING_DATASOURCE_URL: jdbc:%s://db:3306/%s\n      SPRING_DATASOURCE_USERNAME: %s\n      SPRING_DATASOURCE_PASSWORD: %s\n      JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}\n" % (db_type, db_name, db_user, db_password))
    return (
        "services:\n  db:\n    image: %s\n    command: %s\n"
        "    environment: { MYSQL_ROOT_PASSWORD: root_pass, MYSQL_DATABASE: %s, MYSQL_USER: %s, MYSQL_PASSWORD: %s }\n    ports: [\"13307:3306\"]\n    volumes: [\"./init-db:/docker-entrypoint-initdb.d:ro\"]\n"
        "    healthcheck: %s\n"
        "  wiremock:\n    image: wiremock/wiremock:3.5.4\n    ports: [\"9091:8080\"]\n"
        "  scheduled:\n    build: { context: .., dockerfile: docker/Dockerfile }\n    profiles: [scheduled]\n    depends_on: { db: { condition: service_healthy } }\n    environment:\n%s"
        "    volumes: [\"./jacoco-agent:/jacoco\", \"./jacoco-output:/jacoco-output\"]\n    entrypoint: [\"java\", \"-jar\", \"/app/app.jar\"]\n"
        "  scheduled-inject:\n    build: { context: .., dockerfile: docker/Dockerfile }\n    profiles: [scheduled]\n    depends_on: { db: { condition: service_healthy } }\n    environment:\n%s"
        "    volumes: [\"./jacoco-agent:/jacoco\", \"./jacoco-output:/jacoco-output\", \"./bbtg-override:/bbtg:ro\"]\n"
        "    entrypoint: [\"java\", \"-cp\", \"/app/app.jar\", \"-Dloader.path=/bbtg,BOOT-INF/classes,BOOT-INF/lib\", \"%s\"]\n"
        % (image, db_cmd, db_name, db_user, db_password, health, env, env, launcher_class))
```

`ProjectAnalyzer.detect_scheduling(self, db)`: `@EnableScheduling` grep → `enabled`; `detect_sched.scan_scheduled`로 진입점 수; `detect_quartz()`: `_has("spring-boot-starter-quartz")`/`quartz` 의존성, `_config_get("spring.quartz.job-store-type")`(기본 `memory`), `spring.quartz.properties.org.quartz.jobStore.tablePrefix`(기본 `QRTZ_`), `isClustered`, `@QuartzDataSource`/`SchedulerFactoryBeanCustomizer`+`setDataSource` grep → `datasource`; `detect_shedlock()`: `shedlock-spring` 의존성, `new JdbcTemplateLockProvider(`/`usingDbTime()`/`@Qualifier` grep; `detect_datasources()`: `@Bean … DataSource` 메서드 목록; `isolation`: `db_per_test_support(db_type, all primary)` + `compute_ddl_strategy(deps, flat_props, custom_init=("DataSourceInitializer" in sources))` + `ddl_files`(`files` → `["docker/init-db/00-init-schema.sql", "docker/init-db/02-shedlock.sql"] + (jdbc → ["docker/init-db/03-quartz-<db>.sql"])`, `app_migration` → shedlock/quartz만). `analyze()` 반환에 `scheduling/quartz/shedlock/datasources/isolation/scheduled` 키와 `docker_compose.services`에 두 서비스, `recipes["compose_scheduled"]`를 추가(스케줄 진입점이 1개 이상일 때만). `--write-ddl <dir>`: `02-shedlock.sql`, `03-quartz-<db>.sql`(`quartz_jar_candidates(version)`가 빌드 파일/`mvn dependency:list`로 해석한 버전의 `quartz-<version>.jar`만 정확히 매칭 — `quartz-jobs` 제외; `zipfile.ZipFile(jar).read("org/quartz/impl/jdbcjobstore/tables_%s.sql" % ("mysql_innodb" if db_type == "mysql" else db_type))`).

- [ ] **Step 3: 통과 확인** — `python3 skills/prepare-test-env/selftest.py` → 34 + 20 = 54/54; 하네스 #6 green.

- [ ] **Step 4: SKILL.md** — 스케줄 필드 표, `--write-ddl`, compose 레시피 2서비스 설명, PostgreSQL은 lock 모드.

- [ ] **Step 5: 커밋**

```bash
git add skills/prepare-test-env
git commit -m "feat(prepare-test-env): 스케줄/Quartz/ShedLock 탐지, db_per_test 판정·DDL 전략, scheduled/scheduled-inject 레시피, shedlock·quartz DDL 산출 (REQ-107, 119, 135, 145)"
```

---

### Task 5: 기존 스킬 kind 분기 — `plan-tests`, `dependency-map`, `derive-test-data`, `scan-test-assets`

**REQ-IDs:** REQ-111b, 134a, 143, 144c, 146, 168a

**Files:**
- Modify: `skills/plan-tests/cli.py`(`--entry-kind` choices + `_scheduled_focal()` + `build_scheduled_plan()`), `skills/plan-tests/selftest.py`, `skills/plan-tests/SKILL.md`; `skills/dependency-map/cli.py`(choices + `build_scheduled_endpoints()`), `skills/dependency-map/selftest.py`; `skills/scan-test-assets/cli.py`(`build_entry_query` 확장), `selftest.py`; `skills/derive-test-data/cli.py`(`--entry` 파서), `selftest.py`
- Test: 각 selftest, 하네스 #7, #8

**Interfaces:**
- Consumes: Task 0 `load_batch_map`(role `scheduled`/`quartz`), Task 3 batch-map 스키마(`trigger.paths/prefer/property_path`, `shedlock`, `start_method`, `isolation.mode`, `coexisting`, `quartz`).
- Produces: `plan-tests` 케이스 dict에 추가 필드 `path: "inject"|"property"|"jdbc_nudge"`(스케줄 전용), `expected`에 `invoke_ok`/`db_assertions`/`lock_row_unchanged` 등 키; `dependency-map` 산출물 `.md`에 루트 `Class.method` + `[Table]` 라인(1차 Runner 경로와 동일 렌더); `scan-test-assets --entry "scheduled <FQN#method>" | "quartz <group.name>"`; `derive-test-data --entry "scheduled …"`.

- [ ] **Step 1: plan-tests selftest(red)** — `skills/plan-tests/selftest.py`(기존 `check`·`_run` 패턴, batch-map은 임시 JSON):

```python
_BM_S = {"kind": "scheduled_method", "name": "com.example.settle.schedule.SettleScheduler#settleDaily", "source_file": str(FIXTURE_SCHED / "src/main/java/com/example/settle/schedule/SettleScheduler.java"),
         "file_stem": "settle-scheduler-settle-daily", "pascal_name": "SettleSchedulerSettleDaily",
         "trigger": {"kind": "scheduled.externalized", "attribute": "cron", "property": "app.settle.cron", "prefer": "inject", "paths": ["inject", "property"], "property_path": "supported", "overrides": ["--app.settle.cron=${FIRE_CRON}"]},
         "start_method": {"class": "com.example.settle.schedule.SettleScheduler", "method": "settleDaily", "async": False, "transactional": True},
         "shedlock": {"name": "settleDaily", "using_db_time": False}, "isolation": {"mode": "db_per_test"},
         "parallel_safety": {"verdict": "shared_scan", "tables": [{"name": "ORDERS", "access": "read_write"}, {"name": "SETTLEMENT", "access": "insert"}]},
         "external_isolation": {"mode": "pending", "url_properties": []}, "coexisting": [], "input_axes": []}
plan = _plan_scheduled(_BM_S)                         # plan-tests --entry-kind scheduled --batch-map <tmp> 를 실행해 JSON 반환하는 헬퍼
ids = {tc["id"]: tc for tc in plan["test_cases"]}
check("REQ-143a: 기본 케이스 4종", {"happyPath_settleDaily_invoke", "happyPath_settleDaily_property", "noTarget_settleDaily", "lockHeld_settleDaily"} <= set(ids), True)
check("REQ-143a: lockHeld 는 inject 전용", ids["lockHeld_settleDaily"]["path"], "inject")
check("REQ-168a: lockHeld 선점 행 SQL (usingDbTime=false → UTC_TIMESTAMP)", "UTC_TIMESTAMP(3) + INTERVAL 10 MINUTE" in ids["lockHeld_settleDaily"]["condition"], True)
check("REQ-168a: usingDbTime=true → NOW(3)", "NOW(3) + INTERVAL 10 MINUTE" in _plan_scheduled({**_BM_S, "shedlock": {"name": "settleDaily", "using_db_time": True}})["test_cases_by_id"]["lockHeld_settleDaily"]["condition"], True)
check("REQ-111b: prefer=property → *_invoke 없음", any(i.endswith("_invoke") for i in _plan_scheduled({**_BM_S, "trigger": {**_BM_S["trigger"], "prefer": "property"}})["test_cases_by_id"]), False)
check("REQ-143e: paths=[] → 케이스 0 + unsupported note", (len(_plan_scheduled({**_BM_S, "trigger": {**_BM_S["trigger"], "paths": [], "unsupported_reason": "하드코딩 + 주입 불가"}})["test_cases"]), "unsupported" in _plan_scheduled({**_BM_S, "trigger": {**_BM_S["trigger"], "paths": [], "unsupported_reason": "x"}})["note"]), (0, True))
_BM_A = {**_BM_S, "name": "com.example.settle.schedule.ReportMailer#sendAsync", "file_stem": "report-mailer-send-async", "pascal_name": "ReportMailerSendAsync",
         "start_method": {"class": "com.example.settle.schedule.ReportMailer", "method": "sendAsync", "async": True, "transactional": False}, "shedlock": None,
         "parallel_safety": {"verdict": "shared_scan", "tables": [{"name": "REPORT", "access": "insert"}]}}
pa = _plan_scheduled(_BM_A)["test_cases_by_id"]
check("REQ-143b: asyncPath + awaitDb note", ("asyncPath_sendAsync" in pa, "awaitDb" in pa.get("asyncPath_sendAsync", {}).get("expected", {}).get("note", "")), (True, True))
_BM_R = {**_BM_S, "name": "com.example.settle.schedule.RateRefresher#refresh", "file_stem": "rate-refresher-refresh", "pascal_name": "RateRefresherRefresh",
         "start_method": {"class": "com.example.settle.schedule.RateRefresher", "method": "refresh", "async": False, "transactional": False}, "shedlock": None,
         "external_isolation": {"mode": "url_prefix", "url_properties": ["settlement.rate-url"], "externals": ["rate"]}}
pr = _plan_scheduled(_BM_R)["test_cases_by_id"]
check("REQ-143c: errorPath_<method>_<external>", ("errorPath_refresh_rate" in pr, pr.get("errorPath_refresh_rate", {}).get("path")), (True, "inject"))
_BM_Q = {"kind": "quartz_job", "name": "settle.nightly", "source_file": str(FIXTURE_SCHED / "src/main/java/com/example/settle/quartz/NightlyReportJob.java"), "file_stem": "settle-nightly", "pascal_name": "SettleNightly",
         "trigger": {"kind": "quartz.jdbc", "prefer": "inject", "paths": ["inject", "property", "jdbc_nudge"], "property_path": "supported", "overrides": ["--app.quartz.cron=${FIRE_CRON_QUARTZ}"]},
         "quartz": {"job_key": "settle.nightly", "trigger_key": "settle.nightlyTrigger", "cron_property": "app.quartz.cron", "table_prefix": "QRTZ_"},
         "start_method": {"class": "com.example.settle.quartz.NightlyReportJob", "method": "executeInternal", "async": False, "transactional": False}, "isolation": {"mode": "db_per_test"},
         "parallel_safety": {"verdict": "shared_scan", "tables": [{"name": "REPORT", "access": "insert"}]}, "external_isolation": {"mode": "pending"}, "coexisting": [], "input_axes": []}
pq = _plan_scheduled(_BM_Q)["test_cases_by_id"]
check("REQ-143d: quartz 3 케이스", {"quartzHappyPath_nightly_invoke", "quartzHappyPath_nightly_property", "quartzJdbcNudge_nightly"} <= set(pq), True)
check("REQ-134a: lock 모드 → TestSchema 미사용 note + 테이블 락 지시", "TestSchema" not in json.dumps(_plan_scheduled({**_BM_S, "isolation": {"mode": "lock"}})["test_cases"]) and "table:ORDERS READ_WRITE" in _plan_scheduled({**_BM_S, "isolation": {"mode": "lock"}})["note"], True)
```

(`_plan_scheduled`는 결과 JSON에 `test_cases_by_id`를 덧붙여 돌려주는 selftest 전용 헬퍼.)

- [ ] **Step 2: plan-tests 구현** — `--entry-kind` choices에 `"scheduled"` 추가; `main()`에서 `kind in ("scheduled_method", "quartz_job")`이면 `_emit_scheduled_plan(batch_map, args)`로 분기(1차 `_emit_framework_only_plan`과 같은 산출 형식: `generate_markdown` + JSON stdout + `key_params` 저장은 `parameters: []`):

```python
def build_scheduled_plan(bm: dict) -> tuple:
    """스케줄/Quartz 진입점 케이스 (spec §4.6). 반환 (test_cases, note)."""
    t = bm.get("trigger") or {}
    paths = list(t.get("paths") or [])
    if not paths:
        return [], "unsupported: %s — 테스트를 생성하지 않는다 (inspect-batch 경고 참조)" % (t.get("unsupported_reason") or "경로 없음")
    prefer = t.get("prefer") or "inject"
    iso = (bm.get("isolation") or {}).get("mode", "db_per_test")
    sm = bm.get("start_method") or {}
    method = sm.get("method") or "run"
    short = re.sub(r"\W+", "_", method).strip("_")
    is_quartz = bm.get("kind") == "quartz_job"
    tables = [x["name"] for x in (bm.get("parallel_safety") or {}).get("tables", [])]
    cases = []
    def add(cid, prefix, path, condition, expected):
        cases.append({"id": cid, "prefix": prefix, "path": path, "param": None, "condition": condition, "expected": expected, "source": "batch-map (scheduled)"})
    if is_quartz:
        name = bm["quartz"]["job_key"].split(".")[-1]
        if "inject" in paths and prefer != "property":
            add("quartzHappyPath_%s_invoke" % name, "happyPath", "inject", "대상 행 setup 후 InvokeLauncher(bbtg.quartz.trigger=%s)" % bm["quartz"]["job_key"], {"invoke_ok": True, "db_assertions": tables, "trigger_state_restored": True})
        if "property" in paths:
            add("quartzHappyPath_%s_property" % name, "happyPath", "property", "setup → ScheduledLauncher.start(${FIRE_CRON_QUARTZ}) → awaitDb", {"await_db": tables})
        if "jdbc_nudge" in paths:
            add("quartzJdbcNudge_%s" % name, "happyPath", "jdbc_nudge", "start → QuartzMeta.awaitTriggerRow → nudgeTrigger → awaitDb (Should, best-effort)", {"await_db": tables, "note": "5회 중 ≥4회 green 허용 — flake 율 기록"})
    else:
        if "inject" in paths and prefer != "property":
            add("happyPath_%s_invoke" % short, "happyPath", "inject", "대상 행 n건 setup 후 InvokeLauncher.launch(…#%s)" % method, {"invoke_ok": True, "db_assertions": tables})
        if "property" in paths:
            add("happyPath_%s_property" % short, "happyPath", "property", "setup → ScheduledLauncher.start(overrides) → awaitDb → 1회 처리 흔적", {"await_db": tables, "note": "exactly-once 는 주기 1회분 추가 대기 후 측정; 흔적 컬럼 없으면 note"})
        inj_or_prop = "inject" if ("inject" in paths and prefer != "property") else "property"
        add("noTarget_%s" % short, "happyPath", inj_or_prop, "대상 0행", {"invoke_ok": True, "db_unchanged": tables})
        if bm.get("shedlock") and "inject" in paths:
            udt = (bm.get("shedlock") or {}).get("using_db_time")
            lock_until = "NOW(3) + INTERVAL 10 MINUTE" if udt else "UTC_TIMESTAMP(3) + INTERVAL 10 MINUTE"
            add("lockHeld_%s" % short, "lockHeld", "inject",
                "INSERT INTO shedlock(name, lock_until, locked_at, locked_by) VALUES ('%s', %s, %s, 'other-node') 선점 후 InvokeLauncher" % (bm["shedlock"]["name"], lock_until, lock_until.replace(" + INTERVAL 10 MINUTE", "")),
                {"invoke_ok": True, "lock_row_unchanged": True, "db_unchanged": tables, "note": "ShedLock skip 은 예외가 아님 — DB 불변으로 판정 (주입 경로 전용)"})
        ei = bm.get("external_isolation") or {}
        for ext in ei.get("externals", []):
            add("errorPath_%s_%s" % (short, ext), "errorPath", inj_or_prop, "WireMock %s 5xx" % ext, {"invoke_error": True, "exception_fqn": "실측 후 확정", "db_unchanged": tables} if inj_or_prop == "inject" else {"db_unchanged": tables, "note": "프로퍼티 경로 역단언은 타임아웃 기반 — 한계"})
        if sm.get("async"):
            add("asyncPath_%s" % short, "happyPath", "inject", "@Async 대상 — 호출기 드레인 후 종료", {"invoke_ok": True, "async": True, "db_assertions": tables, "note": "awaitDb 필수(드레인 불가 실행기 대비)"})
    note = "isolation=%s" % iso + ("" if iso == "db_per_test" else " — TestSchema 미사용; 락: " + ", ".join("table:%s READ_WRITE" % x for x in tables) + ", batch:global READ")
    return cases, note
```

`_emit_scheduled_plan`은 `build_scheduled_plan` 결과를 1차 `_emit_framework_only_plan` 형식으로 저장·출력(`class` = `pascal_name`, `method` = start method, `note`, `summary`에 `lockHeld`/`asyncPath` prefix 집계 포함). `--entry-kind scheduled`에서 `_batch_focal`은 `start_method.class/method`로 소스를 찾아 기존 collect-key-params 호출을 생략한다(스케줄 메서드는 인자가 없다 — `parameters: []`).

- [ ] **Step 3: dependency-map** — `--entry-kind` choices에 `"scheduled"`; `kind in ("scheduled_method","quartz_job")`이면 `load_batch_map` → `start_methods[0]`에서 1차 Runner 경로(`build_batch_endpoints`의 runner 분기)와 같은 호출 트리 생성; 렌더 루트 라벨 `[Scheduled]`/`[Quartz]`. selftest(`REQ-144c`): fixture `settleDaily` batch-map(Task 3 산출물을 selftest가 직접 `inspect-batch`로 만들거나 `_BM_S` 임시 JSON) → 산출 `.md`에 `SettleScheduler.settleDaily`와 `[Table] ORDERS`·`[Table] SETTLEMENT`.

- [ ] **Step 4: scan-test-assets / derive-test-data** —

```python
# scan-test-assets build_entry_query
    kind, name = entry_arg.split(None, 1)
    if kind == "scheduled":          # "scheduled com.example.X#method"
        cls, method = name.rsplit("#", 1)
        simple = cls.rsplit(".", 1)[-1]
        pats = [re.compile(r"\b%s\b" % re.escape(simple + method[0].upper() + method[1:] + "ScheduledBlackBoxTest"))]   # 클래스명 경계 일치만 — 메서드명 단독은 오탐
    elif kind == "quartz":           # "quartz group.name"
        group, jname = name.split(".", 1)
        pats = [re.compile(r"\b%s%s%sQuartzBlackBoxTest\b" % (group[:1].upper(), group[1:], jname[:1].upper() + jname[1:]))]
    else:
        pats = _batch_or_runner_patterns(kind, name)   # 기존 분기를 함수로 추출 (동작 불변)
```

(`--entry` 도움말 문구에 두 형식 추가; 1차 오류 메시지 `'--entry 형식: "batch <jobName>" | "runner <ClassName>"'`에 `| "scheduled <FQN#method>" | "quartz <group.name>"` 추가.) `derive-test-data --entry "scheduled …"`는 `--dependency-map` 산출물의 테이블로 1차와 같은 흐름(`ddl_only_table_entries` 포함). selftest(`REQ-146a..c`): 임시 디렉터리에 `SettleNightlyQuartzBlackBoxTest.java`를 두고 `quartz settle.nightly` → `existing_coverage_found`, `quartz settle.night` → `no_existing_coverage`; `scheduled …#settleDaily`(테스트 없음) → `no_existing_coverage`.

- [ ] **Step 5: 통과 확인** — `python3 skills/plan-tests/selftest.py`(≥ 114 + 10), `dependency-map/selftest.py`(≥ 39 + 1), `scan-test-assets/selftest.py`(+2), `derive-test-data/selftest.py`(+1); 하네스 #7, #8 green(48/50 — #9·#10은 Task 6 뒤).

- [ ] **Step 6: SKILL.md 4종** — `--entry-kind scheduled`·케이스 표(§4.6)·`--entry` 형식 추가.

- [ ] **Step 7: 커밋**

```bash
git add skills/plan-tests skills/dependency-map skills/scan-test-assets skills/derive-test-data tests/run_tests.py
git commit -m "feat(plan-tests,dependency-map,scan-test-assets,derive-test-data): scheduled/quartz 진입점 분기 (REQ-111b, 134a, 143, 144c, 146, 168a)"
```

---

### Task 6: `check-test-code --profile scheduled` — SB1~SB7

**REQ-IDs:** REQ-137, 138, 139, 140, 141, 142, 169

**Files:**
- Modify: `skills/check-test-code/cli.py`(`--profile` choices + `analyze_scheduled_rules()`), `skills/check-test-code/selftest.py`, `skills/check-test-code/SKILL.md`
- Create: `tests/validate-fixtures/scheduled-valid/SettleSchedulerSettleDailyScheduledBlackBoxTest.java`, `tests/validate-fixtures/scheduled-valid/settle-scheduler-settle-daily.json`, `tests/validate-fixtures/scheduled-invalid/BadScheduledBlackBoxTest.java`
- Test: selftest, 하네스 #9, #10

**Interfaces:**
- Consumes: 1차 `_parse_methods`, `_mask_java`, `_match_brace`, `_paren_content`, `_BB_TEST_ANN`, `_BB_ASSERT`, `_BB_ASSIGN`, `_BB_DURATION`, `_BB_LOCK`, `masked_class_header`, `_bb_query_helpers`, `_bb_asserts_observation`(마스킹 본문 기반 — SB2에 재사용; `_BB_QUERY` 패턴에 `TestSchema`·`db()` 추가), `validate_java_file(profile=…)`.
- Produces: `analyze_scheduled_rules(java_code, masked, methods, batch_map) -> (violations, warnings)`; 메시지 접두 `[SB1]`~`[SB7]`.

- [ ] **Step 1: selftest(red)** — 1차 batch 규칙 selftest의 `_bb(code, bm)` 헬퍼를 본떠 `_sb(code, bm)`(`analyze_scheduled_rules` 호출) 추가. 기준 코드 `_SOK`(spec §7 `happyPath_settleDaily_invoke` 메서드 + 클래스 헤더 `@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)`)와 변형들:

```python
_BM_SCHED = {"kind": "scheduled_method", "isolation": {"mode": "db_per_test"}, "parallel_safety": {"verdict": "shared_scan", "tables": [{"name": "ORDERS", "access": "read_write"}]}}
check("REQ-142: 기준 코드 통과", _sb(_SOK, _BM_SCHED)[0], [])
check("REQ-137: @SpringBootTest → SB1", any(v.startswith("[SB1]") for v in _sb("@SpringBootTest\n" + _SOK, _BM_SCHED)[0]), True)
check("REQ-137: SpringApplication.run → SB1", any(v.startswith("[SB1]") for v in _sb(_SOK.replace("InvokeLauncher.Result r =", "SpringApplication.run(App.class); InvokeLauncher.Result r ="), _BM_SCHED)[0]), True)
check("REQ-137: new SettleScheduler → SB1", any(v.startswith("[SB1]") for v in _sb(_SOK.replace("String tid =", "new SettleScheduler(null, null); String tid ="), _BM_SCHED)[0]), True)
check("REQ-169: awaitLog 단언 → SB6", any(v.startswith("[SB6]") for v in _sb(_SOK.replace('assertTrue(r.invoke().ok(), r.stderr());', 'assertTrue(r.invoke().ok(), r.stderr()); assertTrue(r.stdout().contains("done"));'), _BM_SCHED)[0]), True)
check("REQ-169: 메시지 인자 r.stderr() 는 허용", any(v.startswith("[SB6]") for v in _sb(_SOK, _BM_SCHED)[0]), False)
_only_ok = _SOK.replace('assertEquals(3, s.db().count("SELECT COUNT(*) FROM SETTLEMENT WHERE status = \'DONE\'"));', '').replace('assertEquals(0, s.db().count("SELECT COUNT(*) FROM ORDERS WHERE status = \'PENDING\'"));', '')
check("REQ-138a: invoke().ok() 만 → SB2", any(v.startswith("[SB2]") for v in _sb(_only_ok, _BM_SCHED)[0]), True)
check("REQ-138c: 문자열 안 Db. 는 무시", any(v.startswith("[SB2]") for v in _sb(_only_ok.replace('r.stderr()', '"Db.count expected"'), _BM_SCHED)[0]), True)
check("REQ-139: 두 번째 awaitDb Duration 누락 → SB3", any(v.startswith("[SB3]") for v in _sb(_SPROP.replace('app.awaitDb(s.db(), "SELECT COUNT(*) FROM SETTLEMENT WHERE status = \'DONE\'", 3, Duration.ofSeconds(60));', 'app.awaitDb(s.db(), "SELECT 1", 1, Duration.ofSeconds(5)); app.awaitDb(s.db(), "SELECT 2", 1, TIMEOUT);'), _BM_SCHED)[0]), True)
check("REQ-139: 11분 → SB3", any(v.startswith("[SB3]") for v in _sb(_SOK.replace("Duration.ofMinutes(2)", "Duration.ofMinutes(11)"), _BM_SCHED)[0]), True)
check("REQ-140a: TestSchema 없이 DB 접근 → SB4", any(v.startswith("[SB4]") for v in _sb(_SOK.replace("try (TestSchema s = TestSchema.create(tid)) {", "{ Object s = null;").replace("s.db()", "Db"), _BM_SCHED)[0]), True)
check("REQ-140a: create 후 close 없음 → SB4", any(v.startswith("[SB4]") for v in _sb(_SOK.replace("try (TestSchema s = TestSchema.create(tid)) {", "TestSchema s = TestSchema.create(tid); {"), _BM_SCHED)[0]), True)
check("REQ-140b: lock 모드 테이블 락 누락 → SB4", any("table:ORDERS" in v for v in _sb(_SOK, {**_BM_SCHED, "isolation": {"mode": "lock"}})[0]), True)
check("REQ-141a: start 뒤 executeFile → SB5", any(v.startswith("[SB5]") for v in _sb(_SPROP_SETUP_AFTER, _BM_SCHED)[0]), True)
check("REQ-141b: setup 없는 noTarget 통과", any(v.startswith("[SB5]") for v in _sb(_SNOTARGET, _BM_SCHED)[0]), False)
check("REQ-141c: ScheduledLauncher try/finally 없음 → SB5", any(v.startswith("[SB5]") for v in _sb(_SPROP.replace("try (ScheduledLauncher app = ScheduledLauncher.start(", "ScheduledLauncher app = ScheduledLauncher.start(").replace("}                                                                                           // stop() → docker stop/rm", ""), _BM_SCHED)[0]), True)
check("REQ-142: batch:global 누락 → SB7", any(v.startswith("[SB7]") for v in _sb(_SOK.replace('@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)', ''), _BM_SCHED)[0]), True)
check("REQ-142: READ_WRITE 허용", any(v.startswith("[SB7]") for v in _sb(_SOK.replace("ResourceAccessMode.READ)", "ResourceAccessMode.READ_WRITE)"), _BM_SCHED)[0]), False)
```

`_SPROP`은 spec §7 `happyPath_settleDaily_property`, `_SPROP_SETUP_AFTER`는 그 변형(`executeFile`을 `start(` 뒤로), `_SNOTARGET`은 setup 없는 `noTarget` 메서드.

- [ ] **Step 2: 구현** — `cli.py`:

```python
_SB1_FORBIDDEN = ("@SpringBootTest", "SpringApplication.run(", "@EnableScheduling", "@EnableAsync", "SchedulerFactoryBean")
_SB_LAUNCH = re.compile(r'(InvokeLauncher\.launch|ScheduledLauncher\.start|\.awaitDb)\s*\(')
_SB_SETUP = re.compile(r'\.(executeFile|execute)\s*\(|WireMockStubs\.register\s*\(')
_SB_LOG_ASSERT = re.compile(r'\.(stdout|stderr|awaitLog)\s*\(')
_SB_SCHEMA_CREATE = re.compile(r'TestSchema\.create\s*\(')
_SB_SCHEMA_TRY = re.compile(r'try\s*\((?:[^)]*;)?\s*TestSchema\s+\w+\s*=\s*TestSchema\.create')
_SB_SCHEMA_DROP = re.compile(r'\.(drop|close)\s*\(\s*\)')
_SB_LAUNCHER_TRY = re.compile(r'try\s*\((?:[^)]*;)?\s*ScheduledLauncher\s+\w+\s*=')
_SB_LAUNCHER_VAR = re.compile(r'ScheduledLauncher\s+(\w+)\s*=\s*ScheduledLauncher\.start')
_SB_DB_ACCESS = re.compile(r'\bDb\.(execute|executeFile|count|decimal|string|update)\s*\(')


def analyze_scheduled_rules(java_code: str, masked: str, methods: list, batch_map):
    violations, warnings = [], []
    for kw in _SB1_FORBIDDEN:
        if kw in masked:
            violations.append("[SB1] 인프로세스 실행(화이트박스) 금지: %s" % kw)
    target_cls = ((batch_map or {}).get("start_method") or {}).get("class", "").rsplit(".", 1)[-1]
    if target_cls and re.search(r'\bnew\s+%s\s*\(' % re.escape(target_cls), masked):
        violations.append("[SB1] 대상 스케줄러 클래스를 직접 생성합니다: new %s(…)" % target_cls)
    helpers = _bb_query_helpers(methods)
    for m in methods:
        if not (_BB_TEST_ANN & m.annotations):
            continue
        body = m.body_masked
        if not _SB_LAUNCH.search(body):
            continue
        if not _bb_asserts_observation(m, helpers):
            violations.append("[SB2] %s(): TestSchema/Db 조회 결과를 assert 인자로 단언하지 않습니다 — exitCode()/invoke().ok() 만으로는 판정할 수 없습니다" % m.name)
        for nth, call in enumerate(_SB_LAUNCH.finditer(body), 1):
            d = _BB_DURATION.search(_paren_content(body, call.end() - 1))
            label = "%s%s" % (call.group(1).lstrip("."), "" if nth == 1 else " (%d번째 호출)" % nth)
            if not d:
                violations.append("[SB3] %s(): %s 에 Duration 타임아웃 리터럴이 없습니다" % (m.name, label)); continue
            secs = int(d.group(2)) * 60 if d.group(1) == "Minutes" else int(d.group(2)) if d.group(1) == "Seconds" else int(d.group(2)) // 1000
            if secs > 600:
                violations.append("[SB3] %s(): %s 타임아웃 %ds 가 10분을 넘습니다" % (m.name, label, secs))
        for a in _BB_ASSERT.finditer(body):
            arg = body[a.end():_match_brace(body, a.end() - 1)]
            parts = _split_top_level_args(arg)                              # 괄호 깊이를 고려해 쉼표 분리 (coverage_tools/1차 _paren_content 와 같은 스캐너)
            checked = parts[:-1] if len(parts) >= 2 and _SB_LOG_ASSERT.search(parts[-1]) else parts   # 마지막 인자가 메시지(stderr 등)면 제외
            if any(_SB_LOG_ASSERT.search(x) for x in checked):
                violations.append("[SB6] %s(): 로그/출력(stdout·stderr·awaitLog)을 단언합니다 — 메시지는 계약이 아닙니다" % m.name)
                break
        first_launch = min(c.start() for c in _SB_LAUNCH.finditer(body) if c.group(1) != ".awaitDb") if any(c.group(1) != ".awaitDb" for c in _SB_LAUNCH.finditer(body)) else None
        if first_launch is not None and any(s.start() > first_launch for s in _SB_SETUP.finditer(body)):
            violations.append("[SB5] %s(): setup(executeFile/execute/WireMockStubs.register)이 런처 호출 뒤에 있습니다 — 발화 시점에 대상 행이 없습니다" % m.name)
        if _SB_LAUNCHER_VAR.search(body) and not _SB_LAUNCHER_TRY.search(body) and not re.search(r'finally\s*\{[^}]*\.stop\(\)', body):
            violations.append("[SB5] %s(): ScheduledLauncher 는 try-with-resources 또는 finally { stop(); } 안에서만 사용합니다" % m.name)
        iso_mode = ((batch_map or {}).get("isolation") or {}).get("mode", "db_per_test")
        if iso_mode == "db_per_test":
            if not _SB_SCHEMA_CREATE.search(body) and _SB_DB_ACCESS.search(body):
                violations.append("[SB4] %s(): db_per_test 격리인데 TestSchema.create 없이 DB 에 접근합니다" % m.name)
            if _SB_SCHEMA_CREATE.search(body) and not _SB_SCHEMA_TRY.search(body) and not (re.search(r'finally\s*\{', body) and _SB_SCHEMA_DROP.search(body)):
                violations.append("[SB4] %s(): TestSchema 는 try-with-resources 또는 finally 안의 drop()/close() 로 정리해야 합니다" % m.name)
    locks = {name: (mode or "READ_WRITE") for name, mode in _BB_LOCK.findall(masked_class_header(java_code))}
    if _SB_LAUNCH.search(masked):
        if "batch:global" not in locks:
            violations.append("[SB7] @ResourceLock(\"batch:global\", mode=READ) 가 없습니다 — 스케줄 테스트 클래스는 전역 락을 선언해야 합니다")
        if ((batch_map or {}).get("isolation") or {}).get("mode") == "lock":
            for t in ((batch_map or {}).get("parallel_safety") or {}).get("tables", []):
                key = "table:" + t["name"]
                if locks.get(key) != "READ_WRITE":
                    violations.append("[SB4] lock 모드: @ResourceLock(\"%s\", mode=READ_WRITE) 가 없습니다" % key)
    return violations, warnings
```

`_BB_QUERY`에 `TestSchema|\.db\(\)` 대안을 추가(1차 batch 규칙에 영향 없음 — selftest로 확인). `validate_java_file`에 `elif profile == "scheduled": sv, sw = analyze_scheduled_rules(java_code, _mask_java(java_code), _parse_methods(java_code), batch_map)`. `--profile` choices에 `"scheduled"`. `analyze_test_quality(profile)`의 `is_http = profile != "batch"`를 `profile not in ("batch", "scheduled")`로.

- [ ] **Step 3: validate-fixtures** — `scheduled-valid/…ScheduledBlackBoxTest.java`(spec §7 세 메서드 축약 + `noTarget`), 같은 디렉터리에 `settle-scheduler-settle-daily.json`(Task 1 하네스 #9가 `--batch-map`으로 fixture의 실제 산출물을 쓰므로 여기엔 참고용 사본만); `scheduled-invalid/BadScheduledBlackBoxTest.java`는 SB1~SB7을 각 1개 이상 위반(`@SpringBootTest`, `invoke().ok()`만 단언, `Duration` 상수, `TestSchema` 미사용 DB 접근, setup이 start 뒤, `assertTrue(r.stdout().contains(...))`, `batch:global` 누락).

- [ ] **Step 4: 통과 확인** — `python3 skills/check-test-code/selftest.py`(106 + 18); 하네스 #9, #10 green → `python3 tests/run_tests.py` 50/50; 1차 `validate-fixtures/batch-*` 결과 불변.

- [ ] **Step 5: SKILL.md** — `--profile scheduled` 규칙 표 SB1~SB7(1차 BB 표 아래), 헬퍼 추적 미지원 한계.

- [ ] **Step 6: 커밋**

```bash
git add skills/check-test-code tests/validate-fixtures/scheduled-valid tests/validate-fixtures/scheduled-invalid
git commit -m "feat(check-test-code): --profile scheduled 규칙 SB1~SB7 + validate-fixtures (REQ-137~142, 169)"
```

---

### Task 7: 지원 클래스 템플릿 7종(+1차 3종) + 오버라이드 소스 4종 + `run-scheduled-job` + `precheck_compose` 공용화

**REQ-IDs:** REQ-112, 114, 115, 116, 117, 118, 120, 121, 122, 123, 124, 125, 126, 127, 128, 129a·b, 130, 131, 132, 133, 134b, 136, 147, 148, 149, 162, 166

**Files:**
- Create: `skills/generate-scheduled-tests/templates/{SchemaDb,TestSchema,ScheduledLauncher,InvokeLauncher,QuartzMeta,MiniJson,CronEval}.java`, `skills/generate-scheduled-tests/templates/override/io/bbtg/override/{BbtgOverrideConfig,NoopTaskScheduler,InvokeRunner,QuartzTriggerRunner}.java`, `skills/generate-scheduled-tests/selftest.py`, `skills/generate-scheduled-tests/selftest_support/{MinimalApp.java,ScheduledTarget.java,AsyncTarget.java,QuartzProbe.java,SchemaProbe.java,RegistryProbe.java,FakeDocker.sh}`(selftest 전용: `FakeDocker.sh`는 가짜 docker CLI(run/stop/rm/logs/compose 로그 기록), `MinimalApp`은 `SpringApplication.run`으로 띄우는 최소 Boot 앱, `ScheduledTarget`/`AsyncTarget`은 호출 대상 빈, `QuartzProbe`는 RAM 스케줄러 시나리오, `SchemaProbe`/`RegistryProbe`는 자식 JVM용 진입점), `skills/run-scheduled-job/{cli.py,selftest.py,SKILL.md}`, `skills/run-scheduled-job/selftest_support/{FakeDocker.sh,FakeJar/…}`
- Modify: `skills/common_lib/coverage_tools.py`(`precheck_compose` 이동 + `service` 매개변수), `skills/run-batch-job/cli.py`(import로 교체), `skills/common_lib/selftest.py`
- Test: `python3 skills/generate-scheduled-tests/selftest.py`(JDK 17 + H2 + Spring jar 필요 — 없으면 SKIP), `python3 skills/run-scheduled-job/selftest.py`, `python3 skills/run-batch-job/selftest.py`(67/67 불변), `python3 skills/server-coverage/selftest.py`(38/38 불변)

**Interfaces:**
- Consumes: 1차 `BatchLauncher`(`nextTid`, `runId`, `containerName`, `redact`, `jsonStr`, `dockerRemove`, `dockerBinary`, `TailDrain`, `parseJsonArray`, `writeRunRecord`), `Db`(1차 예제의 `Db.java`를 템플릿으로 승격 — `skills/generate-batch-tests/templates/Db.java`가 없으면 이 Task에서 추가하고 지시서 두 곳이 참조), `coverage_tools`(1차 함수 전부), `common_lib.cron_eval`(Python 쪽), Task 3 batch-map 스키마.
- Produces (Java; 지원 클래스 9종은 `package ${PACKAGE};`, 오버라이드 4종은 고정 `io.bbtg.override` — 매니페스트·sys prop 표는 부록 A):
  - `TestSchema implements AutoCloseable` — `static TestSchema create(String tid)`, `Db db()`, `String hostJdbcUrl()`, `String containerJdbcUrl()`, `String name()`, `void drop()`, `close()`; sys props는 부록 A.2(`test.schema.*`, `test.db.admin.*`).
  - `ScheduledLauncher implements AutoCloseable` — `static ScheduledLauncher start(String tid, String entryStem, List<String> extraArgs, Duration allowance)` / `startExact(…)`(진단 전용 — sys prop max 규칙 미적용), `void awaitDb(SchemaDb db, String countSql, long expected, Duration timeout)`, `String awaitLog(Pattern p, Duration timeout)`, `void stop()`, `close()`; `static String oneShotCron(Instant fireAt, ZoneId zone)`, `static String oneShotQuartzCron(Instant, ZoneId)`; main `--dry-run <tid> <batch-map.json> <allowanceSec> <extraArgs…>`.
  - `InvokeLauncher` — `record Invoke(boolean ok, String exceptionFqn, String message, long durationMs, boolean async, long drainedMs)`, `record Result(int exitCode, String stdout, String stderr, Duration elapsed, Invoke invoke)`, `static Result launch(String tid, String target, List<String> extraArgs, Duration timeout)`(target = `FQN#method` 또는 `quartz:<group>.<name>`), `static List<String> buildCommand(String tid, String target, List<String> extraArgs)`; main `--dry-run <tid> <target> <extraArgs…>`.
  - `QuartzMeta` — `static void awaitTriggerRow(SchemaDb, String prefix, String triggerKey, Duration)`, `static int nudgeTrigger(SchemaDb, String prefix, String triggerKey)`, `static List<String> firedTriggers(SchemaDb, String prefix)`.
  - override: `io.bbtg.override.BbtgOverrideConfig`(`@Configuration implements SchedulingConfigurer, ApplicationListener<ApplicationReadyEvent>`, `@Order(LOWEST_PRECEDENCE)`), `NoopTaskScheduler implements TaskScheduler`, `InvokeRunner`(대상 호출·드레인·`BBTG_INVOKE`·exit), `QuartzTriggerRunner`(pause/start/triggerJob/listener/resume).
- Produces (Python): `common_lib.coverage_tools.precheck_compose(compose_path, docker_cmd=("docker",), service="batch", require_profiles=("batch",), require_bbtg_volume=False, require_tz=False, launcher_classes=())`; `run-scheduled-job/cli.py` 함수 `build_override(project_dir, build, release) -> Path`, `probe_startup(...) -> dict`, `manifest_is_boot_loader(jar_path) -> (bool, str)`, `recommended_allowance(startup_seconds, parallelism) -> int`, `read_registry(path) -> set`, `leaked_schemas(admin_conn_args, base, run_id, docker_cmd)`, `drop_registered_schemas(...)`, `main()`.

- [ ] **Step 1: `precheck_compose` 공용화(red→green)** — `common_lib/selftest.py`에 `REQ-148a: precheck_compose(service="scheduled") 호출 가능` 체크(가짜 compose JSON으로 `scheduled` 서비스 검사 → `[]`, 그리고 `service="scheduled-inject", require_bbtg_volume=True, launcher_classes=(…)`로 볼륨 누락 → 1건). 구현: 1차 함수 본문을 `coverage_tools.py`로 옮기고 `service`별 검사(`profiles`에 `require_profiles` 포함, `JAVA_TOOL_OPTIONS` 치환식, `require_bbtg_volume`이면 `volumes`에 `/bbtg` 대상 포함, `require_tz`면 `TZ == UTC`, `launcher_classes`가 비어 있지 않으면 `entrypoint`에 그중 하나 포함 + `loader.path=/bbtg,BOOT-INF/classes,BOOT-INF/lib`). `run-batch-job/cli.py`의 정의를 삭제하고 `from common_lib.coverage_tools import precheck_compose`로 교체(기본값이 1차 동작과 동일). `python3 skills/run-batch-job/selftest.py` 67/67, `server-coverage` 38/38 확인.

- [ ] **Step 2: Java 템플릿 — `TestSchema.java`**

```java
package ${PACKAGE};

import java.io.IOException;
import java.nio.channels.FileChannel;
import java.nio.channels.FileLock;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.sql.*;
import java.util.*;
import java.util.concurrent.locks.ReentrantLock;

/** 테스트별 DB 스키마 격리 (bbtg generate-scheduled-tests 템플릿, MySQL/MariaDB). 레지스트리 예약 → CREATE → GRANT → DDL; 실패 시 DROP IF EXISTS 보상. */
final class TestSchema implements AutoCloseable {
    private static final ReentrantLock REG_LOCK = new ReentrantLock();
    private final String name;
    private final String hostUrl, containerUrl;
    private boolean dropped;

    private TestSchema(String name, String hostUrl, String containerUrl) { this.name = name; this.hostUrl = hostUrl; this.containerUrl = containerUrl; }

    static String schemaName(String base, String tid) {
        String b = base.length() > 40 ? base.substring(0, 40) : base;        // 40 + 1 + tid(≤19) ≤ 60 < 64 (MySQL)
        return b + "_" + tid;
    }

    static TestSchema create(String tid) throws SQLException, IOException, InterruptedException {
        String base = System.getProperty("test.schema.base", "settledb");
        String name = schemaName(base, tid);
        String appUser = System.getProperty("test.db.user");
        registry("+" + name);                                             // CREATE 보다 먼저 — 중단 창 없음 (REQ-130a)
        long t0 = System.nanoTime();
        try (Connection admin = adminConnection()) {
            try (Statement st = admin.createStatement()) {
                try {
                    st.executeUpdate("CREATE DATABASE `" + name + "`");
                } catch (SQLException exists) {                               // 같은 run-id 재사용으로 남은 스키마 — 한 번 비우고 재시도 (Review Focus 4)
                    if (!"HY000".equals(exists.getSQLState()) && exists.getErrorCode() != 1007) throw exists;
                    st.executeUpdate("DROP DATABASE IF EXISTS `" + name + "`");
                    st.executeUpdate("CREATE DATABASE `" + name + "`");
                }
                st.executeUpdate("GRANT ALL ON `" + name + "`.* TO '" + appUser + "'@'%'");
            }
            applyDdl(admin, name);
        } catch (SQLException | IOException | RuntimeException failure) {
            compensateDrop(name);
            registry("-" + name);
            throw failure;
        }
        System.out.println("TestSchema created " + name + " in " + (System.nanoTime() - t0) / 1_000_000 + "ms");
        return new TestSchema(name, rewriteDb(System.getProperty("test.db.url"), name), rewriteDb(System.getProperty("test.schema.container-url", "jdbc:mysql://db:3306/" + base), name));
    }

    static void applyDdl(Connection admin, String name) throws SQLException, IOException {
        String strategy = System.getProperty("test.schema.ddl-strategy", "files");
        for (String f : System.getProperty("test.schema.ddl", "").split(",")) {
            if (f.isBlank()) continue;
            boolean infra = f.contains("shedlock") || f.contains("quartz");
            if ("app_migration".equals(strategy) && !infra) continue;          // 앱 마이그레이션이 업무 테이블을 만든다 (REQ-130d)
            String script = Files.readString(Path.of(f), StandardCharsets.UTF_8);
            try (Statement st = admin.createStatement()) {
                st.execute("USE `" + name + "`");
                for (String sql : Db.splitSqlStatements(script)) st.execute(sql);
            }
        }
    }

    static String rewriteDb(String jdbcUrl, String name) {
        String url = jdbcUrl.replaceFirst("(jdbc:(?:mysql|mariadb)://[^/]+/)[^?]+", "$1" + name);
        if (!url.contains("connectionTimeZone=") && !url.contains("timezone=")) url += (url.contains("?") ? "&" : "?") + "connectionTimeZone=UTC";
        return url;
    }

    private static void compensateDrop(String name) {
        try (Connection admin = adminConnection(); Statement st = admin.createStatement()) { st.executeUpdate("DROP DATABASE IF EXISTS `" + name + "`"); }
        catch (SQLException | InterruptedException ignored) { /* 누수 게이트가 잔존을 드러낸다 */ }
    }

    static Connection adminConnection() throws SQLException, InterruptedException {
        long deadline = System.currentTimeMillis() + Db.CONNECT_TIMEOUT_MS;
        while (true) {
            try { return DriverManager.getConnection(System.getProperty("test.db.admin.url", System.getProperty("test.db.url")), System.getProperty("test.db.admin.user"), System.getProperty("test.db.admin.password")); }
            catch (SQLException e) { if (System.currentTimeMillis() > deadline) throw e; Thread.sleep(1_000); }
        }
    }

    /** append-only 레지스트리: JVM 전역 락 + FileChannel.lock (포크된 JVM 간) — 줄 단위라 찢어지지 않는다 (REQ-131). */
    static void registry(String line) throws IOException {
        String path = System.getProperty("test.schema.registry", "");
        if (path.isEmpty()) return;
        REG_LOCK.lock();
        try (FileChannel ch = FileChannel.open(Path.of(path), StandardOpenOption.CREATE, StandardOpenOption.WRITE, StandardOpenOption.APPEND)) {
            try (FileLock lock = ch.lock()) { ch.write(StandardCharsets.UTF_8.encode(line + "\n")); }
        } finally { REG_LOCK.unlock(); }
    }

    static Set<String> residual(Path registry) throws IOException {
        Set<String> live = new LinkedHashSet<>();
        if (!Files.exists(registry)) return live;
        for (String l : Files.readAllLines(registry, StandardCharsets.UTF_8)) { if (l.startsWith("+")) live.add(l.substring(1)); else if (l.startsWith("-")) live.remove(l.substring(1)); }
        return live;
    }

    SchemaDb db() { return new SchemaDb(hostUrl, System.getProperty("test.db.user"), System.getProperty("test.db.password")); }   // 스키마별 인스턴스 헬퍼 (Step 2b)
    String name() { return name; }
    String hostJdbcUrl() { return hostUrl; }
    String containerJdbcUrl() { return containerUrl; }

    void drop() throws SQLException, IOException, InterruptedException {
        if (dropped) return;
        try (Connection admin = adminConnection(); Statement st = admin.createStatement()) { st.executeUpdate("DROP DATABASE IF EXISTS `" + name + "`"); }
        registry("-" + name);
        dropped = true;
    }

    @Override public void close() throws SQLException, IOException, InterruptedException { drop(); }
}
```

**Step 2b:** 1차 `Db`(예제의 `Db.java`)는 **그대로** `skills/generate-batch-tests/templates/Db.java`로 승격한다(static API 불변 — 1차 고정 테스트가 `Db.count(...)`를 호출하므로 같은 시그니처의 인스턴스 메서드를 추가할 수 없다). 스키마별 접속은 **신설 `SchemaDb.java`**(인스턴스: `SchemaDb(String url, String user, String password)`, `execute(String sql, Object... args)`, `executeFile(String resourcePath, Map<String,String> params)`, `update(sql, args) -> int`, `count(sql, args) -> long`, `decimal(sql, args) -> BigDecimal`, `string(sql, args) -> String`, `strings(sql, args) -> List<String>`; 접속 재시도·`${…}` 치환은 `Db`의 static 헬퍼(`Db.resource`, `Db.splitSqlStatements`)를 재사용)가 맡고 `TestSchema.db()`가 이를 돌려준다. `QuartzMeta`·`ScheduledLauncher.awaitDb`의 `Db` 인자는 `SchemaDb`다. 1차 `examples/batch`는 건드리지 않는다.

- [ ] **Step 3: `ScheduledLauncher.java`**

```java
package ${PACKAGE};

import java.io.IOException;
import java.nio.file.*;
import java.time.*;
import java.time.format.DateTimeFormatter;
import java.util.*;
import java.util.regex.Pattern;

/** 프로퍼티 경로: 1회 발화 값으로 장기 실행 컨테이너를 띄우고 업무 DB 폴링으로 발화를 관측한 뒤 stop/rm 한다 (spec §2.2). */
final class ScheduledLauncher implements AutoCloseable {
    private final String tid, name; private final Instant started, fireAt; private final List<String> args; private boolean stopped;

    private ScheduledLauncher(String tid, Instant started, Instant fireAt, List<String> args) { this.tid = tid; this.name = BatchLauncher.containerName(tid); this.started = started; this.fireAt = fireAt; this.args = args; }

    static Map<String, Object> entry(String entryStem) throws IOException {
        Path p = Path.of(System.getProperty("test.scheduled.batch-map-dir", ".bbtg/artifacts/batch-map"), entryStem + ".json");
        return MiniJson.parse(Files.readString(p));              // 템플릿 공용 최소 JSON 파서 (아래 Step 3b)
    }

    static Instant now() { String f = System.getenv("BBTG_NOW"); return f == null || f.isEmpty() ? Instant.now() : Instant.parse(f); }

    static String oneShotCron(Instant fireAt, ZoneId zone) { ZonedDateTime z = fireAt.atZone(zone); return String.format("%d %d %d %d %d *", z.getSecond(), z.getMinute(), z.getHour(), z.getDayOfMonth(), z.getMonthValue()); }
    static String oneShotQuartzCron(Instant fireAt, ZoneId zone) { ZonedDateTime z = fireAt.atZone(zone); return String.format("%d %d %d %d %d ? %d", z.getSecond(), z.getMinute(), z.getHour(), z.getDayOfMonth(), z.getMonthValue(), z.getYear()); }

    /** 런타임 가드: 동거 하드코딩 cron 이 관측 창 안에 발화하면 컨테이너를 띄우지 않는다 (REQ-162). */
    static void guardCoexisting(Map<String, Object> entry, Instant now, long windowSeconds) {
        for (Object o : MiniJson.list(entry.get("coexisting"))) {
            Map<String, Object> c = MiniJson.map(o);
            String cron = (String) c.get("cron");
            if (cron == null || !"scheduled.hardcoded".equals(c.get("trigger")) && !"quartz.hardcoded".equals(c.get("trigger"))) continue;
            String zone = c.get("zone") == null ? "UTC" : (String) c.get("zone");
            Instant nf;
            try { nf = CronEval.nextFire(cron, now, ZoneId.of(zone)); }
            catch (CronEval.Unsupported u) { throw new AssertionError("동거 하드코딩 cron " + c.get("name") + "=" + cron + " 미지원 cron 문법 — 보수적으로 발화 가능으로 처리 (" + u.getMessage() + ")"); }
            if (nf != null && !nf.isAfter(now.plusSeconds(windowSeconds)))
                throw new AssertionError("동거 하드코딩 cron " + c.get("name") + "=" + cron + " 이 관측 창 안에 발화 (" + nf + ", 창 " + windowSeconds + "s) — 주입 경로를 쓰거나 이 시각을 피해 실행");
        }
    }

    static List<String> buildArgs(Map<String, Object> entry, List<String> extraArgs, Instant fireAt, Duration allowance) {
        Map<String, Object> trig = MiniJson.map(entry.get("trigger"));
        ZoneId zone = trig.get("zone") == null ? ZoneOffset.UTC : ZoneId.of((String) trig.get("zone"));
        List<String> out = new ArrayList<>();
        for (Object o : MiniJson.list(trig.get("overrides"))) out.add((String) o);
        out.addAll(extraArgs);
        String initial = "PT" + allowance.toSeconds() + "S";
        for (int i = 0; i < out.size(); i++)
            out.set(i, out.get(i).replace("${FIRE_CRON}", oneShotCron(fireAt, zone)).replace("${FIRE_CRON_QUARTZ}", oneShotQuartzCron(fireAt, zone)).replace("${FIRE_INITIAL_DELAY}", initial));
        return out;
    }

    static Duration effectiveAllowance(Duration literal) {
        long sys = Long.parseLong(System.getProperty("test.scheduled.startup-allowance", "0"));
        return sys > literal.toSeconds() ? Duration.ofSeconds(sys) : literal;                // 큰 값 (REQ-117e)
    }

    static List<String> dockerCommand(String tid, List<String> appArgs) {
        List<String> cmd = new ArrayList<>(BatchLauncher.parseJsonArray(System.getProperty("test.batch.launch-argv", "[\"docker\",\"compose\",\"-f\",\"docker/docker-compose.yml\",\"run\"]")));
        cmd.remove("--rm");                                                                    // 장기 실행: 명시 rm (REQ-116a)
        String jacoco = System.getProperty("test.batch.jacoco-opts", "").replace("${TID}", tid);
        cmd.addAll(List.of("-d", "--name", BatchLauncher.containerName(tid), "--label", "bbtg.run=" + BatchLauncher.runId(), "-e", "TZ=UTC", "-e", "JAVA_TOOL_OPTIONS=" + jacoco, System.getProperty("test.scheduled.service", "scheduled")));
        cmd.addAll(appArgs);
        return cmd;
    }

    static ScheduledLauncher start(String tid, String entryStem, List<String> extraArgs, Duration allowanceLiteral) throws IOException, InterruptedException {
        return start(tid, entryStem, extraArgs, effectiveAllowance(allowanceLiteral), false);
    }

    /** 진단 전용(TimeoutDiagnosticTest): 리터럴을 그대로 쓴다 — sys prop 과의 max 규칙 미적용. */
    static ScheduledLauncher startExact(String tid, String entryStem, List<String> extraArgs, Duration allowance) throws IOException, InterruptedException {
        return start(tid, entryStem, extraArgs, allowance, true);
    }

    private static ScheduledLauncher start(String tid, String entryStem, List<String> extraArgs, Duration allowance, boolean exact) throws IOException, InterruptedException {
        Map<String, Object> entry = entry(entryStem);
        long maxAwait = Long.parseLong(System.getProperty("test.scheduled.max-await-seconds", "600"));
        Instant now = now();
        guardCoexisting(entry, now, allowance.toSeconds() + maxAwait + 30);
        Instant fireAt = now.plus(allowance);
        List<String> appArgs = buildArgs(entry, extraArgs, fireAt, allowance);
        Process p = new ProcessBuilder(dockerCommand(tid, appArgs)).redirectErrorStream(true).start();
        BatchLauncher.TailDrain out = BatchLauncher.TailDrain.start(p.getInputStream());
        if (!p.waitFor(60, java.util.concurrent.TimeUnit.SECONDS) || p.exitValue() != 0) { p.destroyForcibly(); BatchLauncher.dockerRemove(BatchLauncher.containerName(tid)); throw new AssertionError("scheduled container start failed: " + out.joinTail()); }
        ScheduledLauncher l = new ScheduledLauncher(tid, Instant.now(), fireAt, appArgs);
        BatchLauncher.writeRunRecord(tid, appArgs, -1, l.started, Instant.now(), "", "STARTED");
        return l;
    }

    void awaitDb(SchemaDb db, String countSql, long expected, Duration timeout) throws Exception {
        Instant deadline = Instant.now().plus(timeout);
        while (Instant.now().isBefore(deadline)) {
            if (db.count(countSql) == expected) return;
            Thread.sleep(500);
        }
        String startedLine = startedSeconds();
        stop();
        throw new AssertionError("스케줄 미발화: fireAt=" + fireAt + " allowance=" + Duration.between(started, fireAt).toSeconds() + "s timeout=" + timeout.toSeconds() + "s"
                + (startedLine == null ? " (기동 로그 없음 — 컨테이너 로그 확인)" : " — 실측 기동 " + startedLine + "s > allowance 이면 allowance 를 ≥ " + Math.round(Double.parseDouble(startedLine) * 2) + "s 로")
                + " — 또는 주입 경로를 사용");
    }

    String awaitLog(Pattern pattern, Duration timeout) throws IOException, InterruptedException { /* docker logs <name> 를 폴링해 매치 라인 반환 (진단 전용, 단언 금지 SB6) */ ... }
    private String startedSeconds() { /* docker logs 에서 "Started .* in ([0-9.]+) seconds" 캡처 */ ... }

    void stop() throws IOException, InterruptedException {
        if (stopped) return;
        stopped = true;
        new ProcessBuilder(BatchLauncher.dockerBinary(), "stop", "-t", "10", name).inheritIO().start().waitFor(40, java.util.concurrent.TimeUnit.SECONDS);
        String rm = BatchLauncher.dockerRemove(name);
        BatchLauncher.writeRunRecord(tid, args, 0, started, Instant.now(), "", rm == null ? "STOPPED" : "TIMEOUT");
    }

    @Override public void close() throws IOException, InterruptedException { stop(); }

    /** selftest: --dry-run <tid> <batch-map.json> <allowanceSec> <extraArgs…> */
    public static void main(String[] a) throws Exception {
        if (a.length >= 4 && "--dry-run".equals(a[0])) {
            Map<String, Object> entry = MiniJson.parse(Files.readString(Path.of(a[2])));
            Duration allowance = effectiveAllowance(Duration.ofSeconds(Long.parseLong(a[3])));
            Instant now = now();
            long maxAwait = Long.parseLong(System.getProperty("test.scheduled.max-await-seconds", "600"));
            System.out.println("allowance=" + allowance.toSeconds());
            try { guardCoexisting(entry, now, allowance.toSeconds() + maxAwait + 30); System.out.println("guard=OK"); }
            catch (AssertionError e) { System.out.println("guard=FAIL " + e.getMessage()); return; }
            for (String tok : dockerCommand(a[1], buildArgs(entry, Arrays.asList(a).subList(4, a.length), now.plus(allowance), allowance))) System.out.println(tok);
        }
    }
}
```

**Step 3b:** 템플릿 공용 `MiniJson.java`·`CronEval.java`는 부록 B.1·B.2 전문대로 추가한다 — 지시서가 복사하는 지원 클래스는 **9종**(부록 A.1). `ScheduledLauncher`의 `guardCoexisting`·`effectiveZone`·`awaitLog`·`startedSeconds`는 부록 B.9 전문으로 대체한다(`test.scheduled.coexisting-crons` sys prop 병합 포함). selftest는 Python `cron_eval`과 Java `CronEval`의 결과를 같은 입력 20개(Spring 12 + Quartz 8)로 교차 검증한다.

- [ ] **Step 4: `InvokeLauncher.java`**

```java
package ${PACKAGE};

import java.io.IOException;
import java.time.Duration;
import java.time.Instant;
import java.util.*;
import java.util.concurrent.TimeUnit;

/** 주입 경로: scheduled-inject 서비스로 SUT 를 1회 띄워 bbtg 오버라이드가 대상을 호출하고 종료하게 한다 (spec §2.3). BatchLauncher 를 복사·조립한다 (final 이라 상속 불가). */
final class InvokeLauncher {
    record Invoke(boolean ok, String exceptionFqn, String message, long durationMs, boolean async, long drainedMs) { boolean error() { return !ok; } }
    record Result(int exitCode, String stdout, String stderr, Duration elapsed, Invoke invoke) {}

    static List<String> buildCommand(String tid, String target, List<String> extraArgs) {
        List<String> cmd = new ArrayList<>(BatchLauncher.parseJsonArray(System.getProperty("test.batch.launch-argv", "[\"docker\",\"compose\",\"-f\",\"docker/docker-compose.yml\",\"run\",\"--rm\"]")));
        String jacoco = System.getProperty("test.batch.jacoco-opts", "").replace("${TID}", tid);
        cmd.addAll(List.of("--name", BatchLauncher.containerName(tid), "--label", "bbtg.run=" + BatchLauncher.runId(), "-e", "TZ=UTC", "-e", "JAVA_TOOL_OPTIONS=" + jacoco, System.getProperty("test.scheduled.inject-service", "scheduled-inject")));
        cmd.add("--spring.main.sources=io.bbtg.override.BbtgOverrideConfig");
        cmd.add("--spring.batch.job.enabled=false");                                                   // REQ-125
        if (Boolean.parseBoolean(System.getProperty("test.scheduled.quartz-on-classpath", "true"))) cmd.add("--spring.quartz.auto-startup=false");   // REQ-124a
        if (target.startsWith("quartz:")) cmd.add("--bbtg.quartz.trigger=" + target.substring(7)); else cmd.add("--bbtg.invoke.target=" + target);
        cmd.add("--bbtg.invoke.exit=true");
        cmd.addAll(extraArgs);
        return cmd;
    }

    static Result launch(String tid, String target, List<String> extraArgs, Duration timeout) throws IOException, InterruptedException {
        List<String> cmd = buildCommand(tid, target, extraArgs);
        Instant started = Instant.now();
        Process p = new ProcessBuilder(cmd).start();
        BatchLauncher.TailDrain out = BatchLauncher.TailDrain.start(p.getInputStream()), err = BatchLauncher.TailDrain.start(p.getErrorStream());
        boolean exited = false; String rmProblem = null;
        try { exited = p.waitFor(timeout.toMillis(), TimeUnit.MILLISECONDS); }
        finally { if (!exited) { p.destroyForcibly(); rmProblem = BatchLauncher.dockerRemove(BatchLauncher.containerName(tid)); } }
        if (!exited) {
            AssertionError e = new AssertionError("batch timeout after " + timeout + ": " + BatchLauncher.redact(target) + " (container " + BatchLauncher.containerName(tid) + (rmProblem == null ? " removed)" : " rm failed)"));
            if (rmProblem != null) e.addSuppressed(new IOException(rmProblem));
            try { BatchLauncher.writeRunRecord(tid, cmd, -1, started, Instant.now(), out.joinTail(), "TIMEOUT"); } catch (IOException | RuntimeException f) { e.addSuppressed(f); }
            throw e;
        }
        String so = out.joinTail(), se = err.joinTail();
        Invoke inv = parseInvoke(so);
        BatchLauncher.writeRunRecord(tid, cmd, p.exitValue(), started, Instant.now(), so, "EXITED");
        if (inv == null) throw new AssertionError("호출기 미기동: BBTG_INVOKE 라인 없음 (exit " + p.exitValue() + ") — spring.main.sources/loader.path 적용 여부, injection.supported 확인\n" + BatchLauncher.redact(se));
        return new Result(p.exitValue(), so, se, Duration.between(started, Instant.now()), inv);
    }

    static Invoke parseInvoke(String stdout) {
        for (String line : stdout.split("\n")) {
            if (!line.startsWith("BBTG_INVOKE ")) continue;
            Map<String, String> kv = new HashMap<>();
            for (String tok : line.substring(12).split(" (?=\\w+=)")) { int i = tok.indexOf('='); if (i > 0) kv.put(tok.substring(0, i), tok.substring(i + 1)); }
            return new Invoke("OK".equals(kv.get("result")), kv.get("exception"), kv.get("message"), Long.parseLong(kv.getOrDefault("durationMs", "0")), "true".equals(kv.get("async")), Long.parseLong(kv.getOrDefault("drainedMs", "0")));
        }
        return null;
    }

    public static void main(String[] a) throws Exception {
        if (a.length >= 3 && "--dry-run".equals(a[0])) { for (String tok : buildCommand(a[1], a[2], Arrays.asList(a).subList(3, a.length))) System.out.println(tok); return; }
        if (a.length >= 4 && "--launch".equals(a[0])) { Result r = launch(a[1], a[2], Arrays.asList(a).subList(4, a.length), Duration.ofSeconds(Long.parseLong(a[3]))); System.out.println("EXIT=" + r.exitCode() + " OK=" + r.invoke().ok()); }
    }
}
```

- [ ] **Step 5: `QuartzMeta.java`** — `awaitTriggerRow(db, prefix, "group.name", timeout)`: `SELECT TRIGGER_STATE FROM <prefix>TRIGGERS WHERE TRIGGER_NAME=? AND TRIGGER_GROUP=?`를 500ms 폴링해 `WAITING`이면 반환, 타임아웃 → `AssertionError("QRTZ_TRIGGERS 에 <key> 행 없음 — 트리거 빈/프리픽스 확인")`; `nudgeTrigger`: `UPDATE <prefix>TRIGGERS SET NEXT_FIRE_TIME=? WHERE TRIGGER_NAME=? AND TRIGGER_GROUP=? AND TRIGGER_STATE='WAITING'`(now ms) → 0행이면 1초 후 재시도 최대 5회, 갱신 행 수 반환; `firedTriggers`: `SELECT TRIGGER_NAME FROM <prefix>FIRED_TRIGGERS`.

- [ ] **Step 6: 오버라이드 소스(`templates/override/io/bbtg/override/`)**

```java
package io.bbtg.override;
// BbtgOverrideConfig.java
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.*;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.scheduling.annotation.SchedulingConfigurer;
import org.springframework.scheduling.config.ScheduledTaskRegistrar;

/** bbtg 주입 오버라이드: 실 @Scheduled 를 no-op 스케줄러로 차단하고 READY 후 대상을 1회 호출해 종료한다. TaskScheduler 빈은 등록하지 않는다. */
@Configuration
@Order(Ordered.LOWEST_PRECEDENCE)
public class BbtgOverrideConfig implements SchedulingConfigurer, ApplicationListener<ApplicationReadyEvent> {
    @Override public void configureTasks(ScheduledTaskRegistrar registrar) { registrar.setScheduler(new NoopTaskScheduler()); }
    @Override public void onApplicationEvent(ApplicationReadyEvent event) {
        ConfigurableApplicationContext ctx = event.getApplicationContext();
        String target = ctx.getEnvironment().getProperty("bbtg.invoke.target", "");
        String quartz = ctx.getEnvironment().getProperty("bbtg.quartz.trigger", "");
        boolean exit = Boolean.parseBoolean(ctx.getEnvironment().getProperty("bbtg.invoke.exit", "true"));
        long delay = Long.parseLong(ctx.getEnvironment().getProperty("bbtg.invoke.delay-ms", "0"));
        long timeout = Long.parseLong(ctx.getEnvironment().getProperty("bbtg.invoke.timeout-ms", "60000"));
        InvokeRunner.Outcome o;
        try { Thread.sleep(delay); } catch (InterruptedException ie) { Thread.currentThread().interrupt(); }
        if (!quartz.isEmpty()) o = runQuartz(ctx, quartz, timeout);                         // 리플렉션 — Quartz 가 classpath 에 없으면 QuartzTriggerRunner 는 컴파일되지 않는다
        else if ("none".equals(target)) o = InvokeRunner.Outcome.ok("none", 0, false, 0);          // --probe-startup ①
        else o = InvokeRunner.run(ctx, target, timeout);
        System.out.println(o.line());
        System.out.flush();
        if (exit) { int code = o.ok ? 0 : 1; EXIT_HOOK.accept(org.springframework.boot.SpringApplication.exit(ctx, () -> code)); }
    }

    /** selftest 가 System.exit 대신 코드만 캡처하도록 바꿀 수 있는 종료 훅 (부록 B.7). */
    public static volatile java.util.function.IntConsumer EXIT_HOOK = System::exit;

    static InvokeRunner.Outcome runQuartz(ConfigurableApplicationContext ctx, String jobKey, long timeoutMs) {
        try {
            Class<?> runner = Class.forName("io.bbtg.override.QuartzTriggerRunner");
            return (InvokeRunner.Outcome) runner.getMethod("run", ConfigurableApplicationContext.class, String.class, long.class).invoke(null, ctx, jobKey, timeoutMs);
        } catch (ClassNotFoundException e) {
            return InvokeRunner.Outcome.error("quartz:" + jobKey, "QuartzNotOnClasspath", "override.jar 에 QuartzTriggerRunner 없음 — SUT classpath 에 Quartz 가 없다", 0);
        } catch (ReflectiveOperationException e) {
            return InvokeRunner.Outcome.error("quartz:" + jobKey, e.getClass().getName(), String.valueOf(e.getCause() == null ? e : e.getCause()), 0);
        }
    }
}
```

`NoopTaskScheduler`·`InvokeRunner`·`QuartzTriggerRunner`·`BbtgOverrideConfig`의 exit hook은 **부록 B.4~B.7 전문**이 정본이다(아래 산문은 요약).

`InvokeRunner.run(ctx, "FQN#method", timeoutMs)`: `Class.forName(fqn)` → `ctx.getBean(type)`(실패 시 `ctx.getBeansOfType(Object.class)`에서 `type.isInstance(bean)` 또는 인터페이스 매칭 첫 번째) → `ReflectionUtils.findMethod(targetClass, method)`(`AopUtils.getTargetClass`로 프록시 뒤 클래스에서 찾고 호출은 **프록시 객체**에) → `makeAccessible` → 호출(예외는 `InvocationTargetException.getCause()`의 FQN·메시지 1줄) → 메서드/클래스에 `@Async`면 드레인: `ctx.getBeansOfType(ThreadPoolTaskExecutor.class)`·`ThreadPoolTaskScheduler.class` 각각 `getActiveCount()==0 && getThreadPoolExecutor().getQueue().isEmpty()`까지 100ms 폴링(상한 timeoutMs → `AsyncDrainTimeout`). `Outcome.line()` = `"BBTG_INVOKE target=… result=OK|ERROR durationMs=… [exception=… message=…] [async=true drainedMs=…]"`(message는 줄바꿈·`=` 제거 1줄).

`QuartzTriggerRunner.run(ctx, "group.name", timeoutMs)`: `Scheduler s = ctx.getBean(Scheduler.class)`; 스냅샷 `Map<TriggerKey, TriggerState>`; `NORMAL`인 키만 `pauseTrigger` 후 목록 보관; `s.start()`; `isStarted()` 아니면 `SchedulerNotStarted`; `CountDownLatch` + `JobListener`(`jobWasExecuted`에서 `JobExecutionException` 보관, latch 해제) `getListenerManager().addJobListener(listener, KeyMatcher.keyEquals(jobKey))`; `triggerJob(jobKey)`; `latch.await(timeoutMs)` 실패 → `QuartzListenerTimeout`; `finally`에서 보관한 키만 `resumeTrigger`(+ Runtime shutdown hook에도 같은 복원 등록). 결과는 `Outcome`(exception FQN `org.quartz.JobExecutionException` 또는 합성 코드).

- [ ] **Step 7: `generate-scheduled-tests/selftest.py`(JVM)** — 1차 `run-batch-job/selftest.py`의 JDK 탐지·SKIP 관례 그대로. classpath는 `mvn -q -f tests/springboot-scheduled/pom.xml dependency:build-classpath -Dmdep.outputFile=<scratch>/cp.txt`(Task 1의 fixture 빌드 뒤 캐시, 재사용)에서 얻고 H2는 `~/.m2`의 **최신 2.x 1개**(`sorted(glob)[-1]`)를 더한다 — 버전 혼합 glob 금지. JDK 17 미만 또는 `mvn`/cp 실패면 Java 케이스 SKIP(이 기계에서는 Task 1 뒤 0 skipped 가 게이트). 컴파일: 템플릿 9종(`${PACKAGE}`→`bbtg.selftest`) + override 소스 4종 + `selftest_support/*.java`를 `--release 17`로. 체크(이름 접두 `REQ-1xx<letter>:`):

  - `REQ-112a..e`: `ScheduledLauncher --dry-run T1 <bm.json> 20 --x=${FIRE_CRON} --y=${FIRE_CRON_QUARTZ} --z=${FIRE_INITIAL_DELAY}`를 `BBTG_NOW=2026-10-17T09:00:00Z`로 → 출력에 `--x=20 0 9 17 10 *`, `--y=20 0 9 17 10 ? 2026`, `--z=PT20S`; `zone: "Asia/Seoul"` bm → `20 0 18 17 10 *`; `zone_property`가 있는 bm은 overrides에 `--app.zone=UTC`(inspect-batch가 넣는 값이므로 bm에 직접 포함해 치환만 확인).
  - `REQ-114a..d`: bm overrides 목록이 docker 명령에 그대로 포함; `-d`·`--name`·`--label`·`-e TZ=UTC`·서비스명 `scheduled`; `--rm` 없음(REQ-116a).
  - `REQ-162a..d`: coexisting에 `BBTG_NOW+20s` cron → `guard=FAIL … 관측 창 안에 발화`; `0 0 3 * * *` + 10:00 → `guard=OK`; 02:59:30 → FAIL; `L` → FAIL + "미지원 cron 문법".
  - `REQ-117e`: `-Dtest.scheduled.startup-allowance=30` + 리터럴 20 → `allowance=30`.
  - `REQ-116a..c`: `FakeDocker.sh`(`run -d` 로그, `stop`, `rm`, `logs`가 `Started App in 3.2 seconds` 출력) + H2로 `ScheduledLauncher.start → awaitDb(즉시 충족) → stop → stop`: 로그 순서, run record `state == "STOPPED"`, 두 번째 stop은 docker 호출 0회.
  - `REQ-115a..c`: H2 카운트가 2초 뒤 바뀌는 스레드 + awaitDb 통과; 타임아웃 시 메시지에 "스케줄 미발화"·"실측 기동 3.2s"·"≥ 7s".
  - `REQ-130a..e`: H2(`jdbc:h2:mem:…;MODE=MySQL;DATABASE_TO_UPPER=false`, `-Dtest.schema.dialect=h2 -Dtest.schema.grant=false`, 부록 B.8 dialect seam)에서 `TestSchema.create`: (a) **크래시 시험** — 자식 JVM(`SchemaProbe --create T1`)을 `-Dtest.schema.pause-before-create-ms=3000`으로 띄워 `+` 줄이 기록된 직후 `destroyForcibly()` → 레지스트리에 `+`만 남고 스키마 없음; **일반 실패** — `adminConnection`을 끊어진 URL(`jdbc:h2:tcp://127.0.0.1:1/x`)로 바꿔 CREATE 실패 → `+`,`-` 쌍 + 예외; (b) 호출 순서 로그(CREATE → GRANT(비활성이면 생략 로그) → DDL); (c) 깨진 DDL → `DROP SCHEMA IF EXISTS` + `-` + 예외; (d) `app_migration`이면 업무 DDL 건너뜀; (e) `containerJdbcUrl()`/`hostJdbcUrl()`의 DB명·`connectionTimeZone=UTC`(MySQL URL 입력으로 `rewriteDb` 단위 검증).
  - `REQ-130g`(Review Focus 4): 이미 존재하는 스키마(H2 90078) → DROP 후 재생성 성공; MySQL 코드 1007만 already-exists로 보는지 단위 검증(`alreadyExists(new SQLException("", "HY000", 1049)) == false`).
  - `REQ-131a..b`: 8스레드 × 100회 create/drop(H2) → 줄 **1600**(`+` 800 + `-` 800)·잔존 ∅; 자식 JVM 2개 동시 append(`RegistryProbe` 지원 클래스) → 찢어진 줄 0.
  - `REQ-136a..b`: `schemaName("x"*55, "Tabcdefghij12340001")` 길이 60, 접두 40.
  - `REQ-120a..c`: `MinimalApp`(`@SpringBootApplication` 최소 구성 + `@EnableScheduling` + `@Scheduled(fixedDelay=100)` 카운터 빈)을 **`new SpringApplication(MinimalApp.class).run("--spring.main.sources=io.bbtg.override.BbtgOverrideConfig", "--bbtg.invoke.target=…", "--bbtg.invoke.exit=false", "--spring.main.web-application-type=none")`**으로 띄워 실제 `spring.main.sources` 로딩·`SchedulingConfigurer` 순서·`ApplicationReadyEvent` 경로를 검증한다(`AnnotationConfigApplicationContext`는 READY 이벤트를 발행하지 않는다). 3초 → 카운터 0; 자체 `TaskScheduler` 빈 있는 변형 기동 성공; 자체 `SchedulingConfigurer`(`setScheduler` 호출) 변형에서도 0.
  - `REQ-121a..g`: (a) `@Transactional` CGLIB 프록시 대상 → 어드바이스 실행 카운터; (b) 평범한 빈의 비-public 메서드 → 호출 성공; (c) JDK 프록시(`ProxyFactory` + 인터페이스) 공개 메서드 → 인터페이스 메서드 경로로 성공; (d) `bbtg.invoke.delay-ms=500`; (e) 미존재 FQN → `exception=org.springframework.beans.factory.NoSuchBeanDefinitionException`; (f) CGLIB 프록시 + 비공개 메서드 → `getSingletonTarget` 경로로 성공(어드바이스 미실행); (g) JDK 프록시 + 인터페이스에 없는 메서드 → `exception=MethodNotOnInterface`.
  - `REQ-122a..c`, `REQ-166a..c`: `BbtgOverrideConfig.EXIT_HOOK`(부록 B.7)을 selftest가 `code -> captured.set(code)`로 바꿔 코드만 캡처(`exit=true` 경로).
  - `REQ-123a..d`: `AsyncTarget`(`@Async` 500ms 뒤 H2 INSERT) 드레인 후 exit(INSERT 완료 확인); 1000ms 상한 + 3초 작업 → `AsyncDrainTimeout`; 실행기 2개(`ThreadPoolTaskExecutor` + `ThreadPoolTaskScheduler`) 모두 드레인; (d) `CompletableFuture`를 반환하는 `@Async` 메서드 → `Future.get`으로 대기.
  - `REQ-124a..e`: RAM `StdSchedulerFactory` + `SchedulerFactoryBean` 컨텍스트: NORMAL 먼 미래 트리거 + 사전 PAUSED 트리거 + 대상 Job(카운터) → 대상 1회·다른 트리거 0회·상태 복원(PAUSED 유지); 예외 Job → `exception=org.quartz.JobExecutionException` + 복원; `jobWasExecuted` 미도달(Job이 timeout보다 오래 sleep) → `QuartzListenerTimeout`; auto-startup=false 상태에서 `start()` 호출 안 되게 막은 변형 → `SchedulerNotStarted`; `InvokeLauncher --dry-run T1 com.x.Y#m` → `--spring.quartz.auto-startup=false` 포함.
  - `REQ-125`: `--dry-run` 인자에 `--spring.batch.job.enabled=false`.
  - `REQ-127a..c`: `parseInvoke` 샘플, 라인 없음 → "호출기 미기동", `FakeDocker.sh` `SlowMain` 타임아웃 → `rm -f` 로그 + record `TIMEOUT`.
  - `REQ-129a..b`: H2에 `QRTZ_TRIGGERS` 모의 테이블 → `awaitTriggerRow` 통과/타임아웃 메시지, `nudgeTrigger` 0행→3회째 성공(별 스레드가 `WAITING`으로 바꿈).
  - `REQ-162` 보조: `cron_eval` ↔ `CronEval` 20개 입력 교차 일치.

- [ ] **Step 8: `run-scheduled-job/cli.py`** — 1차 `run-batch-job/cli.py`를 복사해 다음을 바꾼다/추가한다(복사가 아닌 공유가 가능한 함수는 `coverage_tools`로 올린다: `precheck_compose`(Step 1), `prepare_run_dir`, `run_exec_files`, `kill_process_group`, `drain_after_kill`, `run_test_process`, `leak_check`, `install_signal_cleanup`, `write_run_record`, `summarize_runs`, `merge_exec`, `run_step`, `tail_lines`, `normalize_project_name`, `valid_run_id`, `parallelism_props`, `tag_props`, `package_command` — 1차 cli.py는 import로 교체하고 selftest 67/67 불변 확인):

```python
EXIT_OK, EXIT_TESTS, EXIT_PRECHECK, EXIT_LEAK = 0, 1, 3, 4
BOOT_LAUNCHERS = ("org.springframework.boot.loader.launch.JarLauncher", "org.springframework.boot.loader.launch.PropertiesLauncher", "org.springframework.boot.loader.launch.WarLauncher",
                  "org.springframework.boot.loader.JarLauncher", "org.springframework.boot.loader.PropertiesLauncher", "org.springframework.boot.loader.WarLauncher")
LOADER_PATH = "/bbtg,BOOT-INF/classes,BOOT-INF/lib"
OVERRIDE_SOURCES = ("BbtgOverrideConfig.java", "NoopTaskScheduler.java", "InvokeRunner.java", "QuartzTriggerRunner.java")


def manifest_is_boot_loader(jar_path: Path):
    """(인정 여부, 사유). REQ-128."""
    with zipfile.ZipFile(jar_path) as z:
        names = set(z.namelist())
        mf = z.read("META-INF/MANIFEST.MF").decode("utf-8", "replace") if "META-INF/MANIFEST.MF" in names else ""
    main = re.search(r"^Main-Class:\s*(\S+)", mf, re.M)
    start = re.search(r"^Start-Class:\s*(\S+)", mf, re.M)
    if not main or main.group(1) not in BOOT_LAUNCHERS:
        return False, "Main-Class=%s 는 Boot 로더가 아님 (shaded/커스텀 Main)" % (main.group(1) if main else None)
    if not start or not any(n.startswith("BOOT-INF/classes/") for n in names) or not any(n.startswith("BOOT-INF/lib/") for n in names):
        return False, "Start-Class/BOOT-INF 레이아웃 없음"
    return True, main.group(1)


def recommended_allowance(startup_seconds: float, parallelism: int) -> int:
    return max(10, min(120, math.ceil(startup_seconds * 2 * (1 + (parallelism or 2) / 4.0))))


def build_override(project_dir: Path, build: str, release: int, javac: str = "javac") -> Path:
    """템플릿 override 소스 → docker/bbtg-override/override.jar (REQ-118). jar 를 풀어 BOOT-INF/lib/*.jar + BOOT-INF/classes 를 classpath 로 쓴다."""
    jar = find_app_jar(project_dir, build)           # target/*.jar | build/libs/*.jar (최신 1개; 없으면 EXIT_PRECHECK)
    work = Path(tempfile.mkdtemp(prefix="bbtg-override-"))
    with zipfile.ZipFile(jar) as z:
        z.extractall(work / "app")
    cp = [str(p) for p in sorted((work / "app" / "BOOT-INF" / "lib").glob("*.jar"))] + [str(work / "app" / "BOOT-INF" / "classes")]
    has_quartz = any(re.fullmatch(r"quartz-\d[\w.\-]*\.jar", Path(p).name) for p in cp)     # quartz-<version>.jar 만 (spring-boot-starter-quartz·quartz-jobs 제외)
    src_dir = project_dir / "docker" / "bbtg-override" / "src" / "io" / "bbtg" / "override"
    src_dir.mkdir(parents=True, exist_ok=True)
    tpl = Path(__file__).resolve().parent.parent / "generate-scheduled-tests" / "templates" / "override" / "io" / "bbtg" / "override"
    sources = []
    for name in OVERRIDE_SOURCES:
        if name == "QuartzTriggerRunner.java" and not has_quartz:
            continue
        shutil.copy(tpl / name, src_dir / name); sources.append(str(src_dir / name))
    classes = work / "classes"; classes.mkdir()
    cmd = [javac, "--release", str(release), "-cp", os.pathsep.join(cp), "-d", str(classes)] + sources
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise SystemExit("❌ override 컴파일 실패 (javac --release %d):\n%s" % (release, p.stderr[-2000:]))
    out = project_dir / "docker" / "bbtg-override" / "override.jar"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in classes.rglob("*.class"):
            z.write(f, str(f.relative_to(classes)))
    shutil.rmtree(work, ignore_errors=True)
    return out
```

`probe_startup(a, project_dir, build, docker_cmd)`(REQ-126) — **Task 4(Ruling R9)가 `skills/common_lib/startup_probe.py`에 기본 프로브(`probe_startup`·`recommended_allowance`·`manifest_is_boot_loader`: ①②③ + manifest + allowance 산식, `finally` teardown)를 두었다. Task 7은 이 모듈을 호출·확장(레지스트리 `+<base>_probe` 기록, `--label bbtg.run=<run>`, ④ ShedLock, `redact_text`)하며 run-scheduled-job 안에 프로브를 다시 구현하지 않는다.** 단일 절차(DB 접근은 모두 `docker compose exec -T db mysql …`, 호스트 의존성 0; 비밀값은 출력 전 `redact_text`):

1. `jar = find_app_jar(project_dir, build)` — `target/*.jar`(Maven) 또는 `build/libs/*.jar`(Gradle) 중 `-sources`/`-plain`/`-javadoc` 제외 가장 최근 수정 1개; 없으면 exit 3 "jar 없음 — 먼저 package".
2. `ok, why = manifest_is_boot_loader(jar)`; `ok=False` → `scheduled-startup.json`에 `{"injection_ok": false, "reason": why, …나머지 필드 null}` 기록 후 **exit 0**(정상 판정, REQ-126g).
3. 프로브 스키마 `<base>_probe` — 레지스트리(`batch-runs/<run>/schemas.txt`)에 `+<base>_probe` 기록 → `CREATE DATABASE` → `GRANT ALL … TO app_user` → DDL 전략대로 `init-db` 파일 적용(`mysql <db> < file` 대신 `-e "source …"` 불가하므로 파일 내용을 stdin으로 `exec -T db mysql …`). 실패 시 `DROP IF EXISTS` + `-` + exit 3.
4. ① `compose run --rm --name bbtg-<run>-probe --label bbtg.run=<run> scheduled-inject --spring.main.sources=io.bbtg.override.BbtgOverrideConfig --bbtg.invoke.target=none --bbtg.invoke.exit=true --spring.batch.job.enabled=false --spring.quartz.auto-startup=false --spring.datasource.url=jdbc:mysql://db:3306/<base>_probe?connectionTimeZone=UTC` → stdout에 `BBTG_INVOKE target=none result=OK`가 없으면 `injection_ok: false, error: "BBTG_INVOKE 미출력"` 기록 + 프로브 스키마 DROP + **exit 3**(REQ-126f).
5. ② `compose run -d --name bbtg-<run>-probe2 --label … scheduled --spring.datasource.url=…_probe… --spring.batch.job.enabled=false --spring.quartz.auto-startup=false` → `docker logs`를 1초 간격 폴링(최대 180s)해 `Started \S+ in ([0-9.]+) seconds` → `startup_seconds`; `docker stop -t 10` 후 10초 내 종료 확인(아니면 `rm -f` + 경고) → `rm`.
6. ③ `exec -T db mysql -u<app_user> -p<pw> <base>_probe -e "SELECT 1"` → `grant_ok`.
7. ④ `init-db/02-shedlock.sql`이 있고 `--probe-shedlock-target <FQN#method>`(지시서가 넘김)가 주어지면: 선점 행 INSERT(UTC_TIMESTAMP +10m) → `scheduled-inject`로 그 대상 호출(인자 4와 동일 + `--bbtg.invoke.target=<FQN#method>`) → `locked_at` 불변 → `shedlock_lock_held_ok`; 조건 미충족이면 `null`.
8. `recommended_allowance_seconds = recommended_allowance(startup_seconds, a.batch_parallelism)`; 프로브 스키마 `DROP` + `-`; 7필드 JSON 기록; 요약 출력(`권장 allowance N초`).

`main()` 변경점: 인자 `--db-admin-user/--db-admin-password/--build-override/--probe-startup/--probe-shedlock-target/--max-await-seconds/--extra-sys-prop KEY=VALUE(반복)`; precheck 순서 — `valid_run_id` → `precheck_compose(service="scheduled", require_profiles=("scheduled",), require_tz=True)` + (주입 클래스가 있으면: `--test-classes` 중 `*ScheduledBlackBoxTest`/`*QuartzBlackBoxTest`는 모두 주입 가능성이 있으니 항상) `precheck_compose(service="scheduled-inject", require_profiles=("scheduled",), require_bbtg_volume=True, require_tz=True, launcher_classes=BOOT_LAUNCHERS)` → `override.jar` 존재 → `scheduled-startup.json` 존재 → 스키마 권한 precheck(`compose exec -T db mysql -uroot … -e "CREATE DATABASE bbtg_precheck_<run>; DROP DATABASE bbtg_precheck_<run>"`) → 실패 시 exit 3 + 안내; sys props 추가(`build_scheduled_sys_props(...)` → 부록 A.2 전부: `test.db.admin.*`, `test.scheduled.service/inject-service/launcher-class/startup-allowance/max-await-seconds/batch-map-dir/quartz-on-classpath`, `test.schema.base/ddl/registry/ddl-strategy/container-url/dialect(DB type: mysql|mariadb)/grant(true)`); 테스트 종료 후 누수 검사 = 컨테이너(1차) + `leaked_schemas`(레지스트리 잔존 ∪ `SHOW DATABASES LIKE '<base>\_T<runId>%'` via `compose exec -T db mysql`) → exit 4 + 목록; 시그널/타임아웃 핸들러 = 프로세스 그룹 kill → 컨테이너 정리(1차) → `drop_registered_schemas(registry)`(`DROP DATABASE IF EXISTS` 각각) → exit ≠ 0; `--launch -- <args>`는 `scheduled-inject` 1회(`stdout_tail` 200줄, `launch.json`).

- [ ] **Step 9: `run-scheduled-job/selftest.py`**(Python, 가짜 docker·가짜 DB) — `FakeDocker.sh`(1차 것 확장: `compose config` JSON 반환, `compose run` 로그, `logs`가 `Started App in 4.2 seconds`, `exec -T db mysql` 호출을 로그에 기록하고 `FAKE_MYSQL_ROWS` 환경변수를 출력, `stop/rm/ps`), `FakeJar/`(MANIFEST 변형 3종을 zip으로 생성하는 헬퍼). 체크: `REQ-117a..c`(`recommended_allowance`), `REQ-118a..d`(fixture jar가 있으면 실제 `build_override`; 없으면 SKIP; `javap -v` major 61; Quartz 없는 가짜 jar → `QuartzTriggerRunner.class` 없음; JDK<17 → exit 3 메시지), `REQ-126a..g`(가짜 docker 시나리오별 파일·exit), `REQ-128a..b`, `REQ-131c`(Java가 쓴 샘플 레지스트리 → `read_registry` 잔존 집합), `REQ-132b`(가짜 `SHOW DATABASES` 결과에 다른 run-id만 → exit 0; 자기 run-id → exit 4 + 목록), `REQ-133a..b`(`SIGINT` 시 `drop_registered_schemas`가 `DROP DATABASE IF EXISTS` 2건 로그; 예약만 된 이름도 오류 없음), `REQ-134b`(권한 precheck 실패 → exit 3 + "--isolation lock"), `REQ-147a..f`(`--help` 인자 전부; compose 볼륨 누락 → exit 3; override.jar/startup.json 부재 → exit 3 안내; 테스트 0건 → exit 1 + "실행 건수 0"; `--dry-run` 출력에 sys props 전부·비밀 마스킹), `REQ-149`(가짜 docker exit 2 → exit 2, `launch.json`, tail ≤ 200줄).

- [ ] **Step 10: 통과 확인** — JDK 17 env: `python3 skills/generate-scheduled-tests/selftest.py`(0 skipped), `python3 skills/run-scheduled-job/selftest.py`, `python3 skills/run-batch-job/selftest.py` 67/67, `python3 skills/server-coverage/selftest.py` 38/38, `python3 skills/common_lib/selftest.py`, `python3 tests/run_selftests.py` 17/17(기본 JDK 11에서는 Java 케이스 SKIP, 17/17 유지), `python3 tests/e2e/batch/run_e2e.py --case E2E-B1`(Db 템플릿 재고정 영향 없음).

- [ ] **Step 11: `run-scheduled-job/SKILL.md`** — 인자 표(상속 + 추가), sys props, precheck 항목, exit code, `--build-override`/`--probe-startup` 절차와 결과 파일 7필드, 누수 검사 의미(정상 경로 exit 4 vs 중단 경로 DROP), 같은 run-id 동시 실행 비지원, best-effort 문구.

- [ ] **Step 12: 커밋(3개)**

```bash
git add skills/common_lib/coverage_tools.py skills/common_lib/selftest.py skills/run-batch-job/cli.py
git commit -m "refactor(common_lib): precheck_compose·실행기 공용 함수를 coverage_tools 로 이동 (service 매개변수, 1차 동작 불변) (REQ-148)"
git add skills/generate-scheduled-tests/templates skills/generate-scheduled-tests/selftest.py skills/generate-scheduled-tests/selftest_support skills/generate-batch-tests/templates/Db.java examples/batch/src/test/java/com/example/settle/blackbox/Db.java
git commit -m "feat(generate-scheduled-tests): TestSchema/ScheduledLauncher/InvokeLauncher/QuartzMeta/MiniJson/CronEval 템플릿 + 오버라이드 소스 4종 + JVM selftest (REQ-112~136, 162, 166)"
git add skills/run-scheduled-job
git commit -m "feat(run-scheduled-job): 스케줄 테스트 실행기 — build-override, probe-startup, 스키마 레지스트리·run 범위 누수·SIGINT 정리 (REQ-117, 118, 126, 128, 131~134, 147, 149)"
```

---

### Task 8: `generate-scheduled-tests/SKILL.md` + 라우팅 + 1차 지시서 포인터

**REQ-IDs:** REQ-150, 155, 170, 117d

**Files:**
- Create: `skills/generate-scheduled-tests/SKILL.md`
- Modify: `commands/create.md`, `commands/run.md`, `skills/generate-batch-tests/SKILL.md`(+2줄: 스케줄 진입점은 `generate-scheduled-tests`), `skills/run-batch-job/SKILL.md`(+1줄)
- Test: `python3 tests/e2e/scheduled/run_e2e.py --case E2E-S11`(라우팅·SKILL.md 문구 부분 PASS; README/plugin 부분은 Task 10 뒤)

**Interfaces:**
- Consumes: Task 3~7의 CLI 플래그(각 `--help`로 재확인), 지원 클래스 템플릿 10종 + 오버라이드 4종(부록 A.1), batch-map 스키마, `run-scheduled-job` sys props(부록 A.2), `--probe-startup` 출력(`recommended_allowance_seconds`).
- Produces: 지시서 절 구조(REQ-155a 목록 그대로)와 문구(REQ-155b).

- [ ] **Step 1: red** — `python3 tests/e2e/scheduled/run_e2e.py --case E2E-S11` → SKILL.md 문구 누락 FAIL.

- [ ] **Step 2: SKILL.md 작성** — frontmatter `name: generate-scheduled-tests`, `description: "Generate black-box tests for @Scheduled methods and Quartz jobs in Spring Boot apps: detect schedule entry points, trigger them via an injected one-shot invoker or one-shot cron property override, isolate each test in its own DB schema, and verify through business DB state. Use when the target app has @Scheduled/@EnableScheduling/Quartz JobDetail beans and no HTTP controllers or Spring Batch jobs for the requested target."`. 본문(한국어, 1차 `generate-batch-tests/SKILL.md` 구조 유지):
  1. **사전 확인** — `inspect-batch --list`에 `scheduled_method`/`quartz_job`; Docker·JDK 17(호스트 `mvn`/`java`/`javac`)·tree-sitter; MySQL/MariaDB(PostgreSQL은 `lock` 모드).
  2. **Core Principles** — 참조(`generate-tests/SKILL.md` 공통 규칙) + 스케줄 고유: 주입 경로 기본(그레이박스 명시), 프로퍼티 경로 best-effort, exit code/`invoke().ok()` 단독 단언 금지, 모든 타임아웃 리터럴, setup은 런처 앞, `TestSchema` try-with-resources, `batch:global` READ, 로그 단언 금지, 지원 클래스 템플릿 10종 같은 패키지 복사(`${PACKAGE}` 치환, 부록 A.1 매니페스트대로).
  3. **Pre-Step** — `prepare-test-env --path . --write-ddl docker/init-db` → compose 레시피(`recipes.compose_scheduled`)를 `docker/docker-compose.yml`에 반영(`db.command` TZ, 두 서비스), `docker/Dockerfile`(1차와 동일), `junit-platform.properties`, `mvn -q -DskipTests package`, `run-scheduled-job --build-override --probe-startup --batch-parallelism <N> …`(결과 7필드 확인; `injection_ok=false`면 하드코딩 진입점은 생성 제외 + 외부화 가이드 출력), **allowance 리터럴 = `recommended_allowance_seconds`**.
  4. **B0** `inspect-batch --scheduled <FQN#method>` / `--quartz <group.name>`(+`--prefer-property`, `--isolation`); batch-map의 `trigger.paths`·`property_path`·`overrides`·`coexisting`·`warnings`를 읽고 경로를 결정(선택 규칙 표 §2.1).
  5. **B0.5~B3** `scan-test-assets --entry "scheduled …"`, `inspect-stack`, `plan-tests --entry-kind scheduled --batch-map`, `dependency-map --entry-kind scheduled --batch-map`, `find-external-calls` → `inspect-batch … --external-calls`, `derive-test-data --dependency-map`.
  6. **B4 코드 생성 규칙** — (1) 클래스명 `{Pascal}ScheduledBlackBoxTest`/`{Pascal}QuartzBlackBoxTest`, `@Execution(CONCURRENT)` + `@ResourceLock("batch:global", READ)`(lock 모드면 테이블 READ_WRITE 추가); (2) 메서드마다 `tid = BatchLauncher.nextTid()` + `try (TestSchema s = TestSchema.create(tid))`; (3) 주입 경로 = `InvokeLauncher.launch(tid, "<FQN#method>" | "quartz:<group.name>", List.of("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofMinutes(2))` → `assertTrue(r.invoke().ok(), r.stderr())` + DB 단언; (4) 프로퍼티 경로 = setup → `try (ScheduledLauncher app = ScheduledLauncher.start(tid, "<file_stem>", List.of("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofSeconds(<recommended_allowance>)))` → `app.awaitDb(s.db(), "<count sql>", n, Duration.ofSeconds(<60 + extra_await_seconds 를 미리 계산한 정수 리터럴>))`(SB3는 리터럴만 인식 — 식을 쓰지 않는다) → exactly-once는 주기 1회분 추가 대기 후 측정; (5) fixedDelay 결정표(§2.2)와 `extra_await_seconds`; (6) 동거 무력화·런타임 가드는 런처가 batch-map에서 읽으므로 테스트가 할 일 없음 — 단 `coexisting`에 하드코딩 창 안 작업이 있으면 프로퍼티 경로 생성 금지(`property_path == "unsupported"`); (7) lockHeld는 주입 전용, 선점 행 SQL은 plan-tests `condition` 그대로(`usingDbTime` 분기); (8) `@Async`면 주입 결과 `invoke().async()` + `awaitDb` 필수; (9) Quartz: `quartz:<group.name>` 대상, 프로퍼티 경로는 `${FIRE_CRON_QUARTZ}`, `quartzJdbcNudge_*`는 `QuartzMeta.awaitTriggerRow → nudgeTrigger → awaitDb`; (10) errorPath는 WireMock `/t/${TID}/` 프리픽스 스텁(1차 규칙); (11) SQL `sql/{file_stem}-setup.sql`(teardown 불필요 — `DROP`), WireMock `wiremock/{file_stem}-{external}-{scenario}.json`; (12) `noInterference_*` 메서드(E2E-S13용, fixture에서만 생성하는 선택 케이스)는 동거 테이블 불변을 단언. 테스트 패턴 발췌(spec §7 세 메서드, 두 번째 인자 `entryStem` 반영).
  7. **B5** `check-test-code --profile scheduled --batch-map … --wiremock-dir … --sql-dir … --internal-package …` → exit 0.
  8. **B6** `run-scheduled-job …`(인자 표 요약, `--batch-parallelism`은 상한 아님) → `assess-coverage --dependency-map` → `assess-mutation`(`--restart-cmd "docker compose -f docker/docker-compose.yml build scheduled scheduled-inject"`, `--test-cmd "python3 … run-scheduled-job … --no-coverage"`).
  9. **진단 힌트** — "호출기 미기동"(injection/loader.path), "스케줄 미발화"(allowance·동거 cron·주입 경로 권장), "관측 창 안에 발화"(시각 회피·주입 경로), `AsyncDrainTimeout`, `SchedulerNotStarted`, "QRTZ_TRIGGERS 에 행 없음"(프리픽스·트리거 빈), exit 4 스키마 잔존(drop 누락), exit 3 precheck 항목.
  10. **한계** — 그레이박스, 프로그램적 등록 작업, `scheduler` 속성, DB 전용 Quartz 트리거, PostgreSQL lock 모드, allowance 환경 의존, 헬퍼 미추적, 같은 run-id 동시 실행 비지원.
  SKILL.md가 인용하는 플래그를 `inspect-batch`/`run-scheduled-job`/`check-test-code`/`plan-tests` `--help`와 대조한다(REQ-155c).

- [ ] **Step 3: 라우팅** — `commands/create.md` 결정표 행 추가/수정: "등재 kind가 `batch_job`/`runner`만 → `generate-batch-tests`", "`scheduled_method`/`quartz_job`만 → `generate-scheduled-tests`", "둘 다 → 배치 → 스케줄 순서, pre-step(compose·DDL·override.jar·probe) 1회", 기존 "사용자에게 확인"·"캐시된 `index.json`은 라우팅 판정에 쓰지 않는다" 유지. `commands/run.md`: "`*ScheduledBlackBoxTest`/`*QuartzBlackBoxTest` → `run-scheduled-job`", "혼합 선택 → `run-batch-job` → `run-scheduled-job` 순차, `--server-dir` 공유로 exec 함께 머지". 1차 지시서 2곳에 포인터 줄.

- [ ] **Step 4: 확인·커밋** — `python3 tests/e2e/scheduled/run_e2e.py --case E2E-S11` → 라우팅·SKILL 부분 PASS(README/plugin 부분 FAIL 예상). `python3 tests/e2e/batch/run_e2e.py --case E2E-B14` 여전히 PASS.

```bash
git add skills/generate-scheduled-tests/SKILL.md commands skills/generate-batch-tests/SKILL.md skills/run-batch-job/SKILL.md
git commit -m "docs(skills): generate-scheduled-tests 지시서 + 슬래시 커맨드 라우팅(scheduled/quartz) (REQ-150, 155, 170)"
```

---

### Task 9: 고정 산출물 생성(LLM 단계) + Docker E2E S1~S10·S13·S14 + `examples/scheduled/`

**REQ-IDs:** REQ-114, 115, 116, 118, 119, 121, 122, 123, 124, 125, 126, 129, 130, 132, 133, 134, 147, 156, 158, 159, 160, 162, 165, 166, 167, 168

**Files:**
- Create: `examples/scheduled/README.md`, `examples/scheduled/docker/{Dockerfile,docker-compose.yml,bbtg-override/{override.jar,src/…},init-db/{00-init-schema.sql,02-shedlock.sql,03-quartz-mysql.sql}}`, `examples/scheduled/src/test/java/com/example/settle/blackbox/{BatchLauncher,BatchMeta,Db,TestSchema,ScheduledLauncher,InvokeLauncher,QuartzMeta,MiniJson,CronEval,WireMockStubs,SettleSchedulerSettleDailyScheduledBlackBoxTest,CleanupSchedulerPurgeExpiredScheduledBlackBoxTest,RateRefresherRefreshScheduledBlackBoxTest,ReportMailerSendAsyncScheduledBlackBoxTest,SettleNightlyQuartzBlackBoxTest,HealthPingQuartzBlackBoxTest,TimeoutDiagnosticTest,LeakDiagnosticTest}.java`, `examples/scheduled/lock-mode/src/test/java/…/SettleSchedulerSettleDailyLockModeScheduledBlackBoxTest.java`, `examples/scheduled/src/test/resources/{junit-platform.properties,sql/*.sql,wiremock/*.json}`, `examples/scheduled/.bbtg/artifacts/{batch-map,dependency-map,test-plan,find-external-calls,test-env(scheduled-startup.json 포함),test-assets,dev-stack,batch-runs,coverage,mutation}/…`
- Modify: `.gitignore`(`!examples/scheduled/.bbtg/`, `!examples/scheduled/.bbtg/**`), `tests/e2e/scheduled/run_e2e.py`(실측 중 발견한 스크립트 결함 수정 — 판정 완화 금지), 요구사항 매트릭스(통과 E2E 행 🟡→🟢)
- 이 task는 **작성자(LLM)가 `generate-scheduled-tests/SKILL.md`를 따라 수행**하는 manual 단계 + `run_e2e.py` 실행이다. 서브에이전트에 맡길 경우 "SKILL.md를 그대로 따르고, 클래스마다 `check-test-code --profile scheduled`를 돌려라; 템플릿은 수정하지 말고(수정이 필요하면 템플릿 원본을 고쳐 재복사) 바이트 동일성을 유지하라"를 지시한다. 오류 처리: `check-test-code` 실패는 SKILL.md 규칙으로 고쳐 재검증(진입점당 최대 3회), 실행 루프(B6) red는 진단 힌트로 고쳐 최대 3회 — 3회 뒤에도 red면 원인을 기록하고 다음 진입점으로 진행한 뒤 보고서의 '발견한 결함'에 남긴다(스킬 결함이면 스킬을 최소 수정하고 별도 커밋).

- [ ] **Step 1: 작업 공간** — `tests/springboot-scheduled`를 세션 scratchpad `bbtg-gen-sched/`에 복사 + `git init`; 포트 13307·9091 비어 있음 확인; 이미지 `mysql:8`/`wiremock/wiremock:3.5.4`/`eclipse-temurin:17-jre` 로컬 존재.
- [ ] **Step 2: Pre-Step** — SKILL.md 3절 그대로. `scheduled-startup.json`의 `recommended_allowance_seconds`(병렬도 4)를 기록해 두고 B4의 리터럴로 쓴다.
- [ ] **Step 3: B0~B3** — 진입점 6종 각각.
- [ ] **Step 4: B4** — 필수 메서드(요구사항 대응): `SettleSchedulerSettleDaily…`: `happyPath_settleDaily_invoke`, `happyPath_settleDaily_property`, `noTarget_settleDaily`, `lockHeld_settleDaily`, `noInterference_settleDaily`(E2E-S13용: 주입 호출 뒤 `RATE_CACHE`·`REPORT` 0행 단언 — compose 환경 변형 없이도 통과하도록 기본 설정에서 단언하고, S13은 변형 compose로 같은 클래스를 다시 돈다); `CleanupSchedulerPurgeExpired…`: `happyPath_purgeExpired_invoke`(EXPIRED 2 + PENDING 1 → 1행 남음), `noTarget_purgeExpired`; `RateRefresherRefresh…`: `happyPath_refresh_invoke`(WireMock 1350 → `RATE_CACHE` 1행), `happyPath_refresh_property`(fixedDelay 결정표 (a)), `errorPath_refresh_rate`(503 → `invoke().error()` + `RATE_CACHE` 0행; `exceptionFqn` 실측값을 단언에 굳힌다); `ReportMailerSendAsync…`: `asyncPath_sendAsync`(`invoke().async()` + `awaitDb(REPORT, 1)`), `happyPath_sendAsync_property`; `SettleNightlyQuartz…`: `quartzHappyPath_nightly_invoke`, `quartzHappyPath_nightly_property`, `quartzJdbcNudge_nightly`(`@Tag("nudge")` — S5 반복용), `triggerStateRestored_nightly`(실행 전후 `QRTZ_TRIGGERS.TRIGGER_STATE` 스냅샷 동일 단언); `HealthPingQuartz…`: `quartzHappyPath_ping_invoke`; `TimeoutDiagnosticTest#propertyPath_timesOut`(`@Tag("diagnostic")`: `ScheduledLauncher.startExact(tid, "settle-scheduler-settle-daily", …, Duration.ofSeconds(1))` + `awaitDb(…, Duration.ofSeconds(8))` → `assertThrows(AssertionError)` 메시지 "스케줄 미발화" + "실측 기동"을 `System.out`에 echo; 컨테이너 부재 확인); `LeakDiagnosticTest`(`@Tag("diagnostic")`: `TestSchema.create` 후 `drop()` 생략 — S14용); `lock-mode/…LockModeScheduledBlackBoxTest`(`inspect-batch --scheduled … --isolation lock` 산출물로 생성, 테이블 READ_WRITE + `batch:global` READ, `TestSchema` 미사용, 기본 스키마 사용 — S14용). `WireMockStubs`는 1차 템플릿 재사용. 총 메서드 ≥ 14(diagnostic·lock-mode 제외).
- [ ] **Step 5: B5** — 8클래스 모두 `check-test-code --profile scheduled` exit 0.
- [ ] **Step 6: B6** — `run-scheduled-job … --test-classes <6클래스> --batch-parallelism 4 --db-admin-user root --db-admin-password root_pass` → green·커버리지 PASS; `assess-coverage`; `assess-mutation`(`SettleScheduler.settleDaily`). 첫 측정 시간 기록(REQ-153 예산 참고).
- [ ] **Step 7: 산출물 고정** — `examples/scheduled/`로 복사(`docker/`, `src/test/`, `.bbtg/artifacts/`, `lock-mode/`), `.gitignore` 예외 2줄, `python3 tools/sanitize_examples.py`, `grep -rn "/Users/\|/private/tmp\|/var/folders" examples/scheduled` 0. `examples/scheduled/README.md`(1차 `examples/batch/README.md` 형식): 전제(Docker, JDK 17, Maven, 포트, MySQL root), 전체 명령(복붙 가능, 생략 없음), 진입점별 케이스 수·결과, `recommended_allowance_seconds`·실측 기동 시간, 커버리지·뮤테이션 수치·소요, `batch-runs/<run>/summary.json`의 `max_concurrency`·평균, 스키마 생성 평균 시간, 라우팅 수행 기록(REQ-150: `SettleScheduler.java` → generate-scheduled-tests, 1차 `SettlementJobConfig.java` → generate-batch-tests, 둘 다 있는 저장소 → 순서), 생성 체크리스트(`REQ-156: 진입점 6종`), 발견한 결함.
- [ ] **Step 8: E2E 전체** — `JAVA_HOME=… python3 tests/e2e/scheduled/run_e2e.py --all --keep` → S1~S10·S13·S14 PASS(S11 README/plugin 부분·S12는 Task 10 뒤 재실행). S5의 nudge flake율과 S6의 스키마 생성 평균을 README·매트릭스 Coverage 줄에 기록. 실패는 원인을 고쳐 고정 산출물을 갱신하고 재실행(판정 완화 금지; 스크립트 결함이면 스크립트 수정 + 사유 기록).
- [ ] **Step 9: 매트릭스** — 통과한 E2E 대응 REQ 행 🟡→🟢(E2E↔REQ 색인 기준), Coverage 줄 갱신(flake율 포함).
- [ ] **Step 10: 커밋**

```bash
git add examples/scheduled .gitignore tests/e2e/scheduled docs/superpowers/requirements
git commit -m "feat(examples): 스케줄 배치 고정 산출물(진입점 6종, 두 경로, lock-mode) + E2E-S1~S10·S13·S14 green 기록"
```

---

### Task 10: 문서·버전·CI 주석 + 최종 회귀 + 매트릭스 100%

**REQ-IDs:** REQ-151, 152, 153, 171, 117d, 155(정적 재확인)

**Files:**
- Modify: `README.md`, `README.en.md`, `.claude-plugin/plugin.json`, `.github/workflows/ci.yml`(주석), 요구사항 매트릭스(최종)

- [ ] **Step 1: red** — `python3 tests/e2e/scheduled/run_e2e.py --case E2E-S11 --case E2E-S12` → S11 README/plugin 부분 FAIL, S12는 selftest 17/17·run_tests 50/50이면 PASS.
- [ ] **Step 2: README KO/EN** — 특징 1줄(`@Scheduled`·Quartz 스케줄 배치 — 주입 호출기 또는 1회 발화 프로퍼티 오버라이드, 테스트별 DB 스키마 격리(MySQL/MariaDB)), **그레이박스 문단**(주입 경로는 bbtg 빈 2개가 SUT 컨텍스트에 들어감; 프로퍼티 경로는 참 블랙박스지만 best-effort), 구조 트리(`run-scheduled-job/`, `generate-scheduled-tests/` + `templates/override/`), 스킬 표 2행, fixture 표 `springboot-scheduled | Spring Boot + @Scheduled/Quartz/ShedLock | MyBatis | Maven`, 검증 수치 40→50케이스·15→17스위트(목록에 두 스킬), 라우팅 결정표 갱신, `examples/scheduled/` 절, 빠른 시작 배치 프롬프트에 스케줄 예시 1개, 한계(`scheduled-inject`, PostgreSQL lock 모드, allowance 환경 의존, `--batch-parallelism` 상한 아님), 설계·요구사항 링크 2개. EN은 같은 내용 영어 + "`examples/scheduled/README.md`·SKILL.md는 한국어" 1줄. E2E-S11이 보는 문구(REQ-151) 전부 포함.
- [ ] **Step 3: `plugin.json`** — `1.3.0`, keywords `scheduled`, `quartz`, `shedlock`, description에 "`@Scheduled`·Quartz 스케줄 배치 포함".
- [ ] **Step 4: `ci.yml` 주석** — "fixture 50케이스", "스킬 selftest 17스위트".
- [ ] **Step 5: 최종 회귀** — `python3 tests/run_tests.py`(50/50), `python3 tests/run_selftests.py`(17/17), no-tree-sitter venv `…/bin/python tests/run_selftests.py`(17/17, SKIP 허용), `python3 -m compileall -q skills tests`, `python3 tests/e2e/scheduled/run_e2e.py --case E2E-S11 --case E2E-S12` PASS, `python3 tests/e2e/batch/run_e2e.py --case E2E-B8 --case E2E-B14 --case docs_check`(1차 정적 케이스 — B8은 "40/40"·"15/15"를 기대하므로 **1차 스크립트의 기대 문자열을 50/50·17/17로 갱신**하고 1차 `docs_check`의 "15"/"40" 검사도 갱신; 1차 요구사항 REQ-037/040 매트릭스 비고에 "2차에서 수치 갱신" 1줄). 요구사항 매트릭스 REQ-151·152·153·171·117·155 🟢, `Coverage: 69/69 green (100%)`(flake율 기록 포함), 각 🟢가 실제 테스트명과 대응하는지 `grep -rn "REQ-1" tests skills examples | wc -l`로 대조.
- [ ] **Step 6: 커밋**

```bash
git add README.md README.en.md .claude-plugin/plugin.json .github/workflows/ci.yml docs/superpowers/requirements tests/e2e/batch/run_e2e.py
git commit -m "docs: 스케줄 배치 README(KO/EN)·plugin 1.3.0·CI 주석, 1차 E2E 수치 갱신, 요구사항 매트릭스 100% (REQ-151, 152, 153, 171)"
```

---

## Self-Review

**1. Spec coverage** — §2.1 선택 규칙·프로브 exit 규칙 → Task 3(paths)·7(probe); §2.2 1회 발화·결정표·동거 무력화·런타임 가드 → Task 3(overrides·property_path)·7(ScheduledLauncher·CronEval)·common_lib(cron_eval); §2.3 오버라이드 7항목·프로브 ①~④ → Task 7; §2.4 nudge → Task 7(QuartzMeta)·9(S5); §3.1 스키마 → Task 0·3; §3.2 표 → Task 3~8; §3.3 관측 → Task 5(plan)·6(SB2)·7; §4.1 → Task 3; §4.2 → Task 7; §4.3 템플릿 8종(+MiniJson·CronEval) → Task 7; §4.4 SB1~SB7 → Task 6; §4.5 compose → Task 4; §4.6 케이스 → Task 5; §4.7 라우팅 → Task 8; §5 격리·락·DB 매트릭스 → Task 4·7·9(S6·S14); §6 데이터 흐름 → Task 8 지시서; §7 패턴 → Task 8·9; §8 에러 → Task 7; §9.1 fixture → Task 1; §9.2 하네스·selftest → Task 1~7; §9.3 E2E S1~S14 → Task 2·9·10; §10 문서 → Task 10; §11 한계 → Task 8·10; §12 추적표 #0~#10 → Task 0~10. REQ-101~171 중 Could(154·161) 제외 전부 어느 Task의 REQ-IDs에 있다(REQ-109·110·163·164 → Task 3; 144a·b → Task 0; 144c → Task 5; 148 → Task 7).

**2. Placeholder scan** — 금지 패턴 없음. Java 소스는 부록 B(전문), E2E S4~S14는 부록 C(전문)가 정본이고 본문 산문은 요약이다. Task 9는 LLM 수행 단계라 산문이지만 메서드·단언·파일이 열거돼 있다.

**3. Type consistency** — `ScheduledLauncher.start(tid, entryStem, extraArgs, Duration)`(Task 7) ↔ spec §4.3 ↔ Task 6 SB 정규식(`ScheduledLauncher.start(`) ↔ Task 8 패턴 ↔ Task 2 E2E 기대 일치. `InvokeLauncher.launch(tid, target, extraArgs, Duration)`·`Result.invoke()`·`Invoke{ok,error(),exceptionFqn,message,durationMs,async,drainedMs}` ↔ REQ-127 ↔ SB2 마커. `TestSchema.create/db()/hostJdbcUrl()/containerJdbcUrl()/drop()/close()` ↔ SB4 정규식 ↔ Task 8. batch-map 키(`trigger.{kind,property,paths,prefer,property_path,overrides,zone,zone_property,extra_await_seconds,unsupported_reason}`, `start_method.{class,method,async,transactional}`, `shedlock.{name,using_db_time,datasource}`, `quartz.{job_key,trigger_key,cron_property,table_prefix,job_class,job_class_kind}`, `isolation.{mode,supported,ddl_strategy}`, `coexisting[].{kind,name,trigger,cron,zone}`) ↔ Task 0 `load_batch_map` ↔ Task 1 체커 ↔ Task 3 산출 ↔ Task 5 plan-tests ↔ Task 7 런처(`MiniJson`) 일치. sys props(`test.scheduled.{service,inject-service,launcher-class,startup-allowance,max-await-seconds,batch-map-dir,quartz-on-classpath}`, `test.schema.{base,ddl,registry,ddl-strategy,container-url,grant}`, `test.db.admin.*`) ↔ Task 7 Python·Java 양쪽 일치. `BBTG_INVOKE` 키(`target,result,durationMs,exception,message,async,drainedMs`) ↔ `parseInvoke`. 프로브 파일 7필드 ↔ Task 2 S1 ↔ Task 3 `injection`. compose 서비스명 `scheduled`/`scheduled-inject` ↔ Task 4·7·8. 하네스 케이스 id 10개 ↔ 요구사항 부록 A.

**4. Review Focus** — 5항목 모두 소유 task에 명시된 체크가 있다: (1) Task 3 `REQ-102d`+`REQ-108b`(Dual 스니펫); (2) Task 7 `REQ-121b/f/g`; (3) Task 7 `REQ-126f`+`REQ-127b`; (4) Task 7 `REQ-130g`; (5) Task 3 `REQ-104e`(OrphanJob 스니펫).

## Execution Handoff

실행 방식: **Subagent-driven**(`superpowers:subagent-driven-development`). 이유 — 11개 task가 batch-map JSON 스키마·템플릿 시그니처·sys prop 이름으로 서로 맞물리고, Java 템플릿(SUT 프로세스 안에서 도는 오버라이드 포함)은 결함이 사용자 테스트 스위트에 그대로 배포되므로 task마다 신선한 스펙 준수 리뷰어가 인터페이스 드리프트를 잡아야 한다. 사용자는 2026-10-16/17에 "이후 결정은 권장안으로 진행, E2E까지 완료 후 보고"로 실행 방식 선택을 위임했다. Task 9는 Docker·JDK가 있는 로컬에서만 가능하다.

---

## 부록 A. 생성 산출물 매니페스트와 sys prop 표 (단일 정본)

### A.1 템플릿 매니페스트

| 구분 | 파일 | 패키지 | 복사 대상 |
|---|---|---|---|
| 같은 패키지 지원 클래스(10종, `package ${PACKAGE};`) | `BatchLauncher.java`, `BatchMeta.java`, `Db.java`(1차 `generate-batch-tests/templates/`, **static API 불변**), `SchemaDb.java`(인스턴스 JDBC 헬퍼 — `TestSchema.db()`가 돌려줌), `TestSchema.java`, `ScheduledLauncher.java`, `InvokeLauncher.java`, `QuartzMeta.java`, `MiniJson.java`, `CronEval.java`(`generate-scheduled-tests/templates/`) | 테스트 패키지로 치환 | `src/test/java/<pkg>/` |
| 오버라이드 jar 소스(4종, **고정 패키지 `io.bbtg.override`**, 치환 없음) | `BbtgOverrideConfig.java`, `NoopTaskScheduler.java`, `InvokeRunner.java`, `QuartzTriggerRunner.java`(`generate-scheduled-tests/templates/override/io/bbtg/override/`) | `io.bbtg.override` | `docker/bbtg-override/src/io/bbtg/override/` → `override.jar` |
| 같은 패키지 템플릿(WireMock 이 필요할 때만, 10종과 별도) | `WireMockStubs.java`(`generate-scheduled-tests/templates/`, 최종 문서 정비에서 추가 — 예제 사본에서 첫 줄만 `package ${PACKAGE};` 로 치환) | 테스트 패키지로 치환 | `src/test/java/<pkg>/` |
| LLM 생성 | 테스트 클래스, `sql/*.sql`, `wiremock/*.json` | 테스트 패키지 | — |

Global Constraints의 "`package ${PACKAGE};` 1행" 규칙은 **지원 클래스 10종**에만 적용된다. 오버라이드 소스는 `spring.main.sources=io.bbtg.override.BbtgOverrideConfig`로 FQN이 고정돼 있으므로 패키지를 바꾸지 않는다. 지원 범위: Spring Boot 3.x · Spring Framework 6.x · JDK 17+(그 밖은 `inspect-batch`가 `injection.supported=false, reason="Boot 3.x/Spring 6 미만"` 경고).

### A.2 sys prop 표 (Python 실행기가 생산, Java 템플릿이 소비)

| 이름 | 타입/기본 | 생산자 | 소비자 |
|---|---|---|---|
| `test.db.url/user/password` | 1차 | run-scheduled-job | `Db`, `TestSchema`(앱 사용자) |
| `test.db.admin.url/user/password` | `--db-url`/`--db-admin-*` | run-scheduled-job | `TestSchema.adminConnection` |
| `test.run.id`, `test.batch.launch-argv`, `test.batch.jacoco-opts`, `test.batch.run-dir`, `test.batch.jacoco-output-dir`, `test.batch.docker-bin` | 1차 | run-scheduled-job | `BatchLauncher`·`ScheduledLauncher`·`InvokeLauncher` |
| `test.scheduled.service` | `scheduled` | run-scheduled-job | `ScheduledLauncher.dockerCommand` |
| `test.scheduled.inject-service` | `scheduled-inject` | run-scheduled-job | `InvokeLauncher.buildCommand` |
| `test.scheduled.launcher-class` | `prepare-test-env` 값 | run-scheduled-job | (기록용·진단 메시지) |
| `test.scheduled.startup-allowance` | 초, 산식 계산값 | run-scheduled-job | `ScheduledLauncher.effectiveAllowance`(리터럴과 max) |
| `test.scheduled.max-await-seconds` | `600` | run-scheduled-job(`--max-await-seconds`, 기본 600) | 런타임 가드 관측 창 |
| `test.scheduled.batch-map-dir` | `.bbtg/artifacts/batch-map` | run-scheduled-job | `ScheduledLauncher.entry(entryStem)` |
| `test.scheduled.coexisting-crons` | `<name>=<cron>[@zone][;…]`, 선택(E2E-S13·selftest 주입용; batch-map `coexisting`과 병합). cron 7필드 = Quartz 방언, `-` = 가드 대상 아님, 형식 오류(이름·cron 누락, 필드 수 ≠ 6·7, zone 해석 불가) = 항목을 밝힌 `AssertionError` (최종 리뷰 Fix) | 호출자 `-D` | `ScheduledLauncher.guardCoexisting` |
| `test.scheduled.quartz-on-classpath` | `true|false`(prepare-test-env `quartz.present`) | run-scheduled-job | `InvokeLauncher`(`--spring.quartz.auto-startup=false` 부착 여부) |
| `test.schema.base` | `settledb`(DB URL의 DB명) | run-scheduled-job | `TestSchema.schemaName` |
| `test.schema.ddl` | 쉼표 구분 파일 목록 | run-scheduled-job(`prepare-test-env isolation.db_per_test.ddl_files`) | `TestSchema.applyDdl` |
| `test.schema.ddl-strategy` | `files|app_migration` | run-scheduled-job | `TestSchema.applyDdl` |
| `test.schema.registry` | `batch-runs/<run_id>/schemas.txt` | run-scheduled-job | `TestSchema.registry` |
| `test.schema.container-url` | `jdbc:mysql://db:3306/<base>` | run-scheduled-job | `TestSchema.containerJdbcUrl` |
| `test.schema.dialect` | `mysql`(selftest `h2`) | run-scheduled-job(DB type) | `TestSchema`(CREATE/DROP/USE 구문·already-exists 코드) |
| `test.schema.grant` | `true`(selftest `false`) | run-scheduled-job | `TestSchema.create` |
| `test.schema.connect-timeout-ms` | (미설정 = 드라이버 기본) | selftest | `TestSchema`/`SchemaDb` 접속 |
| `test.schema.trace` | `false` | selftest | `TestSchema` 단계 추적 출력 |
| `test.schema.pause-before-create-ms` | `0`(selftest 크래시 시험) | selftest | `TestSchema.create` |

## 부록 B. Java 소스 전문 (Task 7)

### B.1 `MiniJson.java`

```java
package ${PACKAGE};

import java.util.*;

/** 의존성 없는 최소 JSON 파서 — 객체/배열/문자열/숫자/불리언/null. batch-map 읽기 전용. */
final class MiniJson {
    private final String s; private int i;
    private MiniJson(String s) { this.s = s; }
    static Map<String, Object> parse(String json) { MiniJson p = new MiniJson(json); Object v = p.value(); if (!(v instanceof Map)) throw new IllegalArgumentException("JSON 객체가 아님"); return map(v); }
    @SuppressWarnings("unchecked") static Map<String, Object> map(Object o) { return o instanceof Map ? (Map<String, Object>) o : Collections.emptyMap(); }
    @SuppressWarnings("unchecked") static List<Object> list(Object o) { return o instanceof List ? (List<Object>) o : Collections.emptyList(); }
    static String str(Object o) { return o == null ? null : String.valueOf(o); }
    private void ws() { while (i < s.length() && Character.isWhitespace(s.charAt(i))) i++; }
    private Object value() {
        ws(); char c = s.charAt(i);
        if (c == '{') { i++; Map<String, Object> m = new LinkedHashMap<>(); ws(); if (s.charAt(i) == '}') { i++; return m; }
            while (true) { ws(); String k = string(); ws(); expect(':'); m.put(k, value()); ws(); if (s.charAt(i) == ',') { i++; continue; } expect('}'); return m; } }
        if (c == '[') { i++; List<Object> l = new ArrayList<>(); ws(); if (s.charAt(i) == ']') { i++; return l; }
            while (true) { l.add(value()); ws(); if (s.charAt(i) == ',') { i++; continue; } expect(']'); return l; } }
        if (c == '"') return string();
        if (s.startsWith("true", i)) { i += 4; return Boolean.TRUE; }
        if (s.startsWith("false", i)) { i += 5; return Boolean.FALSE; }
        if (s.startsWith("null", i)) { i += 4; return null; }
        int st = i; while (i < s.length() && "+-0123456789.eE".indexOf(s.charAt(i)) >= 0) i++;
        String num = s.substring(st, i); return num.contains(".") || num.contains("e") || num.contains("E") ? (Object) Double.parseDouble(num) : (Object) Long.parseLong(num);
    }
    private String string() {
        expect('"'); StringBuilder b = new StringBuilder();
        while (true) { char c = s.charAt(i++);
            if (c == '"') return b.toString();
            if (c != '\\') { b.append(c); continue; }
            char e = s.charAt(i++);
            switch (e) { case 'n': b.append('\n'); break; case 't': b.append('\t'); break; case 'r': b.append('\r'); break; case 'b': b.append('\b'); break; case 'f': b.append('\f'); break;
                case 'u': b.append((char) Integer.parseInt(s.substring(i, i + 4), 16)); i += 4; break; default: b.append(e); } }
    }
    private void expect(char c) { ws(); if (s.charAt(i) != c) throw new IllegalArgumentException("JSON 구문 오류 @" + i + ": '" + c + "' 기대, '" + s.charAt(i) + "'"); i++; }
}
```

### B.2 `CronEval.java` (`common_lib/cron_eval.py`와 동일 알고리즘)

```java
package ${PACKAGE};

import java.time.*;
import java.util.*;

/** Spring 6필드(초 분 시 일 월 요일) / Quartz 6~7필드(마지막 연도 선택, 요일 1=SUN) cron 의 다음 발화 시각. 미지원 문법(L W # 등) → Unsupported. */
final class CronEval {
    static final class Unsupported extends IllegalArgumentException { Unsupported(String m) { super(m); } }
    private static final Map<String, Integer> DOW = Map.of("SUN", 0, "MON", 1, "TUE", 2, "WED", 3, "THU", 4, "FRI", 5, "SAT", 6);
    private static final List<String> MON = List.of("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC");
    private static final int[][] RANGES = {{0, 59}, {0, 59}, {0, 23}, {1, 31}, {1, 12}, {0, 7}};

    private CronEval() {}

    static Instant nextFire(String cron, Instant now, ZoneId zone) { return nextFire(cron, now, zone, "spring"); }

    /** dialect: "spring" | "quartz". Quartz 는 7번째 연도 필드를 허용하고 요일 1..7 = SUN..SAT. 반환 null = 1년 안에 없음. */
    static Instant nextFire(String cron, Instant now, ZoneId zone, String dialect) {
        String[] f = cron.trim().split("\\s+");
        boolean quartz = "quartz".equals(dialect);
        Set<Integer> years = null;
        if (quartz && f.length == 7) { years = expand(f[6], 1970, 2099, Map.of(), false); f = Arrays.copyOf(f, 6); }
        if (f.length != 6) throw new Unsupported("6필드 cron 이 아님: " + cron);
        List<Set<Integer>> sets = new ArrayList<>();
        for (int k = 0; k < 6; k++) {
            Map<String, Integer> names = k == 4 ? monthNames() : k == 5 ? DOW : Map.of();
            Set<Integer> v = expand(f[k], RANGES[k][0], RANGES[k][1], names, k == 5);
            if (k == 5 && quartz) { Set<Integer> shifted = new HashSet<>(); for (int d : v) shifted.add(f[5].matches(".*[A-Za-z].*") ? d : (d - 1 + 7) % 7); v = shifted; }   // Quartz 숫자 요일 1=SUN → 0
            sets.add(v);
        }
        ZonedDateTime t = now.atZone(zone).plusSeconds(1).withNano(0), end = t.plusDays(366);
        while (t.isBefore(end)) {
            if (years != null && !years.contains(t.getYear())) { t = t.withDayOfYear(1).plusYears(1).truncatedTo(java.time.temporal.ChronoUnit.DAYS); continue; }
            if (!sets.get(4).contains(t.getMonthValue())) { t = t.withDayOfMonth(1).plusMonths(1).truncatedTo(java.time.temporal.ChronoUnit.DAYS); continue; }
            if (!sets.get(3).contains(t.getDayOfMonth()) || !sets.get(5).contains(t.getDayOfWeek().getValue() % 7)) { t = t.plusDays(1).truncatedTo(java.time.temporal.ChronoUnit.DAYS); continue; }
            if (!sets.get(2).contains(t.getHour())) { t = t.plusHours(1).truncatedTo(java.time.temporal.ChronoUnit.HOURS); continue; }
            if (!sets.get(1).contains(t.getMinute())) { t = t.plusMinutes(1).truncatedTo(java.time.temporal.ChronoUnit.MINUTES); continue; }
            if (!sets.get(0).contains(t.getSecond())) { t = t.plusSeconds(1); continue; }
            return t.toInstant();
        }
        return null;
    }

    private static Map<String, Integer> monthNames() { Map<String, Integer> m = new HashMap<>(); for (int k = 0; k < 12; k++) m.put(MON.get(k), k + 1); return m; }

    static Set<Integer> expand(String field, int lo, int hi, Map<String, Integer> names, boolean dow) {
        Set<Integer> out = new HashSet<>();
        for (String part : field.split(",")) {
            String p = part.toUpperCase();
            for (String n : names.keySet()) p = p.replace(n, String.valueOf(names.get(n)));   // 이름 → 숫자 치환 후에 L/W/# 검사 (WED·JUL 오탐 방지)
            if (p.matches(".*[LW#].*")) throw new Unsupported("미지원 cron 문법: " + part);
            int step = 1;
            if (p.contains("/")) { String[] sp = p.split("/", 2); p = sp[0]; step = parseInt(sp[1], part); if (step <= 0) throw new Unsupported("step 0: " + part); }
            int a, b;
            if (p.equals("*") || p.equals("?")) { a = lo; b = hi; }
            else if (p.contains("-")) { String[] r = p.split("-", 2); a = parseInt(r[0], part); b = parseInt(r[1], part); }
            else { a = parseInt(p, part); b = step > 1 ? hi : a; }
            if (a < lo || b > hi || a > b) throw new Unsupported("범위 밖: " + part);
            for (int v = a; v <= b; v += step) out.add(dow && v == 7 ? 0 : v);
        }
        return out;
    }

    private static int parseInt(String tok, String part) { try { return Integer.parseInt(tok); } catch (NumberFormatException e) { throw new Unsupported("미지원 cron 토큰: " + part); } }
}
```

`common_lib/cron_eval.py`도 같은 규칙으로 고친다: 이름 치환 **후** `[LW#]` 검사, `step <= 0`·범위 밖·정수 변환 실패 → `CronUnsupported`, `dialect="quartz"`(7필드 연도, 숫자 요일 1=SUN). `coexisting[]` 항목에 `cron_dialect: "spring"|"quartz"`를 `inspect-batch`가 기록한다(Quartz 트리거의 cron은 `quartz`).

### B.3 `QuartzMeta.java`

```java
package ${PACKAGE};

import java.sql.SQLException;
import java.time.Duration;
import java.time.Instant;
import java.util.List;

/** Quartz JDBC JobStore 관측·트리거 조정 (spec §2.4). 단언 근거는 업무 DB — FIRED_TRIGGERS 는 보조. */
final class QuartzMeta {
    private QuartzMeta() {}

    static String[] key(String triggerKey) { int d = triggerKey.indexOf('.'); return new String[]{triggerKey.substring(0, d), triggerKey.substring(d + 1)}; }

    static void awaitTriggerRow(SchemaDb db, String prefix, String triggerKey, Duration timeout) throws SQLException, InterruptedException {
        String[] k = key(triggerKey); Instant deadline = Instant.now().plus(timeout);
        while (Instant.now().isBefore(deadline)) {
            String state = db.string("SELECT TRIGGER_STATE FROM " + prefix + "TRIGGERS WHERE TRIGGER_GROUP = ? AND TRIGGER_NAME = ?", k[0], k[1]);
            if ("WAITING".equals(state)) return;
            Thread.sleep(500);
        }
        throw new AssertionError("QRTZ_TRIGGERS 에 " + triggerKey + " 행 없음(또는 WAITING 아님) — 트리거 빈/프리픽스(" + prefix + ") 확인");
    }

    /** NEXT_FIRE_TIME 을 now 로 당긴다. WAITING 행이 0건이면 1초 뒤 재시도(최대 5회). 갱신 행 수 반환. */
    static int nudgeTrigger(SchemaDb db, String prefix, String triggerKey) throws SQLException, InterruptedException {
        String[] k = key(triggerKey);
        for (int attempt = 1; attempt <= 5; attempt++) {
            int n = db.update("UPDATE " + prefix + "TRIGGERS SET NEXT_FIRE_TIME = ? WHERE TRIGGER_GROUP = ? AND TRIGGER_NAME = ? AND TRIGGER_STATE = 'WAITING'", System.currentTimeMillis(), k[0], k[1]);
            if (n > 0) return n;
            Thread.sleep(1_000);
        }
        return 0;
    }

    static List<String> firedTriggers(SchemaDb db, String prefix) throws SQLException, InterruptedException { return db.strings("SELECT TRIGGER_NAME FROM " + prefix + "FIRED_TRIGGERS"); }
}
```

### B.4 `NoopTaskScheduler.java`

```java
package io.bbtg.override;

import java.time.*;
import java.util.concurrent.*;
import org.springframework.scheduling.TaskScheduler;
import org.springframework.scheduling.Trigger;

/** 어떤 작업도 실행하지 않는 TaskScheduler — ScheduledTaskRegistrar.setScheduler 로만 주입(빈 등록 금지). */
public final class NoopTaskScheduler implements TaskScheduler {
    private static final class Never<V> implements ScheduledFuture<V> {
        public long getDelay(TimeUnit u) { return Long.MAX_VALUE; } public int compareTo(Delayed o) { return 0; }
        public boolean cancel(boolean b) { return true; } public boolean isCancelled() { return true; } public boolean isDone() { return false; }
        public V get() { throw new CancellationException("bbtg no-op scheduler"); } public V get(long t, TimeUnit u) { throw new CancellationException("bbtg no-op scheduler"); }
    }
    @Override public ScheduledFuture<?> schedule(Runnable task, Trigger trigger) { return new Never<>(); }
    @Override public ScheduledFuture<?> schedule(Runnable task, Instant startTime) { return new Never<>(); }
    @Override public ScheduledFuture<?> scheduleAtFixedRate(Runnable task, Instant startTime, Duration period) { return new Never<>(); }
    @Override public ScheduledFuture<?> scheduleAtFixedRate(Runnable task, Duration period) { return new Never<>(); }
    @Override public ScheduledFuture<?> scheduleWithFixedDelay(Runnable task, Instant startTime, Duration delay) { return new Never<>(); }
    @Override public ScheduledFuture<?> scheduleWithFixedDelay(Runnable task, Duration delay) { return new Never<>(); }
}
```

(Spring 6의 `Date`/`long` 기반 기본 메서드는 default 구현이 위 `Instant`/`Duration` 메서드로 위임한다.)

### B.5 `InvokeRunner.java`

```java
package io.bbtg.override;

import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.util.*;
import java.util.concurrent.*;
import org.springframework.aop.framework.AopProxyUtils;
import org.springframework.aop.support.AopUtils;
import org.springframework.context.ConfigurableApplicationContext;
import org.springframework.scheduling.annotation.Async;
import org.springframework.scheduling.concurrent.ThreadPoolTaskExecutor;
import org.springframework.scheduling.concurrent.ThreadPoolTaskScheduler;
import org.springframework.util.ReflectionUtils;

/** 대상 빈의 메서드를 1회 호출하고 결과를 BBTG_INVOKE 한 줄로 만든다 (spec §2.3 규칙 4·5). */
public final class InvokeRunner {
    public static final class Outcome {
        public final boolean ok; final String target, exception, message; final long durationMs, drainedMs; final boolean async;
        Outcome(boolean ok, String target, String exception, String message, long durationMs, boolean async, long drainedMs) { this.ok = ok; this.target = target; this.exception = exception; this.message = message; this.durationMs = durationMs; this.async = async; this.drainedMs = drainedMs; }
        public static Outcome ok(String target, long ms, boolean async, long drained) { return new Outcome(true, target, null, null, ms, async, drained); }
        public static Outcome error(String target, String exception, String message, long ms) { return new Outcome(false, target, exception, message, ms, false, 0); }
        public String line() {
            StringBuilder b = new StringBuilder("BBTG_INVOKE target=").append(target).append(" result=").append(ok ? "OK" : "ERROR").append(" durationMs=").append(durationMs);
            if (!ok) b.append(" exception=").append(exception).append(" message=").append(oneLine(message));
            if (async) b.append(" async=true drainedMs=").append(drainedMs);
            return b.toString();
        }
        static String oneLine(String m) { return m == null ? "" : m.replaceAll("[\\r\\n=]+", " ").trim(); }
    }

    private InvokeRunner() {}

    public static Outcome run(ConfigurableApplicationContext ctx, String target, long timeoutMs) {
        long t0 = System.currentTimeMillis();
        int hash = target.indexOf('#');
        if (hash < 0) return Outcome.error(target, "InvalidTarget", "FQN#method 형식이 아님", 0);
        String fqn = target.substring(0, hash), methodName = target.substring(hash + 1);
        try {
            Object bean = findBean(ctx, fqn);
            Class<?> targetClass = AopProxyUtils.ultimateTargetClass(bean);
            Method m = ReflectionUtils.findMethod(targetClass, methodName);
            if (m == null) throw new NoSuchMethodException(fqn + "#" + methodName);
            Object receiver = bean;
            if (AopUtils.isJdkDynamicProxy(bean)) {                                  // JDK 프록시: 인터페이스 메서드로 호출 (구현 Method 는 프록시에 적용 불가)
                Method ifaceMethod = null;
                for (Class<?> itf : AopProxyUtils.proxiedUserInterfaces(bean)) { ifaceMethod = ReflectionUtils.findMethod(itf, methodName); if (ifaceMethod != null) break; }
                if (ifaceMethod == null) return Outcome.error(target, "MethodNotOnInterface", "JDK 프록시 빈의 비공개 메서드는 호출할 수 없음 — 메서드를 인터페이스에 노출하거나 CGLIB 프록시 사용", System.currentTimeMillis() - t0);
                m = ifaceMethod;
            } else if (!java.lang.reflect.Modifier.isPublic(m.getModifiers()) && AopUtils.isAopProxy(bean)) {
                receiver = AopProxyUtils.getSingletonTarget(bean);                      // 비공개 메서드는 CGLIB 프록시를 거칠 수 없다 — 대상 객체에 직접 (어드바이스 미적용, 라인에 note)
            }
            ReflectionUtils.makeAccessible(m);
            boolean async = m.isAnnotationPresent(Async.class) || targetClass.isAnnotationPresent(Async.class);
            Object ret = m.invoke(receiver);
            long drained = 0;
            if (async) {
                if (ret instanceof Future) { ((Future<?>) ret).get(timeoutMs, TimeUnit.MILLISECONDS); }
                drained = drain(ctx, timeoutMs);
            }
            return Outcome.ok(target, System.currentTimeMillis() - t0, async, drained);
        } catch (InvocationTargetException ite) {
            Throwable c = ite.getCause() == null ? ite : ite.getCause();
            return Outcome.error(target, c.getClass().getName(), c.getMessage(), System.currentTimeMillis() - t0);
        } catch (TimeoutException te) {
            return Outcome.error(target, "AsyncDrainTimeout", "비동기 작업이 " + timeoutMs + "ms 안에 끝나지 않음", System.currentTimeMillis() - t0);
        } catch (Exception e) {
            return Outcome.error(target, e.getClass().getName(), e.getMessage(), System.currentTimeMillis() - t0);
        }
    }

    static Object findBean(ConfigurableApplicationContext ctx, String fqn) throws ClassNotFoundException {
        for (Object bean : ctx.getBeansOfType(Object.class).values())
            if (AopProxyUtils.ultimateTargetClass(bean).getName().equals(fqn)) return bean;      // CGLIB·JDK 프록시 모두 대상 클래스로 식별
        return ctx.getBean(Class.forName(fqn));                                                        // 없으면 NoSuchBeanDefinitionException 그대로
    }

    /** Spring 실행기 드레인: taskCount == completedTaskCount && 큐 비어 있음이 연속 2회 — activeCount 기반의 경쟁(큐에서 뺐지만 아직 active 미표시) 회피. */
    static long drain(ConfigurableApplicationContext ctx, long timeoutMs) throws TimeoutException, InterruptedException {
        long t0 = System.currentTimeMillis(); int quiet = 0;
        List<ThreadPoolExecutor> pools = new ArrayList<>();
        for (ThreadPoolTaskExecutor e : ctx.getBeansOfType(ThreadPoolTaskExecutor.class).values()) pools.add(e.getThreadPoolExecutor());
        for (ThreadPoolTaskScheduler s : ctx.getBeansOfType(ThreadPoolTaskScheduler.class).values()) pools.add(s.getScheduledThreadPoolExecutor());
        while (System.currentTimeMillis() - t0 < timeoutMs) {
            boolean idle = true;
            for (ThreadPoolExecutor p : pools) if (p.getTaskCount() != p.getCompletedTaskCount() || !p.getQueue().isEmpty()) idle = false;
            if (idle && ++quiet >= 2) return System.currentTimeMillis() - t0;
            if (!idle) quiet = 0;
            Thread.sleep(100);
        }
        throw new TimeoutException();
    }
}
```

### B.6 `QuartzTriggerRunner.java`

```java
package io.bbtg.override;

import java.util.*;
import java.util.concurrent.*;
import org.quartz.*;
import org.quartz.impl.matchers.GroupMatcher;
import org.quartz.impl.matchers.KeyMatcher;
import org.quartz.listeners.JobListenerSupport;
import org.springframework.context.ConfigurableApplicationContext;

/** Quartz Job 1회 실행: NORMAL 트리거만 개별 pause → start → triggerJob → jobWasExecuted 대기 → 자기가 멈춘 트리거만 resume (spec §2.3 규칙 2·6). */
public final class QuartzTriggerRunner {
    private QuartzTriggerRunner() {}

    public static InvokeRunner.Outcome run(ConfigurableApplicationContext ctx, String jobKeyStr, long timeoutMs) {
        long t0 = System.currentTimeMillis();
        String target = "quartz:" + jobKeyStr;
        int d = jobKeyStr.indexOf('.');
        JobKey jobKey = new JobKey(jobKeyStr.substring(d + 1), jobKeyStr.substring(0, d));
        List<TriggerKey> paused = new ArrayList<>();
        Scheduler s;
        try { s = ctx.getBean(Scheduler.class); } catch (Exception e) { return InvokeRunner.Outcome.error(target, e.getClass().getName(), e.getMessage(), 0); }
        Runnable restore = () -> { for (TriggerKey k : paused) { try { s.resumeTrigger(k); } catch (SchedulerException ignored) { } } };
        Thread hook = new Thread(restore, "bbtg-quartz-restore");
        try {
            for (TriggerKey k : s.getTriggerKeys(GroupMatcher.anyTriggerGroup())) {
                if (s.getTriggerState(k) == Trigger.TriggerState.NORMAL) { s.pauseTrigger(k); paused.add(k); }     // 사전 PAUSED 는 그대로 (REQ-124c)
            }
            Runtime.getRuntime().addShutdownHook(hook);
            if (!s.isStarted()) s.start();
            if (!s.isStarted()) return InvokeRunner.Outcome.error(target, "SchedulerNotStarted", "scheduler.start() 후에도 isStarted()=false", System.currentTimeMillis() - t0);
            CountDownLatch latch = new CountDownLatch(1);
            JobExecutionException[] failure = new JobExecutionException[1];
            s.getListenerManager().addJobListener(new JobListenerSupport() {
                @Override public String getName() { return "bbtg-" + System.nanoTime(); }
                @Override public void jobWasExecuted(JobExecutionContext c, JobExecutionException e) { failure[0] = e; latch.countDown(); }
            }, KeyMatcher.keyEquals(jobKey));
            s.triggerJob(jobKey);
            if (!latch.await(timeoutMs, TimeUnit.MILLISECONDS)) return InvokeRunner.Outcome.error(target, "QuartzListenerTimeout", "jobWasExecuted 미도달 " + timeoutMs + "ms", System.currentTimeMillis() - t0);
            if (failure[0] != null) { Throwable c = failure[0].getCause() == null ? failure[0] : failure[0].getCause(); return InvokeRunner.Outcome.error(target, "org.quartz.JobExecutionException", c.getClass().getSimpleName() + ": " + c.getMessage(), System.currentTimeMillis() - t0); }
            return InvokeRunner.Outcome.ok(target, System.currentTimeMillis() - t0, false, 0);
        } catch (Exception e) {
            return InvokeRunner.Outcome.error(target, e.getClass().getName(), e.getMessage(), System.currentTimeMillis() - t0);
        } finally {
            restore.run();                                                                  // 성공·예외·타임아웃 모두 복원 (REQ-124c·d)
            try { Runtime.getRuntime().removeShutdownHook(hook); } catch (IllegalStateException ignored) { }
        }
    }
}
```

### B.7 `BbtgOverrideConfig.java` 보완 — exit hook

```java
    /** selftest 가 System.exit 대신 코드만 캡처하도록 바꿀 수 있는 종료 훅. */
    public static volatile java.util.function.IntConsumer EXIT_HOOK = System::exit;
    …
        if (exit) { int code = o.ok ? 0 : 1; EXIT_HOOK.accept(org.springframework.boot.SpringApplication.exit(ctx, () -> code)); }
```

### B.8 `TestSchema` dialect 보완

```java
    static final String DIALECT = System.getProperty("test.schema.dialect", "mysql");
    static String createSql(String n) { return "h2".equals(DIALECT) ? "CREATE SCHEMA \"" + n + "\"" : "CREATE DATABASE `" + n + "`"; }
    static String dropSql(String n) { return "h2".equals(DIALECT) ? "DROP SCHEMA IF EXISTS \"" + n + "\" CASCADE" : "DROP DATABASE IF EXISTS `" + n + "`"; }
    static String useSql(String n) { return "h2".equals(DIALECT) ? "SET SCHEMA \"" + n + "\"" : "USE `" + n + "`"; }
    static boolean alreadyExists(SQLException e) { return "h2".equals(DIALECT) ? e.getErrorCode() == 90078 : e.getErrorCode() == 1007; }   // MySQL 1007 ER_DB_CREATE_EXISTS 만 (HY000 전반은 아님)
    static boolean grantEnabled() { return Boolean.parseBoolean(System.getProperty("test.schema.grant", "true")); }
    …
        registry("+" + name);
        long pause = Long.parseLong(System.getProperty("test.schema.pause-before-create-ms", "0"));
        if (pause > 0) Thread.sleep(pause);                                       // selftest 크래시 시험: 예약 뒤 kill -9 → '+' 만 남아야 한다 (REQ-130a)
```

`create`의 `CREATE DATABASE`·`GRANT`(`grantEnabled()`일 때만)·`DROP IF EXISTS`·`USE`를 위 함수로 바꾼다. `rewriteDb`는 `jdbc:h2:` URL이면 `;SCHEMA=<name>` 부착.

### B.9 `ScheduledLauncher` 보완 — 동거 cron 입력 병합·zone·로그 헬퍼

```java
    /** batch-map coexisting + sys prop test.scheduled.coexisting-crons("<name>=<cron>[@zone][;…]") 병합 → 가드 입력. */
    static List<String[]> coexistingCrons(Map<String, Object> entry) {
        List<String[]> out = new ArrayList<>();                      // {name, cron, zone, dialect}
        for (Object o : MiniJson.list(entry.get("coexisting"))) {
            Map<String, Object> c = MiniJson.map(o);
            if (c.get("cron") != null && String.valueOf(c.get("trigger")).endsWith("hardcoded"))
                out.add(new String[]{MiniJson.str(c.get("name")), MiniJson.str(c.get("cron")), c.get("zone") == null ? "UTC" : MiniJson.str(c.get("zone")), c.get("cron_dialect") == null ? "spring" : MiniJson.str(c.get("cron_dialect"))});
        }
        for (String item : System.getProperty("test.scheduled.coexisting-crons", "").split(";")) {
            if (item.isBlank()) continue;
            int eq = item.indexOf('='); String name = item.substring(0, eq); String rest = item.substring(eq + 1);
            int at = rest.lastIndexOf('@'); String cron = at > 0 ? rest.substring(0, at) : rest; String zone = at > 0 ? rest.substring(at + 1) : "UTC";
            out.add(new String[]{name, cron, zone, cron.trim().split("\\s+").length == 7 ? "quartz" : "spring"});
        }
        return out;
    }
    static void guardCoexisting(Map<String, Object> entry, Instant now, long windowSeconds) {
        for (String[] c : coexistingCrons(entry)) {
            Instant nf;
            try { nf = CronEval.nextFire(c[1], now, ZoneId.of(c[2]), c[3]); }
            catch (CronEval.Unsupported u) { throw new AssertionError("동거 하드코딩 cron " + c[0] + "=" + c[1] + " 미지원 cron 문법 — 보수적으로 발화 가능으로 처리 (" + u.getMessage() + ")"); }
            if (nf != null && !nf.isAfter(now.plusSeconds(windowSeconds)))
                throw new AssertionError("동거 하드코딩 cron " + c[0] + "=" + c[1] + " 이 관측 창 안에 발화 (" + nf + ", 창 " + windowSeconds + "s) — 주입 경로를 쓰거나 이 시각을 피해 실행");
        }
    }
    /** 유효 zone: zone_property 가 UTC 로 덮였으면 UTC, 리터럴 zone 이면 그 zone, 없으면 UTC (REQ-112d·e). */
    static ZoneId effectiveZone(Map<String, Object> trig) {
        if (trig.get("zone_property") != null) return ZoneOffset.UTC;
        return trig.get("zone") == null ? ZoneOffset.UTC : ZoneId.of(MiniJson.str(trig.get("zone")));
    }
    private static final java.util.regex.Pattern STARTED = java.util.regex.Pattern.compile("Started \\S+ in ([0-9.]+) seconds");
    String awaitLog(java.util.regex.Pattern pattern, Duration timeout) throws IOException, InterruptedException {
        Instant deadline = Instant.now().plus(timeout);
        while (Instant.now().isBefore(deadline)) {
            String logs = dockerLogs();
            java.util.regex.Matcher m = pattern.matcher(logs);
            if (m.find()) return m.group();
            Thread.sleep(500);
        }
        return null;
    }
    private String dockerLogs() throws IOException, InterruptedException {
        Process p = new ProcessBuilder(BatchLauncher.dockerBinary(), "logs", name).redirectErrorStream(true).start();
        BatchLauncher.TailDrain d = BatchLauncher.TailDrain.start(p.getInputStream()); p.waitFor(30, java.util.concurrent.TimeUnit.SECONDS); return d.joinTail();
    }
    private String startedSeconds() { try { java.util.regex.Matcher m = STARTED.matcher(dockerLogs()); return m.find() ? m.group(1) : null; } catch (IOException | InterruptedException e) { return null; } }
```

`buildArgs`는 `effectiveZone(trig)`를 쓴다. Task 7 Step 3의 `guardCoexisting`을 이 버전으로 대체한다.

## 부록 C. E2E 케이스 S4~S14 코드 (Task 2)

공용 헬퍼:

```python
def surefire_method_result(ws, cls, method):
    for f in (ws / "target/surefire-reports").glob("TEST-*%s.xml" % cls):
        root = xml.etree.ElementTree.parse(f).getroot()
        for tc in root.iter("testcase"):
            if tc.get("name", "").split("(")[0] == method:
                return "fail" if (tc.find("failure") is not None or tc.find("error") is not None) else ("skipped" if tc.find("skipped") is not None else "pass")
    return "missing"

def surefire_failure_text(ws, cls, method):
    for f in (ws / "target/surefire-reports").glob("TEST-*%s.xml" % cls):
        for tc in xml.etree.ElementTree.parse(f).getroot().iter("testcase"):
            if tc.get("name", "").split("(")[0] == method:
                node = tc.find("failure") if tc.find("failure") is not None else tc.find("error")
                return (node.get("message") or "") + (node.text or "") if node is not None else ""
    return ""

def mysql(ws, sql, user=ADMIN_USER, password=ADMIN_PASS, db=""):
    p = sh(["docker", "compose", "-f", "docker/docker-compose.yml", "-p", COMPOSE_PROJECT, "exec", "-T", "db", "mysql", "-u" + user, "-p" + password, "-N", "-e", sql] + ([db] if db else []), ws, timeout=120)
    if p.returncode != 0:                                                     # 실패를 "행 없음" 으로 오인하지 않는다 (leaked_containers 와 동일 원칙)
        raise RuntimeError("mysql exec 실패 rc=%s: %s" % (p.returncode, p.stderr.strip()[-500:]))
    return p

def leaked_schemas(ws):
    return mysql(ws, "SHOW DATABASES LIKE 'settledb\\_T%s%%'" % RUN_ID).stdout.split()

def registry_residual(ws):
    f = ws / ".bbtg/artifacts/batch-runs" / RUN_ID / "schemas.txt"
    live = set()
    for l in (f.read_text().splitlines() if f.exists() else []):
        (live.add if l.startswith("+") else live.discard)(l[1:])
    return live

def kebab(pascal):
    return re.sub(r"([a-z0-9])([A-Z])", r"\1-\2", pascal).lower()
```

케이스:

```python
def case_s4(ws):   # REQ-168b
    cls = "SettleSchedulerSettleDailyScheduledBlackBoxTest"
    p = run_scheduled_job(ws, cls + "#lockHeld_settleDaily", extra=["--no-coverage"])          # build_test_command 는 값을 -Dtest= 로 그대로 넘긴다
    log(["REQ-168"], "E2E-S4", "lockHeld: shedlock row + business DB unchanged", "PASS" if p.returncode == 0 and surefire_method_result(ws, cls, "lockHeld_settleDaily") == "pass" else "FAIL rc=%s %s" % (p.returncode, surefire_failure_text(ws, cls, "lockHeld_settleDaily")[-800:]))

def case_s5(ws):   # REQ-124f, 129c, 167
    cls = "SettleNightlyQuartzBlackBoxTest"
    p = run_scheduled_job(ws, cls, extra=["--no-coverage"])
    ok = p.returncode == 0 and all(surefire_method_result(ws, cls, m) == "pass" for m in ("quartzHappyPath_nightly_invoke", "quartzHappyPath_nightly_property", "triggerStateRestored_nightly"))
    log(["REQ-124", "REQ-167"], "E2E-S5", "quartz invoke+property green, trigger state restored", "PASS" if ok else "FAIL rc=%s" % p.returncode)
    passes = 0
    for i in range(5):
        q = run_scheduled_job(ws, cls + "#quartzJdbcNudge_nightly", extra=["--no-coverage", "--include-tags", "nudge"])
        passes += surefire_method_result(ws, cls, "quartzJdbcNudge_nightly") == "pass"
    log(["REQ-129"], "E2E-S5", "jdbc nudge %d/5 green (flake %.0f%%)" % (passes, (5 - passes) * 20), "PASS" if passes >= 4 else "FAIL")

def case_s6(ws):   # REQ-130f, 159
    classes = ",".join(c + "ScheduledBlackBoxTest" for c in ("SettleSchedulerSettleDaily", "CleanupSchedulerPurgeExpired", "RateRefresherRefresh", "ReportMailerSendAsync")) + ",SettleNightlyQuartzBlackBoxTest,HealthPingQuartzBlackBoxTest"
    maxc, created_ms = 0, []
    for i in range(5):
        p = run_scheduled_job(ws, classes, extra=["--no-coverage", "--batch-parallelism", "4"])
        if p.returncode != 0:
            return log(["REQ-159"], "E2E-S6", "repeat %d/5 green" % (i + 1), "FAIL\n" + (p.stdout + p.stderr)[-2000:])
        _, summary = load_runs(ws); maxc = max(maxc, summary.get("max_concurrency", 0))
        created_ms += [int(x) for x in re.findall(r"TestSchema created \S+ in (\d+)ms", p.stdout + p.stderr)]
    leaked = leaked_schemas(ws); residual = registry_residual(ws)
    avg = sum(created_ms) / len(created_ms) if created_ms else -1
    log(["REQ-159", "REQ-130"], "E2E-S6", "5 repeats green, max_concurrency=%d, leaked schemas=%s, registry residual=%s, schema create avg=%.0fms" % (maxc, leaked, sorted(residual), avg),
        "PASS" if maxc >= 3 and not leaked and not residual else "FAIL")

def case_s7(ws):   # REQ-121, 123, 166
    p = run_scheduled_job(ws, "CleanupSchedulerPurgeExpiredScheduledBlackBoxTest,ReportMailerSendAsyncScheduledBlackBoxTest", extra=["--no-coverage"])
    ok = p.returncode == 0 and surefire_method_result(ws, "CleanupSchedulerPurgeExpiredScheduledBlackBoxTest", "happyPath_purgeExpired_invoke") == "pass" and surefire_method_result(ws, "ReportMailerSendAsyncScheduledBlackBoxTest", "asyncPath_sendAsync") == "pass"
    log(["REQ-121", "REQ-123", "REQ-166"], "E2E-S7", "hardcoded invoke + asyncPath green", "PASS" if ok else "FAIL rc=%s" % p.returncode)

def case_s8(ws):   # REQ-115d, 132c
    p = run_scheduled_job(ws, "TimeoutDiagnosticTest", extra=["--no-coverage", "--include-tags", "diagnostic"])
    # 테스트는 ScheduledLauncher.startExact(…, Duration.ofSeconds(1)) 로 띄우고 assertThrows 로 통과한다 — 메시지는 테스트가 stdout 에 echo 한 줄로 확인
    msg_ok = "스케줄 미발화" in (p.stdout + p.stderr) and "실측 기동" in (p.stdout + p.stderr)
    log(["REQ-115", "REQ-132"], "E2E-S8", "timeout -> '스케줄 미발화' + measured startup, no leaks", "PASS" if p.returncode == 0 and msg_ok and not leaked_containers() and not leaked_schemas(ws) else "FAIL rc=%s" % p.returncode)

def case_s9(ws):   # REQ-133c, 132c
    cmd = [sys.executable, str(SKILLS / "run-scheduled-job/cli.py"), "--project-dir", ".", "--docker-compose", "docker/docker-compose.yml", "--project-name", COMPOSE_PROJECT,
           "--test-classes", "SettleSchedulerSettleDailyScheduledBlackBoxTest,CleanupSchedulerPurgeExpiredScheduledBlackBoxTest", "--base-package", "com.example.settle",
           "--db-url", DB_URL, "--db-user", DB_USER, "--db-password", DB_PASS, "--wiremock-url", WIREMOCK, "--db-admin-user", ADMIN_USER, "--db-admin-password", ADMIN_PASS, "--run-id", RUN_ID, "--no-coverage", "--skip-package"]
    s9log = open(ws / ".e2e-s9.log", "w")                                   # PIPE 는 Maven 출력으로 막힐 수 있다 — 파일로 받는다
    proc = subprocess.Popen(cmd, cwd=str(ws), stdout=s9log, stderr=subprocess.STDOUT, text=True)
    seen = False
    for _ in range(360):
        if leaked_containers(): seen = True; break
        if proc.poll() is not None: break
        time.sleep(0.5)
    if not seen:
        proc.kill(); return log(["REQ-133"], "E2E-S9", "container observed before SIGINT", "FAIL (none observed, rc=%s)" % proc.poll())
    proc.send_signal(signal.SIGINT); proc.wait(timeout=300)
    log(["REQ-133", "REQ-132"], "E2E-S9", "SIGINT -> containers 0, registered schemas dropped, exit != 0",
        "PASS" if proc.returncode != 0 and not leaked_containers() and not leaked_schemas(ws) and not registry_residual(ws) else "FAIL rc=%s leaked=%s schemas=%s" % (proc.returncode, leaked_containers(), leaked_schemas(ws)))

def case_s10(ws):   # REQ-147a, 160
    sys.path.insert(0, str(REPO / "tests/e2e/batch")); import run_e2e as batch_e2e            # 1차 스크래치 준비 함수 재사용 (RUN_ID 는 환경변수로 동일하게)
    bws = batch_e2e.prepare_workspace()
    p1 = batch_e2e.run_batch_job(bws, "SettlementJobBatchBlackBoxTest", extra=["--server-dir", "target/server"])
    p2 = run_scheduled_job(ws, "SettleSchedulerSettleDailyScheduledBlackBoxTest", extra=["--server-dir", str(bws / "target/server")])
    execs = list((bws / "target/server").glob("server-coverage.exec"))
    log(["REQ-160", "REQ-147"], "E2E-S10", "batch then scheduled with shared run-id/server-dir; merged exec; no leaks",
        "PASS" if p1.returncode == 0 and p2.returncode == 0 and len(execs) == 1 and not leaked_containers() else "FAIL rc=%s/%s execs=%d" % (p1.returncode, p2.returncode, len(execs)))
    subprocess.run(["docker", "compose", "-f", "docker/docker-compose.yml", "-p", batch_e2e.COMPOSE_PROJECT, "down", "-v", "--remove-orphans"], cwd=str(bws), capture_output=True)

def case_s13(ws):   # REQ-114, 120, 125, 158, 162e
    compose = ws / "docker/docker-compose.yml"; backup = compose.read_text()
    compose.write_text(backup.replace("      TZ: UTC\n", "      TZ: UTC\n      APP_RATE_DELAY: PT5S\n      APP_RATE_INITIAL: PT0S\n"))
    try:
        cls = "SettleSchedulerSettleDailyScheduledBlackBoxTest"
        p = run_scheduled_job(ws, cls, extra=["--no-coverage"])
        ok = p.returncode == 0 and surefire_method_result(ws, cls, "noInterference_settleDaily") == "pass" and surefire_method_result(ws, cls, "happyPath_settleDaily_property") == "pass"
        log(["REQ-158", "REQ-114", "REQ-120", "REQ-125"], "E2E-S13", "co-resident refresh(5s) does not touch RATE_CACHE; REPORT untouched in property path", "PASS" if ok else "FAIL rc=%s" % p.returncode)
        soon = (datetime.now(timezone.utc) + timedelta(seconds=20))
        cron = "%d %d %d %d %d *" % (soon.second, soon.minute, soon.hour, soon.day, soon.month)
        q = run_scheduled_job(ws, cls + "#happyPath_settleDaily_property", extra=["--no-coverage", "--extra-sys-prop", "test.scheduled.coexisting-crons=com.example.settle.schedule.CleanupScheduler#purgeExpired=" + cron])
        log(["REQ-162"], "E2E-S13", "runtime guard: coexisting cron inside window -> '관측 창 안에 발화'", "PASS" if q.returncode != 0 and "관측 창 안에 발화" in surefire_failure_text(ws, cls, "happyPath_settleDaily_property") and not leaked_containers() else "FAIL rc=%s" % q.returncode)
    finally:
        compose.write_text(backup)

def case_s14(ws):   # REQ-132a, 134c
    lock_src = ws / "lock-mode/src/test/java"; shutil.copytree(lock_src, ws / "src/test/java", dirs_exist_ok=True)
    cls = "SettleSchedulerSettleDailyLockModeScheduledBlackBoxTest"
    p = run_scheduled_job(ws, cls, extra=["--no-coverage"])
    log(["REQ-134"], "E2E-S14", "lock-mode class green", "PASS" if p.returncode == 0 and surefire_method_result(ws, cls, "happyPath_settleDaily_invoke") == "pass" else "FAIL rc=%s" % p.returncode)
    q = run_scheduled_job(ws, "LeakDiagnosticTest", extra=["--no-coverage", "--include-tags", "diagnostic"])
    leaked = leaked_schemas(ws)
    log(["REQ-132"], "E2E-S14", "deliberate drop() omission -> exit 4 + schema listed + not deleted", "PASS" if q.returncode == 4 and leaked and all(s in (q.stdout + q.stderr) for s in leaked) else "FAIL rc=%s leaked=%s" % (q.returncode, leaked))
    for s in leaked: mysql(ws, "DROP DATABASE IF EXISTS `%s`" % s)
```

`run-scheduled-job`에 `--extra-sys-prop KEY=VALUE`(반복 가능; 테스트 JVM에 `-DKEY=VALUE`로 전달, E2E·진단용)를 추가한다(REQ-147 설명에 포함). S11·S12는 1차 `case_b14`/`case_docs`/`case_b8` 형식(grep 목록은 REQ-150·151·155·170·171·117d 문구; S12는 "50/50"·"17/17").

## 부록 D. 3-벤더 리뷰 반영 내역 (plan, 1라운드 — 2026-10-17)

| 출처 | 소견 | 판정 | 반영 |
|---|---|---|---|
| GPT I1 / Claude — | `test.scheduled.coexisting-crons` sys prop을 런처가 읽지 않음 | 채택 | 부록 B.9 `coexistingCrons()` 병합, 부록 A.2, E2E-S13 `--extra-sys-prop` |
| GPT I2 / Claude I12 | JDK 프록시에 구현 Method 호출 불가, 비공개+프록시 | 채택 | 부록 B.5 `findBean`(`ultimateTargetClass`), 인터페이스 메서드 경로, `getSingletonTarget`; Review Focus 2 재서술 |
| GPT I3 | 템플릿 수 불일치·오버라이드 패키지 치환 모순 | 채택 | 부록 A.1 매니페스트(9 + 4), Global Constraints 정정, spec §4.3·§6, REQ-156a |
| GPT I4 / Claude I6 | 레지스트리 줄 수 1600, 크래시 시험 방식, H2 비호환 | 채택 | 부록 B.8 dialect seam + `pause-before-create-ms` + 자식 JVM kill; Task 7 Step 7 기대값 정정 |
| GPT I5 / Claude I8 | S4 placeholder, S5~S14 코드 부재 | 채택 | 부록 C 전체 코드 |
| Claude I1·I2 | 하네스 `TESTS`/`_read_artifact`/`fixture_dir_of` 미정의, `--path` 없음 | 채택 | Task 1 Step 5 정정(`TESTS` 상수, `fixture["_project_dir"]`, `--src-root`) |
| Claude I3 | 프로브 파일 없는 fixture → #7 red 고정 | 채택 | fixture에 `scheduled-startup.json` 커밋 + `.gitignore` 예외 |
| Claude I4·I5·I16 | cron_eval WED/JUL 오탐, step 0, Quartz dialect, zone 기대값 | 채택 | 부록 B.2 + Task 3 Step 1·2 정정, `cron_dialect` |
| Claude I7 | `AnnotationConfigApplicationContext`는 READY 이벤트 없음, EXIT_HOOK 미정의 | 채택 | selftest는 `SpringApplication.run(--spring.main.sources…)`, 부록 B.7 |
| Claude I9 | activeCount 기반 드레인 경쟁 | 채택 | 부록 B.5 `drain()` taskCount==completed 연속 2회 + Future join |
| Claude I10 | sys prop 명세 3곳 불일치 | 채택 | 부록 A.2 단일 표(`container-url`, `grant`, `dialect`, `quartz-on-classpath`) |
| Claude I11 | zone_property 덮어쓰기와 cron 계산 zone 불일치 | 채택 | 부록 B.9 `effectiveZone()` + selftest 케이스 |
| Claude I13 | 지원 범위·compose MariaDB 분기·Quartz jar 이름 | 채택 | 부록 A.1 지원 범위, Task 4 `render_compose_scheduled(db_type)` 분기(MariaDB `healthcheck.sh --connect`), `quartz-<version>.jar` 정확 매칭 |
| Claude I14 | 수치(48/50, selftest 개수) | 채택 | Task 5 Step 5 48/50, Task 0 폴백 체크는 임시 맵, 개수는 "≥" |
| Claude I15 | scan-test-assets 스니펫 dead code | 채택 | Task 5 Step 4 정정 |
| Claude I17 | 생성 지시가 비리터럴 Duration(SB3 충돌), SB6 첫 인자만 | 채택 | Task 8 "계산한 리터럴 기입", Task 6 SB6 모든 인자(마지막 메시지 제외) |
| Claude I18 | selftest classpath glob 위험, Quartz jar 부재 | 채택 | `mvn -f tests/springboot-scheduled/pom.xml dependency:build-classpath` 캐시(Task 1 선행) |
| Claude I19 | 프로브 서술 혼란, `find_app_jar` 미정의, 프로브 스키마 미등록 | 채택 | Task 7 Step 8 절차 재작성(단일 경로), `find_app_jar` 정의, 프로브 스키마 레지스트리 등록 |
| Gemini 슬롯(agy 타임아웃 → kiro glm-5) I3·I4·I5·I7 | 스키마 정본 참조, JDK 경로 이식성, selftest_support 용도, Task 9 오류 처리 | 채택 | Task 0 Interfaces, Global Constraints, Task 7 Files, Task 9 머리말 |
| glm-5 I1 | kind 주석이 아직 옛 값 | 기각 — TDD red 단계의 현재 상태(Task 0이 바꾼다) | — |
| glm-5 I2·I8 | spec §3.2·§3.3 부재 | 기각 — spec에 `### 3.2 신설·확장 컴포넌트`, `### 3.3 관측 모델`이 존재한다 | — |
| glm-5 I6 | detect_sched 코드 발췌 | 기각(명시됨) — 핵심 구조 + 12항목 절차가 Step 5에 있다 | — |

### 2라운드(범위 재리뷰, Claude Sonnet) 7건 approved_with_conditions — 전부 채택

| 소견 | 반영 |
|---|---|
| I1 Quartz 없으면 `BbtgOverrideConfig` 컴파일 실패 | `runQuartz()` 리플렉션 + `QuartzNotOnClasspath` 합성 코드(부록 B.7 보완) |
| I2 `Db` static/인스턴스 시그니처 충돌 | 1차 `Db` 불변 + 신설 `SchemaDb`(인스턴스), `TestSchema.db()`·`QuartzMeta`·`awaitDb`는 `SchemaDb` — 지원 클래스 10종 |
| I3 템플릿 수 4/8 잔존, S1 목록 부족 | 10 + 4 로 통일, S1 목록에 10종 + WireMockStubs |
| I4 quartz jar 부분 문자열 매칭 | `re.fullmatch(r"quartz-\d[\w.\-]*\.jar")` |
| I5 cron_eval 시그니처·건수·호출부·spec 예시 `cron_dialect` | dialect 인자 명시, 13건, 호출부 인자, spec §3.1 예시 갱신 |
| I6 Task 2 표 ↔ 부록 C 불일치(leaked_schemas(ws), S5 run-id, S8 allowance, S13 단언) | 표를 코드에 맞춤; S8은 `ScheduledLauncher.startExact` 신설(진단 전용, max 규칙 미적용) |
| I7 `test.schema.dialect`/`grant` 생산 누락 | Step 8 sys prop 목록에 추가 |

### 실행 중 Ruling(SDD ledger 발췌)

| Ruling | 반영 |
|---|---|
| R6 부록 C `--wiremock-url` 누락 | `run_scheduled_job`·S9에 전달, `mysql()` rc 검사, S9 출력 파일 |
| R7 REQ-151/171 검증은 `docs_check` | 매트릭스·README·E2E 인덱스 정합 |
| R9 `--probe-startup`은 run-scheduled-job 소관(spec §4.2) — Task 4 디스패치가 prepare-test-env에 잘못 두었음 | 기본 프로브를 `common_lib/startup_probe.py`로 이동, Task 7이 호출·확장 |
| R10 `ddl_strategy="files"`, test-env 산출물은 `<project>.json` + `isolation.db_per_test.ddl_files` | Task 3 Step 5 항목 8 갱신, detect_sched 소비자 수정 |
