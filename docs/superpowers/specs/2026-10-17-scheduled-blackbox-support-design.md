# 스케줄 배치(`@Scheduled` · Quartz) 블랙박스 테스트 지원 설계 (2차)

> 작성일 2026-10-17. 1차 설계 `docs/superpowers/specs/2026-10-16-batch-blackbox-support-design.md`(이하 "1차 spec")의 §1.1 표 ③·④ 행을 구현한다. 1차 브랜치 `worktree-batch-blackbox-support`(HEAD `aba363c`) 위에 쌓는다.
> 범위: **2차 — 인프로세스 스케줄러(`@Scheduled`/`@EnableScheduling`/ShedLock)와 Quartz(JobDetail/Trigger 빈, RAM·JDBC JobStore)**. JobRunr/db-scheduler·메시지 수신 트리거형(3차)은 제외.
> 요구사항명세: `docs/superpowers/requirements/2026-10-17-scheduled-blackbox-support-requirements.md`(이 문서 승인 후 작성, REQ-ID ↔ E2E-S* ↔ selftest 매트릭스). 1차 요구사항 REQ-044(Won't: `@Scheduled`/Quartz)는 이 문서로 대체된다.

## 1. 배경과 목표

### 1.1 1차에서 남긴 것

1차는 "프로세스 1회 실행 + 프로퍼티 오버라이드"로 트리거할 수 있는 Spring Batch Job과 단발 Runner를 지원했다. 스케줄 배치는 다르다.

- **트리거가 시각이다.** `@Scheduled(cron = "0 0 3 * * *")`는 새벽 3시가 돼야 돈다. 테스트는 그 시각을 기다릴 수 없다.
- **프로세스가 장기 실행이다.** 스케줄러 앱은 종료하지 않는다. "exit code"라는 1차의 관측 축이 사라진다.
- **JobParameters가 없다.** 스케줄 메서드는 인자 없이 "DB에 있는 모든 대상 행"을 처리한다. 1차의 `partitioned` 판정이 성립하지 않아 본질적으로 `shared_scan`이다.
- **메타테이블이 없다.** `@Scheduled`는 실행 기록을 남기지 않는다. Quartz의 `QRTZ_FIRED_TRIGGERS`는 실행 중에만 행이 존재하는 **일시적** 테이블이다.

### 1.2 사용자 결정 (2026-10-17 브레인스토밍)

| 결정 | 선택 | 의미 |
|---|---|---|
| 하드코딩 cron 처리 | **테스트 전용 설정 클래스 주입 허용** | SUT **코드**는 바꾸지 않되, 테스트 실행 시 bbtg가 만든 `@Configuration`을 `spring.main.sources`로 SUT 프로세스에 추가해 스케줄 메서드를 직접 호출할 수 있다. 1차의 "SUT에 테스트 전용 빈 금지"를 **스케줄 배치에 한해** 완화한다(그레이박스, §11). |
| Quartz 범위 | **외부화 cron 오버라이드 + JDBC JobStore 트리거 조정** | 주입 호출기(`Scheduler.triggerJob`)에 더해, 주입이 불가능한 환경에서도 `QRTZ_TRIGGERS` 조정으로 발화시킬 수 있어야 한다. |
| 병렬 격리 | **테스트별 DB 스키마** | 테스트가 자기 스키마를 만들고 `spring.datasource.url`을 그 스키마로 오버라이드한다. shared_scan이어도 진짜 병렬 실행. |
| 접근 | **C 하이브리드** | 외부화된 cron/fixedDelay는 **프로퍼티 오버라이드 + 장기 실행 컨테이너**(참 블랙박스 경로)로, 하드코딩은 **주입 호출기**로 트리거한다. 두 경로를 모두 유지한다. |
| 브랜치 | 1차 위에 쌓기 | worktree `batch-scheduled-support`, 브랜치 `worktree-batch-scheduled-support`. |

### 1.3 목표

- `@Scheduled` 메서드와 Quartz Job을 **진입점**으로 탐지하고(`inspect-batch --list`에 등재), 트리거 종류·주입 가능성·격리 가능성·병렬 안전 판정을 `batch-map`에 기록한다.
- 두 트리거 경로를 모두 지원한다. ① **프로퍼티 경로**: 외부화된 스케줄 값을 "1회 발화 값"으로 덮어쓰고 SUT의 **원래 진입점**으로 장기 실행 컨테이너를 띄워 발화를 관측한 뒤 종료한다. ② **주입 경로**: 오버라이드 설정으로 실 스케줄을 차단하고 대상 메서드(또는 Quartz Job)를 정확히 1회 호출한 뒤 프로세스를 종료한다.
- 테스트별 DB 스키마 격리로 shared_scan 스케줄 작업을 병렬 실행한다.
- 1차와 같은 품질 게이트(check-test-code 프로파일, 커버리지, 뮤테이션, E2E, 요구사항 매트릭스 100%)를 통과한다.

### 1.4 비목표

- JobRunr/db-scheduler/`@KafkaListener`류(3차).
- cron 표현식 자체의 정확성(새벽 3시에 도는지)은 테스트 대상이 아니다. 트리거 시각은 bbtg가 통제한다.
- Quartz 클러스터 모드(`org.quartz.jobStore.isClustered=true`)의 misfire 정책·노드 간 경합 검증. 탐지 시 **경고**만 낸다.
- `@Scheduled`가 **메시지 발행**만 하고 DB를 건드리지 않는 작업의 관측(3차).

## 2. 트리거 모델

### 2.1 트리거 종류와 선택 규칙

`inspect-batch`가 진입점별로 `trigger.kind`, `injection.supported`, `isolation.mode`를 판정하고, `generate-scheduled-tests` 지시서가 그에 따라 테스트 패턴을 고른다.

| `trigger.kind` | 식별 근거 | 트리거 방법 | 실행 모델 / compose 서비스 |
|---|---|---|---|
| `scheduled.externalized` | `@Scheduled(cron = "${app.x.cron}")`, `fixedDelayString = "${…}"`, `fixedRateString = "${…}"` | ① 프로퍼티 1회 발화 값(§2.2) ② 주입 호출기(§2.3) | ① 장기 실행 `scheduled` 서비스(원래 entrypoint) ② 단발 `scheduled-inject` 서비스 |
| `scheduled.hardcoded` | `@Scheduled(cron = "0 0 3 * * *")`, `fixedDelay = 60000` 등 리터럴 | 주입 호출기만 | 단발 `scheduled-inject` |
| `quartz.ram` | `JobDetail`/`Trigger` 빈 + `spring.quartz.job-store-type` 미설정/`memory` | 주입 호출기(`triggerJob`). Trigger cron이 외부화돼 있으면 프로퍼티 경로(Quartz cron 형식, §2.2)도 가능 | 단발 `scheduled-inject` / 장기 `scheduled` |
| `quartz.jdbc` | `spring.quartz.job-store-type=jdbc` | 주입 호출기(기본). **폴백** JDBC 트리거 조정(§2.4) | 단발 `scheduled-inject` / 장기 `scheduled` |

**선택 규칙**(지시서 B4):

1. `injection.supported == true`면 **주입 경로를 기본**으로 쓴다(결정적, exit code 복원).
2. `scheduled.externalized`(및 cron 외부화 `quartz.*`) 진입점에는 **프로퍼티 경로 테스트도 1개 이상** 생성한다(참 블랙박스 보존, E2E-S3). 사용자가 `inspect-batch … --prefer-property`를 주거나 지시서의 B4 확인 질문에서 "참 블랙박스만"을 택하면 주입 경로 테스트를 생성하지 않는다.
3. `injection.supported == false`면: externalized → 프로퍼티 경로만; hardcoded → `unsupported` 보고 + 외부화 가이드(§8); `quartz.jdbc` → JDBC 트리거 조정 폴백; `quartz.ram` 하드코딩 → `unsupported`.

**`injection.supported` 판정 근거는 하나다 — 빌드 산출 jar의 실측.** pre-step `run-scheduled-job --probe-startup`(§4.2)이 jar의 `META-INF/MANIFEST.MF`를 읽어 `Main-Class`가 Boot 로더(`JarLauncher`/`PropertiesLauncher`/`WarLauncher`, `org.springframework.boot.loader.launch.*`(≥ 3.2) 또는 `org.springframework.boot.loader.*`(미만))이고 `Start-Class`가 있으며 `BOOT-INF/classes/`·`BOOT-INF/lib/`가 존재할 때만 `true`로 기록하고, 이어서 실제 1회 기동 프로브로 확인한다(§2.3). **프로브 exit 규칙**: MANIFEST 검사 실패(비-Boot 레이아웃) → `injection_ok=false`로 파일을 쓰고 **exit 0**(정상 판정) — 이때도 ②③(원래 entrypoint 기동 시간·GRANT)은 실측해 `startup_seconds`·`recommended_allowance_seconds`를 기록한다(프로퍼티 경로 전용 흐름의 allowance 근거; `scheduled-inject`·override.jar는 요구하지 않는다); Boot 레이아웃인데 프로브 ①이 실패(`BBTG_INVOKE` 미출력·비0 exit) → `injection_ok=false, error=<사유>`로 파일을 쓰고 **exit 3**(구성 오류 — `loader.path`/`spring.main.sources` 문제이므로 사용자가 고쳐야 한다). 빌드 파일의 플러그인 유무(`spring-boot-maven-plugin`/`bootJar` vs `maven-shade-plugin`/`shadowJar`)는 `inspect-batch`가 **사전 힌트**(`injection.hint`)로만 기록한다.

### 2.2 프로퍼티 경로: 1회 발화 값

**규칙 1 — setup 선행.** 테스트는 `ScheduledLauncher.start(...)` **이전에** setup SQL과 WireMock 스텁 등록을 끝낸다(SB5가 검사). 그래야 발화 시점에 대상 행이 존재한다.

**규칙 2 — 발화 시각은 런처가 계산한다.** `ScheduledLauncher.start(tid, args, Duration startupAllowance)`가 `fireAt = now + startupAllowance`를 계산해 cron 문자열을 만들어 `args`의 `${FIRE_CRON}`/`${FIRE_CRON_QUARTZ}` 플레이스홀더를 치환한다. 테스트가 시각을 직접 계산하지 않는다. `startupAllowance`는 지시서가 리터럴로 쓴다(SB3): **`scheduled` 서비스(원래 entrypoint)의 pre-step 측정 기동 시간 × 2 × (1 + 병렬도/4)**, 최소 10초, 최대 120초. 측정은 빈 테스트 스키마 + 앱 자체 초기화(마이그레이션 포함) 조건으로 한다(§2.3 프로브 ③). cron 1회 발화는 놓치면 복구가 없으므로 **프로퍼티 경로는 best-effort**로 문서화하고 주입 경로를 기본으로 둔다. 미발화 시 런처는 `docker logs`의 `Started … in N seconds` 줄에서 실제 기동 시간을 뽑아 메시지에 포함한다("실측 기동 23.4s > allowance 20s — allowance 를 ≥ 47s 로").

- Spring cron(6필드): `"<s> <m> <h> <D> <M> *"`. 진입점에 `zone` 속성이 있으면 그 zone으로 계산하고, 없으면 컨테이너 `TZ=UTC`와 UTC 계산을 쓴다. 이 cron은 다음 해 같은 날·시각까지 다시 맞지 않는다.
- Quartz cron(7필드 `?` 필수): `"<s> <m> <h> <D> <M> ? <Y>"`. 연도까지 고정해 재발화를 막는다.
- `fixedDelayString`/`fixedRateString` 결정표(`delay`는 항상 `PT1H`로 덮어써 재발화를 막는다; setup은 start 이전에 끝나므로 기동 직후 발화도 대상 행을 본다):

  | `initialDelay` | fixedDelay / fixedRate 외부화 | 지원 | 적용 오버라이드 |
  |---|---|---|---|
  | 외부화(`initialDelayString=${…}`) | 외부화 | 지원 | `initialDelay = startupAllowance`, `delay = PT1H` |
  | 부재(기본 0, 기동 직후 1회) | 외부화 | 지원 | `delay = PT1H` — 첫 실행이 곧 1회 발화 |
  | 리터럴 0 | 외부화 | 지원 | 위와 동일 |
  | 리터럴 1~30초 | 외부화 | 지원 | `delay = PT1H`; `awaitDb` 타임아웃에 그 값을 더한다 |
  | 리터럴 > 30초 | 외부화 | `unsupported`(테스트 시간 과다) — 주입 경로 사용 | — |
  | 임의 | 리터럴(delay 하드코딩) | 프로퍼티 경로 `unsupported` — 주입 경로 사용 | — |

  cron의 `zone`이 `${…}`로 외부화돼 있으면 테스트가 `UTC`로 덮어쓰고 UTC로 계산한다.
- **동거 작업 무력화(프로퍼티 경로)** — 같은 프로세스의 다른 자동 실행 작업이 테스트 스키마를 건드리지 않도록 런처가 인자를 부착한다: ① `--spring.batch.job.enabled=false`(Spring Batch Job 자동 실행 차단, 1차와 동일), ② 대상이 아닌 **외부화된** `@Scheduled` cron에는 `-`(Spring `CRON_DISABLED`), 외부화된 fixedDelay/fixedRate에는 `PT24H`(initialDelay가 외부화돼 있으면 그것도 `PT24H`. **initialDelay가 없거나(Spring 기본 0) 리터럴 ≤ 관측 창이면 `PT24H`는 두 번째 발화부터만 늦추므로 그 작업은 기동 직후 1회 발화한다** → `inspect-batch`가 대상의 프로퍼티 경로를 `unsupported`로 내리고 작업명과 함께 "initialDelay를 `initialDelayString = "${…}"`로 외부화하라"는 경고를 낸다; 같은 메서드의 외부화 대안 트리거도 같은 규칙), ③ 대상이 Quartz가 아니면 `--spring.quartz.auto-startup=false`, 대상이 Quartz면 다른 Quartz 트리거의 외부화 cron에 `0 0 0 1 1 ? 2099`. **하드코딩된** 동거 작업은 무력화할 수 없다 — 두 단계로 다룬다. ① **정적(계획 시점)**: `inspect-batch`가 `coexisting[]`에 기록하고, 주기가 관측 창보다 짧은 것(`fixedDelay`/`fixedRate` ≤ 관측 창, `initialDelay` 0, 분·시 필드가 와일드카드인 cron 등 하루 2회 이상 발화)은 대상 진입점의 프로퍼티 경로를 `unsupported`로 내리고 주입 경로만 생성한다. ② **런타임(테스트 시점)**: 하루 1회 이하의 하드코딩 cron도 테스트 시작 시각이 그 발화 시각과 겹칠 수 있으므로, `ScheduledLauncher.start`가 sys prop `test.scheduled.coexisting-crons`(`<FQN#method>=<cron>[@zone]` 목록)를 받아 내장 6필드 cron 평가기(`*`, `*/n`, `a-b`, `a,b`, `?`; 그 밖의 문법은 "발화 가능"으로 보수 처리. 요일은 Spring 의미론 — 범위 끝 `SUN`=7(`MON-SUN`), `*` 시작값 1 — 이고 Quartz 방언은 1=SUN 공간에서 펼친다. Java `CronEval`과 Python `cron_eval`은 같은 알고리즘이며 공유 교차 표 `skills/common_lib/cron_parity_cases.txt`를 두 selftest가 함께 읽어 어긋나지 않게 한다)로 **다음 발화 시각**을 계산하고, 그것이 **관측 창**(= `startupAllowance` + 해당 테스트의 최대 `awaitDb` 타임아웃 + 30초 종료 여유) 안이면 컨테이너를 띄우지 않고 `AssertionError("동거 하드코딩 cron <…> 이 관측 창 안에 발화 (<시각>) — 주입 경로를 쓰거나 이 시각을 피해 실행")`로 즉시 실패한다(E2E-S13이 fixture의 `purgeExpired` cron을 테스트 시각 +20초로 바꾼 설정으로 이 경로를 1회 재현한다). 하드코딩 `cron = "-"`(`CRON_DISABLED`)는 발화하지 않으므로 `coexisting[].cron = null`로 기록하고 런처도 `-`를 가드에서 뺀다. sys prop 항목의 형식 오류(이름·cron 누락, 필드 수 ≠ 6·7, zone 해석 불가)는 조용히 건너뛰지 않고 그 항목을 밝힌 `AssertionError`로 실패한다. `CommandLineRunner`/`ApplicationRunner`는 두 경로 모두에서 기동 시 실행된다(차단 불가) — 1차와 같은 "가드 없는 Runner" 경고를 낸다.
- **발화 관측**: 업무 DB 상태 폴링 `awaitDb(db, sql, expectedCount, Duration)`. 메타테이블이 없으므로 이것이 유일한 **단언 근거**다. `awaitLog(pattern)`은 진단 보조이며 단언에 쓰면 SB6 위반.
- **종료**: `docker stop -t 10 <name>`(SIGTERM → graceful shutdown; JaCoCo `dumponexit`로 exec 기록) → `docker rm <name>`. 컨테이너는 `docker compose run -d --name … --label …`로 띄우며 `--rm`은 쓰지 않는다(`-d`와 `--rm`의 조합은 compose 버전별 동작이 달라 명시적 rm으로 통일).
- **실행 모델 서비스**: `scheduled`(§4.5) — SUT의 **원래 entrypoint**(`java -jar /app/app.jar`)를 그대로 쓴다. `/bbtg` 볼륨·`spring.main.sources`는 쓰지 않으므로 Boot 로더 레이아웃이 아니어도 동작한다(shaded jar·커스텀 Main 포함).

### 2.3 주입 경로: 오버라이드 설정 클래스

bbtg가 제공하는 Java 소스(`skills/generate-scheduled-tests/templates/override/io/bbtg/override/*.java`, Spring Framework API만 사용, Quartz는 선택 의존)를 pre-step에서 SUT fat jar의 `BOOT-INF/lib/*.jar` + `BOOT-INF/classes`를 classpath로 `javac --release <SUT 대상 Java 버전>`(pom/gradle의 `java.version`/`release`; 컨테이너 JRE와 같거나 낮아야 함) 컴파일해 `docker/bbtg-override/override.jar`로 만든다. Quartz 클래스가 classpath에 없으면 `QuartzTriggerRunner`는 컴파일에서 제외한다.

**실행**: compose `scheduled-inject` 서비스(§4.5)가 `PropertiesLauncher`로 SUT를 띄운다 — `java -cp /app/app.jar -Dloader.path=/bbtg,BOOT-INF/classes,BOOT-INF/lib org.springframework.boot.loader.launch.PropertiesLauncher`(Boot ≥ 3.2; 미만은 `org.springframework.boot.loader.PropertiesLauncher`). `loader.path`는 **기본 경로를 대체**하므로 `BOOT-INF/classes`와 `BOOT-INF/lib`를 **모두** 명시한다. 이 구성은 `--probe-startup`이 실제 기동으로 확인하고 `injection.loader_path`에 기록한다(Boot 버전별 차이는 프로브 결과가 정답). 인자: `--spring.main.sources=io.bbtg.override.BbtgOverrideConfig --bbtg.invoke.target=<FQN>#<method> --bbtg.invoke.exit=true`.

`BbtgOverrideConfig`의 책임:

1. **실 스케줄 차단(@Scheduled)** — no-op `SchedulingConfigurer`로 `ScheduledTaskRegistrar.setScheduler(noopTaskScheduler)`. **`@Order(LOWEST_PRECEDENCE)`만으로는 마지막 적용이 보장되지 않는다** — `@Order`가 없는 SUT 설정자도 LOWEST로 취급되고 동순위는 빈 정의 등록 순서(stable 정렬)로 갈리는데, `spring.main.sources` 오버라이드는 스캔된 SUT 설정보다 먼저 등록된다(구현 중 실측: 차단 실패, 3초 14회 발화). 따라서 static `@Bean BeanDefinitionRegistryPostProcessor`(순서 미지정 → `ConfigurationClassPostProcessor`의 스캔·자동구성 파싱이 끝난 뒤 실행)가 no-op 설정자를 **마지막 빈 정의로 등록**한다. 한계: 다른 순서 미지정 BDRPP가 그 뒤 등록한 설정자나 `registerSingleton` 수동 싱글턴은 여전히 뒤에 올 수 있다. no-op `TaskScheduler`는 모든 `schedule*`를 받아 **실행하지 않는** 취소된 `ScheduledFuture`를 돌려준다. `TaskScheduler` **빈은 등록하지 않는다**(SUT 자체 `TaskScheduler`와의 타입 비고유 충돌 방지).
2. **동거 작업 차단(주입 경로)** — `InvokeLauncher`가 **모든 대상**에 대해 `--spring.batch.job.enabled=false`를, Quartz가 classpath에 있으면 **모든 대상**에 대해 `--spring.quartz.auto-startup=false`를 부착한다(`@Scheduled` 대상 호출 중 Quartz 실 cron이 돌지 않도록). 대상이 Quartz Job일 때만 호출기가 `Scheduler` 빈을 얻어 `getTriggerKeys(GroupMatcher.anyTriggerGroup())`의 각 트리거에 대해 **원래 상태를 `getTriggerState`로 스냅샷**하고, `NORMAL`(WAITING)인 트리거만 **개별 `pauseTrigger`**한 뒤 `scheduler.start()`를 호출한다. 종료 직전(성공·호출 예외·타임아웃·shutdown 훅의 `finally`)에 **자기가 일시정지한 트리거만 `resumeTrigger`로 원상 복원**한다 — 테스트 전부터 `PAUSED`였던 트리거를 `NORMAL`로 바꾸지 않는다. JDBC JobStore는 상태가 DB에 영구 저장되므로 `--isolation lock`(공유 QRTZ 테이블)에서 복원 누락은 실 앱과 다른 테스트의 트리거를 멈추거나 되살린다; `db_per_test`에서는 스키마가 버려지므로 무해하지만 같은 코드 경로를 쓴다. 그룹 단위 `pauseAll()`/`pauseTriggers(group)`는 그 그룹에 **이후 추가되는 트리거도 일시정지**시키므로 쓰지 않는다 — `triggerJob`이 만드는 즉시 실행 트리거(`MT_*`, DEFAULT 그룹)가 함께 멈춰 실행되지 않기 때문이다. `idleWaitTime`은 억제 수단이 **아니다**. READY 이후 앱 코드가 추가한 트리거는 일시정지 대상이 아니다(한계 §11).
3. **호출 시점** — `ApplicationReadyEvent` 리스너(컨텍스트 refresh 완료·`SmartLifecycle` 시작·Quartz `SchedulerFactoryBean` 생명주기 완료 이후). 리스너 스레드에서 직접 호출한다(별도 스레드 불필요). `bbtg.invoke.delay-ms`(기본 0) 뒤에 호출.
4. **1회 호출** — 대상 빈은 `ctx.getBean(Class.forName(FQN))`으로 얻고(프록시 포함), `NoUniqueBeanDefinitionException`/`NoSuchBeanDefinitionException`이면 `getBeanNamesForType(cls, true, false)` 후보로, 그래도 없으면 빈 이름을 순회하며 **인스턴스를 만들지 않고**(`getType(name, false)`/merged BeanDefinition, `scopedTarget.*` 제외) FQN이 **구현 타입 또는 인터페이스**인 빈을 찾아 그 빈만 `getBean(name)`한다(JDK 동적 프록시 대응). `getBeansOfType(Object.class)`는 lazy·prototype·scope 빈을 즉시 생성해 `ScopeNotActiveException`으로 호출 전체를 깨뜨리므로 쓰지 않는다(구현 리뷰 실측). 메서드는 `ReflectionUtils.findMethod` 후 `makeAccessible`(비-public `@Scheduled` 허용). 프록시를 거치므로 ShedLock `@SchedulerLock`·`@Transactional`이 그대로 적용된다. 대상이 `@Async`면 호출은 즉시 반환되므로 호출기는 **종료 전에 비동기 작업을 드레인**한다: 컨텍스트의 모든 `ThreadPoolTaskExecutor`/`ThreadPoolTaskScheduler`(Spring의 기본 `applicationTaskExecutor` 포함)에 대해 `getActiveCount() == 0 && getThreadPoolExecutor().getQueue().isEmpty()`가 될 때까지 100ms 폴링(상한 `bbtg.invoke.timeout-ms`, 기본 60000); 상한 초과면 `result=ERROR exception=AsyncDrainTimeout`. 결과에 `async=true drainedMs=<n>`을 표기한다. 사용자 정의 `Executor`(Spring 타입이 아닌 것)는 드레인할 수 없으므로 `inspect-batch`가 `@Async("<qualifier>")`의 실행기 빈 타입을 보고 비-Spring 타입이면 경고 + 지시서가 `awaitDb`를 추가 생성한다.
5. **결과 보고와 종료** — stdout에 `BBTG_INVOKE target=<…> result=OK|ERROR durationMs=<n> [exception=<FQN|코드> message=<1줄>] [async=true drainedMs=<n>]` 1줄. `exception`은 실제 예외면 **FQN**(`java.lang.IllegalStateException`, `org.springframework.beans.factory.NoSuchBeanDefinitionException`, `org.quartz.JobExecutionException`), bbtg 합성 상태면 **점 없는 코드**(`AsyncDrainTimeout`, `SchedulerNotStarted`, `QuartzListenerTimeout`)다. `bbtg.invoke.exit=true`면 `System.exit(SpringApplication.exit(ctx, () -> code))`로 **exit 0(OK)/1(ERROR)**. `SpringApplication.exit`는 컨텍스트를 닫고 코드를 돌려줄 뿐 JVM을 끝내지 않으므로 `System.exit`가 필수다. `exit=false`면 프로세스를 유지한다(수동 진단). `@Async` 드레인은 컨텍스트의 Spring 풀 **빈**만 감시하고 큐의 주기 작업은 제외한다 — `AsyncConfigurer.getAsyncExecutor()`가 빈 등록 없이 만든 실행기, 그리고 `TaskExecutor` 빈이 둘 이상인데 `taskExecutor` 이름·`@Primary`·`@Async("<qualifier>")`가 없어 Spring이 폴백하는 `SimpleAsyncTaskExecutor`(예: `@EnableScheduling`의 `taskScheduler` + 사용자 `applicationTaskExecutor`; 로그 "More than one TaskExecutor bean found")는 감시하지 못한다. 이 경우 호출기는 비동기 작업이 끝나기 전에 `System.exit`로 JVM을 끝내므로 `awaitDb`로도 복구되지 않는다(한계 §11 — Task 9 fixture 실측). 존재하지 않는 FQN은 `java.lang.ClassNotFoundException`, 클래스는 있으나 빈이 없으면 `org.springframework.beans.factory.NoSuchBeanDefinitionException`.
6. **Quartz 호출** — `bbtg.quartz.trigger=<group>.<name>`: `JobListener`(이름 `bbtg-<tid>`) 등록 → `triggerJob(jobKey)` → `jobWasExecuted` 대기(`bbtg.quartz.timeout-ms`, 기본 60000; 초과 시 ERROR `exception=QuartzListenerTimeout`) → `JobExecutionException` 유무로 OK/ERROR(`exception=org.quartz.JobExecutionException`). `scheduler.isStarted()`가 아니면(2단계 실패) ERROR `exception=SchedulerNotStarted`.
7. **ShedLock** — 호출기는 skip 여부를 **알 수 없다**(ShedLock은 skip 시 예외 없이 메서드를 건너뛴다). 따라서 `skipped` 필드는 없다. lockHeld 케이스는 테스트가 **호출 전후의 `shedlock.locked_at`/`lock_until` 불변 + 업무 DB 불변**으로 판정한다(§4.6). 선점 행의 `lock_until`은 앱 시계와 같은 기준으로 넣어야 한다. 시계 기준을 하나로 고정한다: DB 컨테이너 `--default-time-zone=+00:00`, 앱 컨테이너 `TZ=UTC`, 테스트·앱 JDBC URL 모두 `connectionTimeZone=UTC`(Connector/J ≥ 8.0.23; MariaDB/PostgreSQL은 각 드라이버의 세션 TZ 파라미터) — pre-step compose 레시피와 `TestSchema.containerJdbcUrl()/hostJdbcUrl()`이 부착한다. `02-shedlock.sql`은 ShedLock 공식 MySQL DDL(`lock_until TIMESTAMP(3)`, `locked_at TIMESTAMP(3)`, `locked_by VARCHAR(255)`, `name VARCHAR(64) PK`)을 쓴다. 그 위에서 `inspect-batch`가 `usingDbTime()` 유무를 기록하고, 지시서는 `usingDbTime`이면 `NOW(3) + INTERVAL 10 MINUTE`, 아니면 `UTC_TIMESTAMP(3) + INTERVAL 10 MINUTE`를 쓴다(세션 TZ가 UTC이므로 두 값은 같은 시각을 가리키며, 구분은 의미 명시용이다). `--probe-startup`은 lockHeld 의미를 1회 실측한다(선점 행 삽입 → 주입 호출 → `locked_at` 불변 확인). **lockHeld 케이스는 주입 경로에서만 생성한다** — 프로퍼티 경로에는 "발화가 일어났지만 건너뛰었다"를 알 동기 지점이 없어 단언이 공허해진다.

**`--probe-startup`(pre-step)이 실증하는 것**: ① `scheduled-inject`가 `--bbtg.invoke.target=none --bbtg.invoke.exit=true`로 기동→exit 0까지 도달(= `loader.path` 구성·`spring.main.sources` 적용·`System.exit` 경로 정상), ② `scheduled`(원래 entrypoint)를 **빈 프로브 스키마**(`<base>_probe`, DDL 전략 §5.1 적용)로 기동해 `Started … in N seconds`까지의 기동 시간(초)과 `docker stop` 10초 내 정상 종료, ③ 앱 사용자가 새 스키마에 접속 가능(GRANT 유효), ④ ShedLock이 있으면 lockHeld 의미 1회 실측(선점 행으로 `locked_at` 불변 확인 뒤, 만료시킨 행으로 `locked_at` 변경까지 확인 — 잘못된 잠금 이름이 공허한 true를 내지 않도록). 프로브는 실제 compose 파일(포트 공개만 제거)로 **별도 compose 프로젝트**를 띄워 자체 DB에서 실측하며, `<base>_probe` 이름은 실행 레지스트리에 `+`/`-`로 기록한다. 결과를 `.bbtg/artifacts/test-env/scheduled-startup.json`에 `{"injection_ok": true, "startup_seconds": 4.2, "loader_path": "...", "launcher_class": "...", "grant_ok": true, "shedlock_lock_held_ok": true}`로 기록하고, `inspect-batch`는 이 파일이 있으면 `injection.supported`를 여기서 읽는다(없으면 `unknown` + 경고). MANIFEST 검사는 `Main-Class`로 `JarLauncher`·`PropertiesLauncher`·`WarLauncher`(신·구 패키지)를 모두 Boot 로더 레이아웃으로 인정한다. `prepare-test-env`가 Boot 버전(또는 MANIFEST)으로 `launcher_class`를 정해 compose `scheduled-inject` entrypoint에 써 넣는다.

### 2.4 Quartz JDBC 트리거 조정 (폴백, Should)

주입이 불가능한 `quartz.jdbc` 진입점용. 순서가 중요하다 — 테스트별 스키마는 비어 있으므로 `QRTZ_TRIGGERS` 행은 **앱이 기동해 Trigger 빈을 등록한 뒤**에야 생긴다.

1. setup SQL → `ScheduledLauncher.start(tid, args + ["--spring.quartz.properties.org.quartz.scheduler.idleWaitTime=1000", "--spring.quartz.properties.org.quartz.jobStore.misfireThreshold=60000"], allowance)`.
2. `QuartzMeta.awaitTriggerRow(db, prefix, triggerKey, Duration)` — `QRTZ_TRIGGERS`에 대상 행이 생기고 `TRIGGER_STATE`가 `WAITING`이 될 때까지 폴링.
3. `QuartzMeta.nudgeTrigger(db, prefix, triggerKey)` — `UPDATE <prefix>TRIGGERS SET NEXT_FIRE_TIME = <now ms> WHERE TRIGGER_NAME = ? AND TRIGGER_GROUP = ? AND TRIGGER_STATE = 'WAITING'`; 갱신 행 수가 0이면(이미 ACQUIRED/BLOCKED) 1초 뒤 재시도(최대 5회).
4. non-clustered 스케줄러는 `idleWaitTime`(1초) 안에 DB를 다시 읽어 발화한다. **단언 근거는 업무 DB**(`awaitDb`)다. `QRTZ_FIRED_TRIGGERS`는 일시적이라(짧은 Job은 폴링 사이에 생성·소멸) **관측 보조**로만 쓰고 단언하지 않는다(SB2는 업무 DB 단언을 요구). 이 경로는 Quartz 스케줄러 스레드 내부 동작(획득 루프와 UPDATE의 경쟁 → 미발화 또는 2회 발화)에 의존하는 **best-effort**다: fixture의 실 cron은 먼 미래로 두고, E2E-S5가 5회 반복으로 flake율을 실측해 요구사항 매트릭스에 기록한다. Should 등급을 유지한다.
5. `stop()`.

테이블 프리픽스(`org.quartz.jobStore.tablePrefix`, 기본 `QRTZ_`)는 `inspect-batch`가 `quartz.table_prefix`로 기록한다. E2E-S5가 이 순서 그대로 실측한다(flaky 여부를 5회 반복으로 확인).

## 3. 아키텍처

### 3.1 EntryPoint 확장과 1차 소비자 변경

`common_lib/entry_point.py`의 `kind`에 `scheduled_method`, `quartz_job`을 추가한다. **1차 `load_batch_map()`은 `runner`가 아닌 모든 kind를 Job으로 보고 `steps[]`를 순회하므로 그대로는 읽지 못한다.** 다음 변경이 §12 #0의 범위다.

- `load_batch_map()`: `kind == "scheduled_method"` → `start_method` 객체에서 `StartMethod(role="scheduled")` 1개; `kind == "quartz_job"` → `quartz.job_class` + `execute`/`executeInternal`로 `StartMethod(role="quartz")` 1개. `file_stem`/`pascal_name`은 JSON에 저장된 값을 **우선** 사용한다(1차 `EntryPoint.file_stem()`은 name에서 파생하므로 `#`가 들어가는 이름에 맞지 않는다).
- 소비자별 kind 분기(모두 §12 #5에서 변경): `plan-tests`(`--entry-kind` choices `[http, batch]` → `scheduled` 추가; `_batch_focal`이 `runner`만 특수 처리하는 지점에 두 kind 추가), `dependency-map`(`--entry-kind` choices `[http, batch, runner]` → `scheduled` 추가; 시작 메서드 1개짜리 Runner 경로 재사용), `check-test-code`(`--profile scheduled` 신설, `--batch-map`은 스케줄 map도 받음), `derive-test-data`/`scan-test-assets`(`--entry` 값 `FQN#method`·`group.name` 매칭), `inspect-batch --list`(index.json `kinds` 집계에 두 kind).

```json
{
  "kind": "scheduled_method",
  "name": "com.example.settle.schedule.SettleScheduler#settleDaily",
  "source_file": "src/main/java/com/example/settle/schedule/SettleScheduler.java",
  "file_stem": "settle-scheduler-settle-daily",
  "pascal_name": "SettleSchedulerSettleDaily",
  "trigger": {"kind": "scheduled.externalized", "attribute": "cron", "value": "${app.settle.cron}", "property": "app.settle.cron", "default": null, "zone": null, "zone_property": null, "alternatives": [],
              "prefer": "inject", "paths": ["inject", "property"], "property_path": "supported", "unsupported_reason": null, "extra_await_seconds": 0,
              "overrides": ["--app.settle.cron=${FIRE_CRON}", "--spring.batch.job.enabled=false", "--app.rate.delay=PT24H", "--app.rate.initial=PT24H", "--app.report.cron=-", "--spring.quartz.auto-startup=false"]},
  "start_method": {"class": "com.example.settle.schedule.SettleScheduler", "method": "settleDaily", "signature": "void settleDaily()", "async": false, "transactional": true},
  "shedlock": {"name": "settleDaily", "lock_at_most_for": "PT10M", "lock_at_least_for": "PT0S", "provider": "JdbcTemplateLockProvider", "using_db_time": false, "datasource": "primary"},
  "injection": {"supported": true, "hint": "boot-maven-plugin", "launcher_class": "org.springframework.boot.loader.launch.PropertiesLauncher", "loader_path": "/bbtg,BOOT-INF/classes,BOOT-INF/lib", "boot_version": "3.2.5"},
  "isolation": {"mode": "db_per_test", "supported": true, "reason": null, "components": {"primary": "spring.datasource", "quartz": "primary", "shedlock": "primary"}, "ddl_strategy": "files", "schema_template": "settledb_${TID}", "ddl": ["docker/init-db/00-init-schema.sql", "docker/init-db/02-shedlock.sql"]},
  "coexisting": [{"kind": "scheduled_method", "name": "com.example.settle.schedule.RateRefresher#refresh", "trigger": "scheduled.externalized", "cron": null, "zone": null, "cron_dialect": "spring"}, "…(축약 — fixture 에서는 scheduled 3 + quartz 2 = 5건, REQ-108a; Quartz 항목은 cron_dialect: \"quartz\")"],
  "parallel_safety": {"verdict": "shared_scan", "partition_keys": [], "tables": [{"name": "ORDERS", "access": "read_write"}, {"name": "SETTLEMENT", "access": "insert"}], "reasons": ["JobParameters 없음 — 데이터 범위를 한정할 수 없어 shared_scan"]},
  "warnings": []
}
```

`quartz_job`은 `trigger.kind`가 `quartz.ram`/`quartz.jdbc`이고 `quartz: {job_key: "settle.nightly", job_class: "…NightlyReportJob", trigger_key: "settle.nightlyTrigger", cron: "${app.quartz.cron}", cron_property: "app.quartz.cron", table_prefix: "QRTZ_", clustered: false, datasource: "primary"}`를 가진다. `start_method`는 `Job.execute(JobExecutionContext)` 또는 `QuartzJobBean.executeInternal`. `file_stem`은 `{job-group}-{job-name}`(kebab), `pascal_name`은 `{JobGroup}{JobName}`.

### 3.2 신설·확장 컴포넌트

| 컴포넌트 | 변경 | 책임 |
|---|---|---|
| `common_lib/entry_point.py` | **확장** | kind 2종, `load_batch_map` 분기, 저장된 `file_stem`/`pascal_name` 우선 |
| `inspect-batch` | **확장** (`detect_sched.py`; `safety.py` 재사용) | §4.1. `--scheduled`/`--quartz`를 기존 `--list`/`--job`/`--runner` 상호배타 그룹에 추가, `--prefer-property`, `--isolation db-per-test|lock` |
| `run-scheduled-job` | **신설** (`run-batch-job`과 `common_lib/coverage_tools`를 공유; `precheck_compose(compose, service=…)`로 서비스명 매개변수화) | §4.2 |
| `generate-scheduled-tests` | **신설** | 지시서 + 템플릿(`TestSchema`, `ScheduledLauncher`, `InvokeLauncher`, `QuartzMeta`) + `override/` 소스 (§4.3) |
| `check-test-code` | **확장** `--profile scheduled` | SB1~SB7 (§4.4). `batch` 프로파일의 BB 규칙은 **상속하지 않고** SB가 대응 규칙을 명시한다(두 프로파일의 대상 호출이 다름) |
| `plan-tests` | **확장** `--entry-kind scheduled` | §4.6 |
| `dependency-map` | **확장** `--entry-kind scheduled` | 시작 메서드 1개 → 호출 트리(Runner 경로 재사용) |
| `prepare-test-env` | **확장** | `scheduling.enabled`, `quartz.{job_store_type, table_prefix, clustered, datasource}`, `shedlock.{present, provider, using_db_time, datasource}`, `isolation.db_per_test.{supported, reason, create_sql, ddl_strategy}`(**DDL 전략의 정본** — `inspect-batch`는 이 값을 `isolation.ddl_strategy`로 복사), 다중 `DataSource` 빈 목록(`datasources[]`), `scheduled.launcher_class`, `init-db/02-shedlock.sql`·`03-quartz-<db>.sql` 산출 |
| `derive-test-data`, `scan-test-assets` | **확장** | `--entry` 매칭 형식 추가 |
| `commands/create.md`·`run.md` | **확장** | §4.7 |

### 3.3 관측 모델 (1차 §3.3 O1~O6 대응)

| | 프로퍼티 경로 | 주입 경로 |
|---|---|---|
| 실행 완료 신호 | 업무 DB 상태 폴링 `awaitDb` | 프로세스 exit + `BBTG_INVOKE` 1줄(`@Async`면 추가로 `awaitDb`) |
| 성공/실패 | DB 상태 | exit 0/1 + `invoke().error()` (+ DB 상태 필수, SB2) |
| 실행 횟수 | DB에 1회 처리 흔적(지시서가 처리 타임스탬프 컬럼 등 근거를 고르고, 없으면 "횟수 단언 불가"를 `note`) | 정의상 1회 |
| ShedLock 선점 시 | `shedlock` 행 불변 + 업무 DB 불변 | 동일 |
| Quartz 실행 흔적 | `QRTZ_FIRED_TRIGGERS` **보조 관측**(단언 금지) | `JobListener` 결과 → exit code |
| 로그 | 진단 전용(`stdout_tail`, 마스킹) | 동일 |
| 타임아웃 | `awaitDb` 타임아웃 → stop/rm → `AssertionError("스케줄 미발화: …")` | 1차 `BatchLauncher` 타임아웃 경로와 동일 |

## 4. 컴포넌트 계약

### 4.1 `inspect-batch` 확장

- 인자: `--path <dir>`(기존), 상호배타 그룹 `--list | --job | --runner | --scheduled <FQN#method> | --quartz <group.name>`, 공통 `--parallel-override`, 신규 `--prefer-property`, `--isolation db-per-test|lock`(기본 `db-per-test`).
- `--list`: 기존 행 + `scheduled_method`·`quartz_job` 행(열: kind, name, trigger.kind, injection.supported, isolation.mode, verdict). 진입점이 **하나도** 없을 때만 exit 2(1차 계약 유지 — 스케줄 진입점만 있어도 exit 0). `index.json`에 `kinds: {batch_job: n, runner: n, scheduled_method: n, quartz_job: n}`.
- 탐지 규칙
  - `@EnableScheduling` 부재 시 `@Scheduled`를 경고와 함께 등재.
  - `@Scheduled` 속성: `cron`, `fixedDelay[String]`, `fixedRate[String]`, `initialDelay[String]`, `zone`, `scheduler`. `${key[:default]}` → `externalized`(`property`, `default` 분리). 리터럴 → `hardcoded`. 같은 클래스 `static final String` 상수는 1단계 해석, 못 하면 `hardcoded`+`value: "unknown"`. `@Schedules`/반복 어노테이션은 첫 항목을 대표로, 나머지는 `trigger.alternatives[]`.
  - 메서드 수식: `@Async`(클래스/메서드), `@Transactional` → `start_method.async/transactional`.
  - ShedLock: `@SchedulerLock(name, lockAtMostFor, lockAtLeastFor)` + `@EnableSchedulerLock` + `LockProvider` 빈 생성식(`JdbcTemplateLockProvider`의 `usingDbTime()` 호출 유무, 사용하는 `DataSource`/`JdbcTemplate` 인자가 primary인지).
  - Quartz: `JobDetail`/`Trigger` 빈(`JobBuilder.newJob(X.class).withIdentity(name, group)`, `TriggerBuilder…forJob(…).withSchedule(CronScheduleBuilder.cronSchedule(expr))`), `expr` 외부화 여부, `spring.quartz.job-store-type`, `spring.quartz.properties.org.quartz.jobStore.{tablePrefix,isClustered}`, `SchedulerFactoryBean`/`SchedulerFactoryBeanCustomizer`에 지정된 별도 `DataSource`(`setDataSource`, `@QuartzDataSource`). `isClustered=true`면 경고.
  - `injection`: `scheduled-startup.json`이 있으면 거기서 `supported/loader_path/launcher_class`를 읽고, 없으면 `supported: "unknown"` + 경고 "`run-scheduled-job --probe-startup` 필요". `hint`는 빌드 파일 기준.
  - `isolation`: `components` 각 항목이 primary `DataSource`를 쓰면 `supported: true`; Quartz/ShedLock/업무 코드 중 하나라도 **별도 DataSource**(`@QuartzDataSource`, 다중 `DataSource` 빈, `@Qualifier`)를 쓰면 `supported: false, reason: "…이 별도 DataSource 사용 — 스키마 URL 오버라이드가 미치지 않음"`이고 `mode`는 자동으로 `lock`(1차 락 모델). 사용자가 `--isolation db-per-test`를 강제하면 경고와 함께 유지.
  - 병렬 안전: 시작 메서드 본문(및 호출 트리 1단계)에서 1차 `_source_tables`/mapper 추적으로 테이블 수집. verdict는 **항상 `shared_scan`**, 테이블 0개면 `unknown`.
- **동거 작업 기록**: 같은 앱의 Spring Batch Job(→ 두 경로 모두 `--spring.batch.job.enabled=false` 부착), 가드 없는 Runner(→ 경고, 차단 불가), 대상 외 `@Scheduled`/Quartz 진입점(→ 외부화면 무력화 값 부착, 하드코딩이고 주기가 테스트 창 안이면 프로퍼티 경로 `unsupported`)을 `coexisting[]`에 기록한다(§2.2 "동거 작업 무력화", §2.3 규칙 2). `@Async("<qualifier>")` 실행기 빈이 Spring 타입이 아니면 경고.

### 4.2 `run-scheduled-job`

```
python3 $CLAUDE_PLUGIN_ROOT/skills/run-scheduled-job/cli.py \
  --project-dir . --docker-compose docker/docker-compose.yml --project-name <p> \
  --test-classes <A,B> --base-package com.example \
  --db-url jdbc:mysql://localhost:13307/settledb --db-user settle_user --db-password … \
  --db-admin-user root --db-admin-password … \
  [--wiremock-url …] [--batch-parallelism N] [--run-id X] [--no-coverage] [--include-tags diagnostic]
  [--build-override] [--probe-startup] [--skip-package] [--test-timeout SEC] [--launch -- <args>]
```

- `--build-override`: `docker/bbtg-override/src/` 아래에 템플릿 Java 소스를 복사하고, `target/*.jar`(또는 `build/libs/*.jar`)를 임시 디렉터리에 풀어 `BOOT-INF/lib/*.jar:BOOT-INF/classes`를 classpath로 `javac --release <N>` 컴파일 → `docker/bbtg-override/override.jar`. `<N>`은 `inspect-stack`/빌드 파일의 Java 대상 버전. 호스트 JDK ≥ 17 전제(1차와 동일).
- `--probe-startup`: §2.3의 ①~④를 실행하고 `scheduled-startup.json` 기록(ShedLock이 없으면 `shedlock_lock_held_ok: null`). **권장 allowance도 계산해 출력·기록**한다(`recommended_allowance_seconds` = `ceil(startup_seconds × 2 × (1 + 병렬도/4))`를 `[10, 120]`으로, 병렬도는 `--batch-parallelism`, 기본 2) — 지시서(B4)는 이 값을 테스트 리터럴로 쓴다. 테스트 실행 시 `ScheduledLauncher`는 리터럴과 sys prop `test.scheduled.startup-allowance` 중 **큰 값**을 쓴다. 실패 시 exit 규칙은 §2.1(비-Boot → ②③만 실측 후 exit 0 + `injection_ok=false`; Boot 레이아웃 프로브 실패 → exit 3).
- 테스트 실행 루프: 1차 `run-batch-job`과 동일 단계. precheck는 `precheck_compose(compose, service="scheduled")`와 `service="scheduled-inject"`(주입 경로 테스트 클래스가 있고, `scheduled-startup.json`의 `injection_ok`가 `true`이거나 아직 프로브 전일 때 — `injection_ok=false`(비-Boot jar)면 `scheduled-inject`·override.jar를 요구하지 않는다) 둘 다 `--no-interpolate --format json` 기준으로: `profiles`, entrypoint(`scheduled-inject`는 `PropertiesLauncher` 문자열 — 신·구 패키지명 모두 허용), `/bbtg` 볼륨, `TZ`. 또한 **스키마 생성 권한 precheck**: admin 접속으로 `CREATE DATABASE bbtg_precheck_<run>` → `DROP`(실패 시 exit 3 + `--isolation lock` 안내).
- 인자는 1차 `run-batch-job`의 것을 **그대로 상속**(`--test-task --test-cmd --wiremock-url --batch-parallelism --run-id --no-coverage --include-tags --launch -- <args> --server-dir --test-timeout --skip-package` 포함; `--server-dir` 공유로 1차 실행기와 exec를 함께 머지)하고 `--db-admin-user --db-admin-password --build-override --probe-startup`을 추가한다. `--db-user`/`--db-password`를 생략하면 compose `scheduled` 서비스의 `SPRING_DATASOURCE_USERNAME`/`SPRING_DATASOURCE_PASSWORD`(리터럴)를 쓰고, db_per_test인데 앱 사용자를 끝내 알 수 없으면 exit 3(스키마별 GRANT 대상이 없으므로).
- 추가 sys props: `test.db.admin.{url,user,password}`, `test.scheduled.service=scheduled`, `test.scheduled.inject-service=scheduled-inject`, `test.scheduled.launcher-class`, `test.scheduled.startup-allowance`(실행기가 같은 산식으로 계산 — 프로브 기록값과 현재 `--batch-parallelism`로), `test.scheduled.max-await-seconds`, `test.scheduled.batch-map-dir`(기본 `.bbtg/artifacts/batch-map` — 런처가 진입점별 `trigger.overrides[]`·`zone`·`coexisting[]`을 여기서 읽는다; 진입점별 값을 sys prop으로 넘기지 않는다), `test.schema.base`(`settledb`), `test.schema.ddl`(쉼표 구분 파일 목록), `test.schema.registry`(= `batch-runs/<run_id>/schemas.txt`, append-only).
- **스키마 레지스트리와 정리**: `TestSchema.create`는 생성 직후 `test.schema.registry` 파일에 `+<schema>` 한 줄을, `drop()` 성공 시 `-<schema>` 한 줄을 **append-only**로 쓴다(JVM 전역 `ReentrantLock` + `FileChannel.lock()`으로 직렬화; 포크된 JVM이 여럿이어도 append-only 줄 단위라 찢어지지 않는다). 읽는 쪽은 `+`/`-`를 상쇄해 잔존 집합을 구한다. 실행기는 (a) 정상 종료 후 **이 run의** 스키마만 — 레지스트리 잔존 집합 ∪ `SHOW DATABASES LIKE '<base>\_T<runId>%'`(이스케이프, PostgreSQL은 `pg_namespace` 동등 질의) — 누수로 보고 **exit 4**(삭제하지 않음 — teardown 결함 신호), (b) **SIGINT/SIGTERM/타임아웃** 경로에서는 프로세스 그룹 kill → 컨테이너 정리 → **레지스트리 잔존 스키마만 `DROP`** → exit ≠ 0. 다른 run-id·다른 개발자의 스키마는 보지도 지우지도 않는다. 컨테이너 누수 검사(label `bbtg.run=<RUN_ID>`)는 1차와 동일하게 함께 수행한다(잔존 시 exit 4). 스키마 이름 길이: `<base>`(≤ 40) + `_T` + run-id(≤ 10, 1차 `valid_run_id`) + nonce 4 + seq 4 ≤ 60 < 64.
- `--launch -- <args>`: `scheduled-inject` 서비스 1회 실행(수동 진단). exit code 전파. `stdout_tail` 200줄.
- exit code: 1차와 동일(0/1/3/4).

### 4.3 템플릿 (`generate-scheduled-tests/templates/`)

지원 클래스 템플릿 10종(1차 `BatchLauncher`·`BatchMeta`·`Db` + 신설 `SchemaDb`·`TestSchema`·`ScheduledLauncher`·`InvokeLauncher`·`QuartzMeta`·`MiniJson`·`CronEval`)은 **같은 패키지**에 복사된다(`${PACKAGE}` 치환); 오버라이드 소스 4종은 고정 패키지 `io.bbtg.override`다(plan 부록 A.1 매니페스트). 1차 `BatchLauncher`는 `final class` + static 메서드이므로 **상속하지 않고** 복사·조립한다; `nextTid()`는 package-private static이라 같은 패키지 전제가 필요하다(지시서가 `BatchLauncher.java`도 함께 복사하도록 명시). `SchemaDb`·`TestSchema`는 1차 `Db` 템플릿 내부(`splitSqlStatements`·`CONNECT_TIMEOUT_MS`)에 의존하지 않는 **자립형**이다 — 프로젝트가 고유 `Db`를 재사용해도 그대로 컴파일된다.

**`TestSchema`** (`AutoCloseable`)

| 메서드 | 의미 |
|---|---|
| `static TestSchema create(String tid)` | **레지스트리 `+<schema>` 예약(CREATE보다 먼저 — 생성과 기록 사이의 중단 창을 없앤다)** → admin 커넥션으로 `CREATE DATABASE \`<base>_<tid>\`` → **`GRANT ALL ON \`<schema>\`.* TO '<app_user>'@'%'`(스키마별 명시 권한 — 와일드카드 GRANT나 `init-db` 최초 초기화에 의존하지 않음)** → `test.schema.ddl` 파일들을 세미콜론 분리 실행(`DELIMITER`·저장 프로시저 미지원, 문서화; `ddl_strategy=app_migration`이면 업무 DDL은 건너뛰고 `shedlock`/`QRTZ_*`/Spring Batch 메타만 — 인프라 판정은 **파일 이름**(`shedlock`·`quartz`·`spring-batch` 포함)으로만 하고 상위 디렉터리 이름은 보지 않는다). **CREATE/DDL/GRANT 실패 시 즉시 `DROP DATABASE IF EXISTS` 보상 후 `-` 기록 후 예외**(스키마 누수 방지). 정리 경로는 레지스트리 잔존 이름에 대해 항상 `DROP … IF EXISTS`를 쓴다(예약만 되고 생성 전 중단된 이름도 안전) |
| `SchemaDb db()` | 호스트에서 이 스키마에 접속하는 인스턴스 헬퍼(`execute`, `executeFile(path, Map)`, `update`, `count`, `decimal`, `string`, `strings`) — 1차 `Db`의 static API는 불변 |
| `String hostJdbcUrl()` | 테스트(호스트)용 URL |
| `String containerJdbcUrl()` | 앱 컨테이너용 URL(호스트명 `db`, DB명/`currentSchema` 치환) |
| `void drop()` / `close()` | `DROP DATABASE/SCHEMA` → 레지스트리 제거. `close()`는 `drop()`을 호출한다(SB4는 try-with-resources 또는 `finally` 안의 `drop()`/`close()`를 인정) |

이름 규칙(단일): `<base(≤40, 초과 시 절단)>_<tid>` — `tid = T<runId(≤10)><nonce 4><seq 4>` → 총 ≤ 60자(MySQL 64 제한). 누수 검사 패턴 `LIKE '<base>\_T<runId>%'`와 같은 접두를 공유한다.

**`ScheduledLauncher`** (`AutoCloseable`, 프로퍼티 경로)

| 메서드 | 의미 |
|---|---|
| `static ScheduledLauncher start(String tid, String entryStem, List<String> extraArgs, Duration startupAllowance)` | `entryStem`(batch-map `file_stem`)으로 `test.scheduled.batch-map-dir`(기본 `.bbtg/artifacts/batch-map`)`/<entryStem>.json`을 읽어 `trigger.overrides[]`·`trigger.zone`·`coexisting[]`(하드코딩 cron)을 얻는다 — 한 run 에 여러 진입점의 클래스가 섞여도 sys prop 충돌이 없다. 런타임 가드(§2.2 ②) → `fireAt = now + max(allowance, test.scheduled.startup-allowance)`; `overrides + extraArgs`의 `${FIRE_CRON}`→Spring 6필드, `${FIRE_CRON_QUARTZ}`→Quartz 7필드(연도 고정), `${FIRE_INITIAL_DELAY}`→allowance(ISO-8601) 치환; `docker compose run -d --name bbtg-<RUN>-<tid> --label bbtg.run=<RUN> -e TZ=UTC -e JAVA_TOOL_OPTIONS=<jacoco> <service> <args>`; run record `state=STARTED` |
| `void awaitDb(Db db, String countSql, int expected, Duration timeout)` | 500ms 폴링. 타임아웃 → `stop()` → `AssertionError("스케줄 미발화: fireAt=… allowance=…s timeout=…s — startup_allowance 를 늘리거나 주입 경로를 사용")` |
| `String awaitLog(Pattern, Duration)` | 진단 보조(`docker logs`); 단언 금지(SB6) |
| `void stop()` / `close()` | `docker stop -t 10` → `docker rm` → run record(`state=STOPPED|TIMEOUT`, exec bytes). 두 번 호출해도 안전 |

**`InvokeLauncher`** (주입 경로, 단발) — `static Result launch(String tid, String target, List<String> args, Duration timeout)`: 서비스 `test.scheduled.inject-service`, 인자 앞에 `--spring.main.sources=io.bbtg.override.BbtgOverrideConfig --bbtg.invoke.target=<target> --bbtg.invoke.exit=true`(Quartz는 `--bbtg.quartz.trigger=<group.name> --spring.quartz.auto-startup=false`) 부착, 1차와 같은 `run --rm` + tail drain + 타임아웃(`destroyForcibly` → `docker rm -f` → record → `AssertionError`) + run record. `Result`: `exitCode()`, `stdout()`, `stderr()`, `invoke()` → `Invoke{ok(), error(), exceptionFqn(), message(), durationMs(), async()}`(`BBTG_INVOKE` 라인 파싱; 라인이 없으면 `AssertionError("호출기 미기동: … injection.supported 확인")`).

**`QuartzMeta`** — `awaitTriggerRow(Db, prefix, triggerKey, Duration)`, `nudgeTrigger(Db, prefix, triggerKey)`(§2.4, 재시도 포함), `firedTriggers(Db, prefix)`(보조 관측).

**selftest 전용 `--dry-run` 진입점**(1차 `BatchLauncher --dry-run`과 같은 관례): `ScheduledLauncher --dry-run <tid> <batch-map.json> <allowanceSec> <extraArgs…>`는 docker를 호출하지 않고 치환된 플레이스홀더·조립된 docker 명령·런타임 가드 결과를 한 줄씩 출력한다(`BBTG_NOW` 환경변수로 현재 시각 주입 가능; 미지원 cron 문법은 `동거 하드코딩 cron <…> 미지원 cron 문법 — 보수적으로 발화 가능으로 처리` 메시지). `InvokeLauncher --dry-run <tid> <target> <args…>`는 부착된 인자(`--spring.main.sources…`, `--spring.batch.job.enabled=false`, `--spring.quartz.auto-startup=false`)를 포함한 명령을 출력한다.

**`override/io/bbtg/override/`** — `BbtgOverrideConfig`(`@Configuration`, `SchedulingConfigurer`, `ApplicationListener<ApplicationReadyEvent>`), `NoopTaskScheduler`, `InvokeRunner`, `QuartzTriggerRunner`(Quartz classpath 있을 때만 컴파일).

### 4.4 `check-test-code --profile scheduled` 규칙 (SB1~SB7)

대상 메서드: `@Test`/`@ParameterizedTest`/`@RepeatedTest`/`@TestFactory`. 대상 호출: `InvokeLauncher.launch(`, `ScheduledLauncher.start(`, `.awaitDb(`. 헬퍼 메서드 안의 호출은 추적하지 않는다(1차와 같은 한계, 문서화).

| 규칙 | 내용 | 위반 시 |
|---|---|---|
| SB1 | 인프로세스 실행 금지: `@SpringBootTest`, `SpringApplication.run`, `@EnableScheduling`, 대상 스케줄러 클래스 `new` | violation |
| SB2 | 관측 단언 필수: 마스킹 본문에서 `assert*` 호출 인자가 `Db.`/`TestSchema`/`db().` 조회 결과 또는 `awaitDb` 뒤의 DB 조회를 포함해야 함. `exitCode()`/`invoke().ok()`만 단언하면 위반 | violation |
| SB3 | 타임아웃 리터럴: 대상 호출 **모두**의 `Duration.ofX(N)` 리터럴, 각 ≤ 10분 | violation |
| SB4 | 격리: `isolation.mode=db_per_test`면 `TestSchema.create(` 사용 + try-with-resources 또는 `finally` 안의 `.drop()`/`.close()`; `lock` 모드면 1차 BB4(테이블 READ_WRITE) | violation |
| SB5 | 순서·수명: 메서드 본문에 setup 호출(`executeFile`/`execute`/`WireMockStubs.register`)이 **있다면** 모두 `ScheduledLauncher.start(`·`InvokeLauncher.launch(`보다 앞에 와야 한다(setup 선행; setup이 없는 `noTarget` 케이스는 위반 아님). `ScheduledLauncher`는 try-with-resources 또는 `finally { stop(); }` 안에서만 사용 | violation |
| SB6 | 로그 단언 금지(`awaitLog`·`stdout()`·`stderr()`를 assert 인자로 사용) | violation |
| SB7 | `@ResourceLock("batch:global", READ)` 선언(스키마 격리라도 1차 배치 테스트와 같은 스위트에서 돌 수 있으므로 유지; 1차 BB4의 전역 락 규칙과 호환) | violation |

### 4.5 compose 레시피 추가 (서비스 2개)

```yaml
  scheduled:                       # 프로퍼티 경로 — SUT 원래 entrypoint, 장기 실행
    build: { context: .., dockerfile: docker/Dockerfile }
    profiles: [scheduled]
    depends_on: { db: { condition: service_healthy } }
    environment:
      TZ: UTC
      SPRING_DATASOURCE_URL: jdbc:mysql://db:3306/settledb      # 테스트가 --spring.datasource.url 로 스키마별 URL 로 덮어쓴다
      SPRING_DATASOURCE_USERNAME: settle_user
      SPRING_DATASOURCE_PASSWORD: settle_pass
      JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}
    volumes:
      - ./jacoco-agent:/jacoco
      - ./jacoco-output:/jacoco-output
    entrypoint: ["java", "-jar", "/app/app.jar"]

  scheduled-inject:                # 주입 경로 — PropertiesLauncher + /bbtg 오버라이드, 단발
    build: { context: .., dockerfile: docker/Dockerfile }
    profiles: [scheduled]
    depends_on: { db: { condition: service_healthy } }
    environment: { TZ: UTC, SPRING_DATASOURCE_URL: jdbc:mysql://db:3306/settledb, SPRING_DATASOURCE_USERNAME: settle_user, SPRING_DATASOURCE_PASSWORD: settle_pass, JAVA_TOOL_OPTIONS: "${JAVA_TOOL_OPTIONS:-}" }
    volumes:
      - ./jacoco-agent:/jacoco
      - ./jacoco-output:/jacoco-output
      - ./bbtg-override:/bbtg:ro
    entrypoint: ["java", "-cp", "/app/app.jar", "-Dloader.path=/bbtg,BOOT-INF/classes,BOOT-INF/lib", "org.springframework.boot.loader.launch.PropertiesLauncher"]
```

DB 권한: 스키마별 `GRANT`는 `TestSchema.create`가 admin으로 직접 실행한다(§4.3) — `init-db/` 스크립트는 볼륨 최초 초기화에만 실행되어 기존 볼륨에서는 적용되지 않기 때문이다. DB 컨테이너 `command`에 `--default-time-zone=+00:00`을 추가한다(§2.3 시계 규칙). 누수 검사의 `LIKE '<base>\_T<runId>%'`는 `_`를 `\_`로 이스케이프한다(MySQL `LIKE`에서 `_`는 와일드카드).

`precheck_compose`는 1차 `run-batch-job/cli.py`의 함수를 `common_lib/coverage_tools.py`로 옮기고 `precheck_compose(compose_path, docker_cmd, service="batch")`로 서비스명을 매개변수화한다(기본값 유지로 1차 selftest 38/38·run-batch-job selftest 불변; 하이픈 디렉터리 간 import 문제 회피). `run-scheduled-job`은 `service="scheduled"`와 `"scheduled-inject"`로 두 번 호출한다.

### 4.6 `plan-tests --entry-kind scheduled` 케이스

| 케이스 | 전제 | 기대 |
|---|---|---|
| `happyPath_<method>_invoke` (injection.supported) | 대상 n행 setup | `invoke().ok()` + 처리 결과 행/상태 |
| `happyPath_<method>_property` (externalized) | setup → start(`${FIRE_CRON}`) | `awaitDb` 통과 + 1회 처리 흔적(근거 없으면 `note`) |
| `noTarget_<method>` (대상이 입력 테이블을 읽을 때만 — `parallel_safety.tables` 에 read/read_write 접근; insert 전용 대상은 미생성, `tables` 부재 시 미생성 + 계획 note 경고) | 대상 0행 | 변경 0, OK |
| `lockHeld_<method>` (ShedLock) | `shedlock` 선점 행(`lock_until` = 앱 시계 기준 +10m) | `shedlock` 행 불변 + 업무 DB 불변 |
| `errorPath_<method>_<external>` (외부 호출) | WireMock 5xx | 주입: `invoke().error()` + `exceptionFqn`; 프로퍼티: DB 불변(`awaitDb` 역단언은 타임아웃 기반이라 `note`로 한계 표기) |
| `asyncPath_<method>` (`@Async`) | 대상 n행 | `invoke().async()` + `awaitDb` 필수 |
| `quartzHappyPath_<job>_invoke` | 대상 n행 | `invoke().ok()` + DB |
| `quartzHappyPath_<job>_property` (cron 외부화) | start(`${FIRE_CRON_QUARTZ}`) | `awaitDb` |
| `quartzJdbcNudge_<job>` (quartz.jdbc, Should) | start → `awaitTriggerRow` → `nudgeTrigger` | `awaitDb` |
| `triggerStateRestored_<job>` (Quartz, 주입) | 1회 호출로 job store 를 채운 뒤 `TRIGGERS` 상태 스냅샷 | 다음 호출 후 스냅샷 동일 |
| `noInterference_<method>` (`coexisting[]` 에 외부화 작업, 주입) | 주입 경로 호출 | 동거 작업이 쓰는 테이블 불변 |

### 4.7 라우팅 결정표 보강

`commands/create.md`: `@RestController`/`@Controller` 있음 → `generate-tests`; 없으면 **항상** `inspect-batch --list`; kind가 `batch_job`/`runner`만 → `generate-batch-tests`; `scheduled_method`/`quartz_job`만 → `generate-scheduled-tests`; **둘 다** → 두 지시서를 배치 → 스케줄 순으로 수행하되 pre-step(compose·DDL·override.jar·probe)은 한 번만; 어느 쪽도 아니거나 Controller와 공존 → 사용자에게 확인. 캐시된 `index.json`은 라우팅에 쓰지 않는다.

`commands/run.md`: `*BatchBlackBoxTest`/`*RunBlackBoxTest` → `run-batch-job`; `*ScheduledBlackBoxTest`/`*QuartzBlackBoxTest` → `run-scheduled-job`; 혼합 선택 → 두 실행기를 순서대로, `--server-dir` 공유로 exec 함께 머지(E2E-S10).

## 5. 병렬 격리: 테스트별 DB 스키마

### 5.1 흐름

1. `tid = BatchLauncher.nextTid()`.
2. `try (TestSchema s = TestSchema.create(tid))` — 레지스트리 `+` 예약 → `CREATE DATABASE settledb_<tid>` → 스키마별 GRANT → DDL 적용(실패 시 즉시 `DROP IF EXISTS` 보상 + `-`). **DDL 전략**(`isolation.ddl_strategy`, `inspect-batch`/`prepare-test-env`가 판정): 앱이 Flyway/Liquibase/`spring.sql.init.mode=always`로 **스스로 업무 스키마를 초기화**하면 `app_migration` — 테스트는 업무 DDL을 적용하지 않고(중복 테이블 충돌 방지) 앱이 빈 스키마에 마이그레이션하게 두되 앱이 만들지 않는 인프라 DDL(`shedlock`/`QRTZ_*`/Spring Batch 메타)만 적용하며, 기동 시간 측정도 이 조건에서 한다(§2.2 allowance); 아니면 `files` — `00-init-schema.sql`, `02-shedlock.sql`, JDBC store면 `03-quartz-<db>.sql`. `spring.quartz.jdbc.initialize-schema=always`는 앱이 `QRTZ_*`만 만들므로 `03-quartz-<db>.sql`만 빼고 업무 스키마 전략은 바꾸지 않는다. Spring Batch가 classpath에 있고 메타 스키마 provisioning이 필요하면(1차 `batch.schema_init.provision_required` — 예: `@Scheduled`가 `JobLauncher`로 Job 실행) 두 전략 모두 `01-spring-batch-schema.sql`을 포함하고 경고한다. 판정 불가(커스텀 초기화 코드)면 `isolation.supported=false` → `lock` 모드.
3. setup SQL은 `s.db()`로 **런처 start 이전에** 실행.
4. 컨테이너 인자 `--spring.datasource.url=` + `s.containerJdbcUrl()`. `isolation.components`가 모두 `primary`인 진입점만 이 모드가 허용된다(§4.1) — Quartz JDBC store·ShedLock이 primary `DataSource`를 쓰면 함께 격리된다.
5. 단언은 `s.db()`.
6. `close()` → `DROP` → 레지스트리 제거(런처 타임아웃 경로도 try-with-resources로 보장).

### 5.2 락

스키마가 분리되므로 테이블 락은 불필요하다. `@ResourceLock("batch:global", READ)`만 선언(SB7). `--isolation lock`(스키마 생성 권한 없음 또는 `isolation.supported=false`): verdict `shared_scan` → 테이블 READ_WRITE + `batch:global` READ, `TestSchema` 미사용, SB4가 `lock` 규칙으로 검사.

### 5.3 DB 매트릭스

| DB | `db_per_test` | 스키마 생성 / GRANT / URL / 시계 | DDL 위치 |
|---|---|---|---|
| MySQL 8 | **지원(E2E 실측)** | ``CREATE DATABASE `<name>` `` / ``GRANT ALL ON `<name>`.* TO '<user>'@'%'`` / 경로의 DB명 치환 + `connectionTimeZone=UTC` / 서버 `--default-time-zone=+00:00` | `tables_mysql_innodb.sql`, ShedLock MySQL DDL |
| MariaDB | **지원(구문 selftest)** | MySQL과 동일 구문; MariaDB Connector/J는 `timezone=UTC` | 동일 |
| PostgreSQL | **이번 릴리스 미지원 → `lock` 모드 자동**(`isolation.supported=false, reason="postgresql db_per_test 미지원"`) | (Could, REQ-161) `CREATE SCHEMA` + `GRANT ALL ON SCHEMA`/`ALTER DEFAULT PRIVILEGES` + `?currentSchema=` + `options=-c TimeZone=UTC` + `tables_postgres.sql`·ShedLock PostgreSQL DDL — 설계만 | — |

스케줄 배치의 `lock` 모드는 DB 종류와 무관하게 동작한다(1차 락 모델). 스키마 격리는 MySQL/MariaDB에서만 지원하고, 그 사실을 README·`prepare-test-env` 출력(`isolation.db_per_test.reason`)에 명시한다.

### 5.4 1차 Job에 대한 opt-in (Could)

`inspect-batch --job X --isolation db-per-test`로 1차 shared_scan Job도 스키마 격리를 택할 수 있다(`BATCH_*` DDL을 목록에 포함). 이번 릴리스는 설계만(요구사항 🔵).

## 6. 데이터 흐름 (지시서 B0~B6)

1. **Pre-Step**: `prepare-test-env` → compose에 `scheduled`/`scheduled-inject` 서비스, `init-db/02-shedlock.sql`, (JDBC store) `03-quartz-<db>.sql`(`unzip -p <quartz jar> org/quartz/impl/jdbcjobstore/tables_<db>.sql`), `run-scheduled-job --build-override --probe-startup`(→ `scheduled-startup.json`).
2. **B0** `inspect-batch --scheduled …`/`--quartz …`(진입점별; `scheduled-startup.json`을 읽어 `injection` 기록), `--list`.
3. **B0.5~B3** 1차와 동일(`scan-test-assets --entry`, `inspect-stack`, `plan-tests --entry-kind scheduled`, `dependency-map --entry-kind scheduled`, `find-external-calls` → `inspect-batch --external-calls`, `derive-test-data --dependency-map`).
4. **B4** 코드 생성: 템플릿 복사(`BatchLauncher`·`BatchMeta` 포함 6종 + override 소스는 pre-step에서 이미 컴파일됨), 클래스 `{Pascal}ScheduledBlackBoxTest`/`{Pascal}QuartzBlackBoxTest`, 메서드별 `TestSchema`, 경로별 런처, `sql/{file_stem}-setup.sql`(teardown은 `DROP`이 대신함), `wiremock/{file_stem}-…json`(`/t/${TID}/`).
5. **B5** `check-test-code --profile scheduled --batch-map …`.
6. **B6** `run-scheduled-job …` → `assess-coverage` → `assess-mutation`(`--restart-cmd "docker compose … build scheduled scheduled-inject"`, `--test-cmd "… run-scheduled-job … --no-coverage"`).

## 7. 테스트 코드 패턴 (발췌)

```java
@Execution(CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class SettleSchedulerSettleDailyScheduledBlackBoxTest {

    @Test
    void happyPath_settleDaily_invoke() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {                                   // CREATE DATABASE settledb_<tid> + DDL
            s.db().executeFile("sql/settle-scheduler-settle-daily-setup.sql", Map.of("TID", tid));
            InvokeLauncher.Result r = InvokeLauncher.launch(tid,
                    "com.example.settle.schedule.SettleScheduler#settleDaily",
                    List.of("--spring.datasource.url=" + s.containerJdbcUrl()),
                    Duration.ofMinutes(2));
            assertTrue(r.invoke().ok(), r.stderr());
            assertEquals(3, s.db().count("SELECT COUNT(*) FROM SETTLEMENT WHERE status = 'DONE'"));
            assertEquals(0, s.db().count("SELECT COUNT(*) FROM ORDERS WHERE status = 'PENDING'"));
        }
    }

    @Test
    void happyPath_settleDaily_property() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/settle-scheduler-settle-daily-setup.sql", Map.of("TID", tid));   // setup 은 start 이전 (SB5)
            try (ScheduledLauncher app = ScheduledLauncher.start(tid,
                    List.of("--spring.datasource.url=" + s.containerJdbcUrl(),
                            "--app.settle.cron=${FIRE_CRON}"),                                          // 런처가 fireAt 으로 치환
                    Duration.ofSeconds(20))) {
                app.awaitDb(s.db(), "SELECT COUNT(*) FROM SETTLEMENT WHERE status = 'DONE'", 3, Duration.ofSeconds(60));
                assertEquals(1, s.db().count("SELECT COUNT(DISTINCT processed_at) FROM SETTLEMENT"));   // 1회 처리 흔적
            }                                                                                           // stop() → docker stop/rm
        }
    }

    @Test
    void lockHeld_settleDaily() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().execute("INSERT INTO shedlock(name, lock_until, locked_at, locked_by) VALUES ('settleDaily', UTC_TIMESTAMP(3) + INTERVAL 10 MINUTE, UTC_TIMESTAMP(3), 'other-node')");   // 앱 시계(UTC) 기준
            s.db().executeFile("sql/settle-scheduler-settle-daily-setup.sql", Map.of("TID", tid));
            String lockedAtBefore = s.db().string("SELECT locked_at FROM shedlock WHERE name = 'settleDaily'");
            InvokeLauncher.Result r = InvokeLauncher.launch(tid, "com.example.settle.schedule.SettleScheduler#settleDaily",
                    List.of("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofMinutes(2));
            assertTrue(r.invoke().ok());                                                                       // skip 은 예외가 아님
            assertEquals(lockedAtBefore, s.db().string("SELECT locked_at FROM shedlock WHERE name = 'settleDaily'"));
            assertEquals(3, s.db().count("SELECT COUNT(*) FROM ORDERS WHERE status = 'PENDING'"));           // 잠겨서 처리 안 됨
        }
    }
}
```

## 8. 에러 처리

| 상황 | 동작 |
|---|---|
| 스키마 생성 권한 없음 | precheck exit 3(`--isolation lock` 또는 `--db-admin-*` 안내); 테스트 중이면 `TestSchema.create` → `AssertionError("스키마 생성 실패: …")` |
| DDL 적용 실패 | `TestSchema.create`가 `DROP` 보상 후 예외(스키마 누수 없음) |
| override.jar 미빌드 / `scheduled-startup.json` 없음 | precheck exit 3 + `--build-override --probe-startup` 안내; `inspect-batch`는 `injection.supported="unknown"` 경고 |
| `spring.main.sources` 무시(커스텀 Main) 또는 `loader.path` 오류 | `--probe-startup` 단계에서 exit 3(로그 tail); 테스트 중이면 `BBTG_INVOKE` 미출력 → `InvokeLauncher` 타임아웃 → `AssertionError("호출기 미기동: …")` |
| 하드코딩 cron + 주입 불가 | `inspect-batch`가 `unsupported`로 등재, 출력에 외부화 가이드: "`@Scheduled(cron = \"${app.<name>.cron:0 0 3 * * *}\")`처럼 기본값 있는 플레이스홀더로 바꾸면 운영 동작은 그대로이고 테스트가 가능해진다" |
| 프로퍼티 경로 미발화 | `awaitDb` 타임아웃 → stop → `AssertionError("스케줄 미발화: …")` |
| 호출 중 예외 | exit 1 + `result=ERROR exception=…`; 테스트는 `invoke().error()`와 DB로 단언 |
| Quartz scheduler 미시작/`jobWasExecuted` 미도달 | `result=ERROR exception=SchedulerNotStarted|TimeoutException` exit 1 |
| JDBC nudge 대상 행 미생성 | `awaitTriggerRow` 타임아웃 → `AssertionError("QRTZ_TRIGGERS 에 <key> 행 없음 — 트리거 빈/프리픽스 확인")` |
| 컨테이너·스키마 잔존(정상 종료 후) | `run-scheduled-job` exit 4, 목록 출력, 삭제하지 않음 |
| SIGINT/SIGTERM/테스트 타임아웃 | 프로세스 그룹 kill → 컨테이너 정리 → 레지스트리 스키마 DROP → exit ≠ 0 |
| 두 `TaskScheduler` 빈 충돌 | 오버라이드는 빈을 등록하지 않고 `SchedulingConfigurer`만 쓰므로 발생하지 않음 |

## 9. 테스트 전략

### 9.1 fixture `tests/springboot-scheduled`

Spring Boot 3.2.5, MyBatis, MySQL, `spring-boot-starter-quartz`(JDBC store, `QRTZ_`), ShedLock(`shedlock-spring` + `shedlock-provider-jdbc-template`, `usingDbTime()` **미사용** — 앱 시계 기준을 fixture로 검증).

| 진입점 | 형태 | 역할 |
|---|---|---|
| `SettleScheduler#settleDaily` | `@Scheduled(cron = "${app.settle.cron}")` + `@SchedulerLock("settleDaily")` + `@Transactional` | externalized + ShedLock — 두 경로, lockHeld |
| `CleanupScheduler#purgeExpired` | `@Scheduled(cron = "0 0 3 * * *")` 하드코딩 | 주입 경로만; `unsupported` 가이드 경로는 selftest(주입 불가 jar 시뮬레이션)로 |
| `RateRefresher#refresh` | `@Scheduled(fixedDelayString = "${app.rate.delay}", initialDelayString = "${app.rate.initial}")` + WireMock 환율 호출 | fixedDelay 외부화 + errorPath(5xx) |
| `ReportMailer#sendAsync` | `@Scheduled(cron = "${app.report.cron}")` + `@Async` | asyncPath(`awaitDb` 필수) |
| `NightlyReportJob` | `QuartzJobBean`, `JobDetail` + `CronTrigger` 빈, cron 외부화 `${app.quartz.cron}`, JDBC store | quartz.jdbc — 주입 `triggerJob`, 프로퍼티 경로(Quartz cron), JDBC nudge |
| `HealthPingJob` | `Job` 구현, cron 하드코딩, 같은 JDBC store | quartz.jdbc 하드코딩 — 주입 경로 |

업무 테이블: ORDERS/SETTLEMENT/RATE_CACHE/REPORT + `shedlock` + `QRTZ_*`. `@EnableScheduling`·`@EnableAsync`·`@EnableSchedulerLock(defaultLockAtMostFor = "PT10M")`.

### 9.2 하네스·selftest

- `tests/run_tests.py` 배치 fixture 케이스 10건 추가(요구사항명세 부록 A가 정본): `inspect-batch --list`, `--scheduled` 3건(settleDaily·purgeExpired·refresh), `--quartz settle.nightly`, `prepare-test-env`, `plan-tests scheduled`, `dependency-map scheduled`, `check-test-code scheduled` valid/invalid → **50케이스**(23 + 17 + 10). pre_cases(jar 빌드·`--list` 전제)는 1차와 같이 케이스 수에 포함하지 않는다.
- selftest 신설 2종 → **17스위트**: `run-scheduled-job`(가짜 docker, 레지스트리/누수/SIGINT 경로, precheck 서비스 2개), `generate-scheduled-tests`(override 소스를 H2 + 최소 Spring 컨텍스트로 컴파일·기동해 ① no-op 스케줄러가 `@Scheduled`를 막고 ② `ApplicationReadyEvent` 후 대상 메서드가 1회 호출되고 ③ `System.exit` 대신 테스트용 `ExitHandler`로 코드 0/1이 계산되는지; Quartz RAM 스케줄러로 `pauseTrigger`+`triggerJob` 경로). `inspect-batch`/`check-test-code`/`plan-tests`/`entry_point` selftest 확장.
- 1차 selftest 기대값 불변(15스위트 green 유지), Python 3.9, tree-sitter 폴백 모드 green(폴백에서 못 하는 판정은 SKIP 표시).

### 9.3 E2E (`tests/e2e/scheduled/run_e2e.py`, Docker) — REQ 매핑은 요구사항명세 매트릭스에서

| 케이스 | 검증 |
|---|---|
| E2E-S1 | 고정 산출물 존재 + `check-test-code --profile scheduled` 전부 exit 0 |
| E2E-S2 | `run-scheduled-job` 전체 green(6 진입점 ≥ 14 테스트), 커버리지 ≥ 70% PASS, `assess-mutation`(SettleScheduler.settleDaily, 1차와 동일 게이트) PASS 기록이 `mutation/`에 존재, 0건 실행 → exit 1 + "실행 건수 0" (뮤테이션은 REQ-153 예산 안에 포함) |
| E2E-S3 | externalized 진입점의 프로퍼티 경로·주입 경로 테스트 **둘 다** green, 프로퍼티 경로 run record `state=STOPPED`, 컨테이너 잔존 0 |
| E2E-S4 | lockHeld: `shedlock` 행 불변 + 업무 DB 불변 |
| E2E-S5 | Quartz: 주입 `triggerJob` green(JDBC store, 실행 전후 `TRIGGER_STATE` 스냅샷 동일), 프로퍼티 경로(Quartz cron) green, JDBC nudge **5회 반복 중 ≥ 4회** green + flake율을 요구사항 매트릭스 Coverage 줄에 기록 |
| E2E-S6 | 스키마 격리 병렬: 병렬도 4로 5회 반복 green, `max_concurrency ≥ 3`, 반복 후 `SHOW DATABASES LIKE 'settledb\_T<runId>%'` 0건, 레지스트리 잔존 집합 비어 있음, 스키마 생성 평균 시간 기록 |
| E2E-S7 | 하드코딩 진입점 주입 경로 green; `asyncPath` green |
| E2E-S8 | 타임아웃(diagnostic): `startup_allowance=1s` → "스케줄 미발화" AssertionError + 컨테이너·스키마 잔존 0 |
| E2E-S9 | SIGINT 중 정리: 컨테이너 잔존 0, **레지스트리 스키마 DROP 완료**, exit ≠ 0 |
| E2E-S10 | 1차 배치 fixture와 2차 fixture 테스트를 한 run-id로 순차 실행 → exec 머지·누수 검사 정상 |
| E2E-S11 | 정적: README/`plugin.json`(1.3.0)/`ci.yml` 주석(50케이스/17스위트)/라우팅 문구 |
| E2E-S12 | `run_tests.py` 50/50, `run_selftests.py` 17/17, compileall |
| E2E-S13 | **무간섭**: `RateRefresher`의 외부화 delay를 테스트 창 안(5초)으로 둔 상태에서 `settleDaily`를 주입 경로로 호출 → `RATE_CACHE` 불변(Quartz `auto-startup=false`·no-op 스케줄러·Batch 비활성이 실제로 동거 작업을 막는지); 프로퍼티 경로에서 대상 외 외부화 cron이 `-`로 덮여 `REPORT` 불변; **런타임 가드**: `test.scheduled.coexisting-crons`에 "지금 +20초" cron을 넣은 프로퍼티 경로 start가 컨테이너를 띄우지 않고 "관측 창 안에 발화" AssertionError |
| E2E-S14 | **lock 모드 + exit 4**: `--isolation lock`으로 생성한 클래스 1개가 green(테이블 READ_WRITE + `batch:global` READ); diagnostic 테스트가 의도적으로 `drop()`을 생략 → `run-scheduled-job` exit 4 + 잔존 스키마명 출력 + 삭제되지 않음(이후 E2E 스크립트가 직접 DROP) |

exactly-once 단언(§7 `COUNT(DISTINCT processed_at)`)은 첫 발화 뒤 **`fixedDelay`/cron 주기 1회분을 더 기다린 후** 측정한다(두 번째 발화가 단언 뒤에 오는 창을 닫기 위해; 1회 발화 cron은 연 1회라 사실상 즉시 측정 가능).

E2E 전체 소요 상한 ≤ 2400초(잠정; 첫 측정 후 1회 개정 규칙).

## 10. 문서

README KO/EN: 특징 1줄, **그레이박스 한계 문단**(주입 경로는 bbtg 빈 3개(`BbtgOverrideConfig`, BeanDefinitionRegistryPostProcessor `bbtgLastSchedulingConfigurerRegistrar`, `LastSchedulingConfigurer`)가 SUT 컨텍스트에 들어감; 프로퍼티 경로는 참 블랙박스), 구조 트리(`run-scheduled-job/`, `generate-scheduled-tests/` + `templates/override/`), 스킬 표 2행, fixture 표 1행, 라우팅 결정표, `examples/scheduled/`. `plugin.json` 1.3.0, keywords `scheduled`, `quartz`, `shedlock`. 설계·요구사항 링크.

## 11. 한계 (이번 릴리스)

- 주입 경로는 그레이박스다. 업무 빈·설정·프로파일은 불변이고 bbtg 빈 3개(`BbtgOverrideConfig`, BeanDefinitionRegistryPostProcessor `bbtgLastSchedulingConfigurerRegistrar`, `LastSchedulingConfigurer`)만 추가된다(`InvokeRunner`·`QuartzTriggerRunner`는 빈이 아닌 static 헬퍼).
- `@Scheduled`의 `scheduler` 속성(별도 스케줄러 지정)은 no-op 차단 대상이 아니다 — 경고.
- SUT가 `SchedulingConfigurer`로 `registrar.addCronTask`처럼 **프로그램적으로 등록한 작업**은 탐지되지 않는다(no-op 스케줄러는 차단함).
- 호출기는 ShedLock skip 여부를 알 수 없다 — 테스트가 DB로 판정.
- `@Async` 드레인은 Spring 풀 빈만 본다 — 빈 없는 실행기나 `TaskExecutor` 빈 모호성으로 폴백한 `SimpleAsyncTaskExecutor`의 작업은 주입 경로에서 완료 전에 JVM이 종료된다(§2.3 규칙 5). 실행기를 고정하거나 프로퍼티 경로를 쓴다.
- 운영 중 DB에만 등록된 Quartz 트리거는 정적 탐지 불가 — JDBC nudge는 테스트가 키를 직접 지정하면 동작.
- 스키마 격리는 `CREATE DATABASE/SCHEMA` 권한 + 모든 컴포넌트가 primary `DataSource`를 쓸 때만. 아니면 `--isolation lock`.
- 프로퍼티 경로의 `startup_allowance`는 환경 의존 — 프로브 측정 ×2 기본, 미발화 진단 힌트.
- BB/SB 규칙은 헬퍼 메서드 안의 런처 호출을 추적하지 않는다.
- 1차 shared_scan Job의 스키마 격리 opt-in은 설계만(Could).

## 12. 구현 추적표

이 표의 모든 항목은 **미구현(계획)**이다. §3~§4에서 "확장"·"신설"로 표시한 변경은 전부 이 표의 작업으로 수행되며, 1차 코드(`entry_point.py`, `inspect-batch`, `run-batch-job`, `BatchLauncher.java`, `check-test-code` BB1~BB7, `tests/e2e/batch`)만 현재 존재한다.

| # | 항목 | 컴포넌트 | 검증 |
|---|---|---|---|
| 0 | `entry_point.py` kind 2종 + `load_batch_map` 분기 + 저장값 우선 `file_stem` | common_lib | selftest |
| 1 | fixture `springboot-scheduled` + 하네스 10케이스(red) | tests | run_tests |
| 2 | E2E 스켈레톤 S1~S12(red) | tests/e2e/scheduled | — |
| 3 | `inspect-batch` 확장(`detect_sched.py`, `injection`/`isolation` 판정, `--prefer-property`, `--isolation`) | inspect-batch | selftest + 하네스 |
| 4 | `prepare-test-env` 확장(DataSource 다중 탐지 포함) | prepare-test-env | selftest |
| 5 | `plan-tests`/`dependency-map`/`derive-test-data`/`scan-test-assets` kind 분기 | 각 스킬 | selftest + 하네스 |
| 6 | `check-test-code --profile scheduled` SB1~SB7 | check-test-code | selftest + validate-fixtures |
| 7 | 템플릿 4종 + override 소스(async 드레인, Quartz pause/resume) + `run-scheduled-job`(`--build-override`, `--probe-startup` 4항목, 레지스트리·run-id 범위 누수·SIGINT 정리) + `precheck_compose`를 `common_lib`로 이동(`service` 매개변수, 기본 `batch`) | generate-scheduled-tests, run-scheduled-job, common_lib | selftest(H2 + 최소 컨텍스트, 가짜 docker); 1차 selftest 불변 |
| 8 | 지시서 SKILL.md + 라우팅 | generate-scheduled-tests, commands | E2E-S11 |
| 9 | 고정 산출물 생성(LLM) + Docker E2E S1~S10 + `examples/scheduled/` | — | E2E |
| 10 | README/plugin 1.3.0/CI + 최종 회귀 + 매트릭스 100% | docs | E2E-S11·S12 |

## 13. 리스크와 대응

| 리스크 | 영향 | 대응 |
|---|---|---|
| `loader.path` 구성이 Boot 버전별로 달라 기동 실패 | 주입 경로 전체 불가 | `--probe-startup` 실측이 정답(§2.3), 실패 시 exit 3과 로그; externalized는 프로퍼티 경로로 계속 지원 |
| SUT가 Boot 로더가 아닌 레이아웃 | 주입 불가 | MANIFEST 실측으로 `injection.supported=false`; hardcoded는 `unsupported` + 외부화 가이드; `scheduled` 서비스는 원래 entrypoint라 프로퍼티 경로 정상 |
| 실 cron이 테스트 중 우연히 발화(주입 경로) | 결과 오염 | `@Scheduled`는 no-op 스케줄러로 완전 차단; Quartz는 `auto-startup=false` + 개별 `pauseTrigger` 후 `start()` — fixture E2E-S5·S7로 검증 |
| `oneShotCron` 시각을 기동이 넘김 | 미발화 | allowance = 측정 ×2(≥10s); 미발화 메시지에 보정 안내; 주입 경로 기본 권장 |
| 기동 직후 발화(fixedDelay `initialDelay=0`)와 setup 경쟁 | 대상 0행 처리 | SB5 setup 선행 규칙으로 구조적으로 제거 |
| 스키마 생성이 느린 DB | 테스트 시간 증가 | E2E-S6 실측 기록; PostgreSQL은 추정치 표기; `--isolation lock` 대안 |
| Quartz/ShedLock이 별도 DataSource | 격리 누락 → 교차 간섭 | `isolation.components` 판정으로 `supported=false` → `lock` 모드 자동 전환 |
| 테스트 중단으로 스키마 잔존 | DB 오염 | 레지스트리 기반 SIGINT 정리(E2E-S9); 정상 종료 후 잔존은 exit 4로 드러냄 |
| `QRTZ_FIRED_TRIGGERS` 관측 flaky | 거짓 실패 | 단언은 업무 DB만; FIRED_TRIGGERS는 보조 |
| `BatchLauncher.nextTid()` package-private 전제 | 컴파일 오류 | 템플릿 6종 동일 패키지 복사를 지시서가 강제, E2E-S1 컴파일 검증 |

## 14. 3-벤더 리뷰 반영 내역

### 1라운드 (초안, 2026-10-17) — GPT(kiro gpt-5.6-terra) 10건 needs_revision, Claude Sonnet 14건 needs_revision, Gemini 슬롯(agy) 4분 타임아웃

| 출처 | 소견 | 판정 | 반영 |
|---|---|---|---|
| GPT I1 / Claude I8 | 비-Boot 레이아웃에서 프로퍼티 경로가 PropertiesLauncher에 묶여 기동 불가; `loader.path`에 `BOOT-INF/classes` 누락; `--release` 미지정 | 채택 | compose 서비스 2분리(`scheduled` 원래 entrypoint / `scheduled-inject`), `loader.path=/bbtg,BOOT-INF/classes,BOOT-INF/lib`, `javac --release`, 프로브 실측 |
| GPT I2 / Claude I1 | `load_batch_map`이 새 kind를 읽지 못함; `file_stem` 파생 불일치; 소비자 분기 누락 | 채택 | §3.1 전면 재작성(분기·저장값 우선·소비자 열거), §12 #0/#5 |
| GPT I3 / Claude I5 | `SmartInitializingSingleton` 시점 경합, `SpringApplication.exit`가 JVM을 끝내지 않음, `@Async` 완료 장벽 없음 | 채택 | `ApplicationReadyEvent`, `System.exit(SpringApplication.exit(...))`, async 드레인(2라운드에서 확정) |
| GPT I4 | 스키마 정리 의미 혼재, DDL 실패 시 누수, SIGINT 정리 없음 | 채택 | 레지스트리 + 정상/중단 경로 분리, DROP 보상 |
| GPT I5 / Claude I9 | `skipped=true`는 산출 불가 | 채택 | 필드 삭제, lockHeld는 전후 DB 비교, 시계 규칙 |
| GPT I6 | `QRTZ_FIRED_TRIGGERS`는 일시적이라 단언 불가 | 채택 | 업무 DB가 유일 단언 근거, FIRED_TRIGGERS는 보조 |
| GPT I7 / Claude I10 | fireAt 계산 불일치, setup이 start 뒤 | 채택 | 런처가 fireAt 계산, SB5 setup 선행, Quartz 7필드 cron, `zone` 반영 |
| GPT I8 | Quartz/ShedLock 별도 DataSource면 격리 누락 | 채택 | `isolation.components` 판정 → `lock` 자동 전환 |
| GPT I9 / Claude I12 | 요구사항명세 부재 | 채택(워크플로우상 다음 단계) | 머리말에 요구사항명세 경로·REQ-044 대체 명시, `--prefer-property` 정의 |
| GPT I10 / Claude I2 | `BatchLauncher`는 final → 상속 불가; `-d`+`--rm` | 채택 | 복사·조립, 같은 패키지 전제, `-d` + 명시 rm |
| Claude I3 | CLI choices/상호배타 그룹/exit 2 계약 미반영 | 채택 | §4.1 인자 명세 |
| Claude I4 | SB 규칙 수 불일치, 대상 호출 미정의 | 채택 | SB1~SB7 통일, 대상 호출 명시, batch 프로파일 비상속 |
| Claude I6 | `idleWaitTime`은 억제 수단 아님; `pauseAll` 근거 | 채택 | `auto-startup=false` + 개별 `pauseTrigger` + `start()`, 근거 서술 |
| Claude I7 | 빈 스키마에서 JDBC nudge 순서 오류 | 채택 | start → `awaitTriggerRow` → nudge → `awaitDb` |
| Claude I11 | `TestSchema` API 불일치 | 채택 | §4.3 API 표 |
| Claude I13 | precheck `--no-interpolate`, `_` 이스케이프 | 채택 | §4.2·§4.5 |
| Claude I14 | `injection.supported` 근거 이원화, `isClustered`/`@Async` 경고 | 채택 | MANIFEST 실측 + 프로브 단일 근거, 경고 추가 |

### 2라운드 (개정판) — Gemini 슬롯 폴백 kiro glm-5 출력 불완전(체인 실패) → Claude Sonnet `design-doc-reviewer` 16건 needs_revision

| 소견 | 판정 | 반영 |
|---|---|---|
| I1 `@Async` + `exit=true`가 비동기 작업을 끊음 | 채택 | 호출기가 Spring 실행기 드레인 후 종료(`AsyncDrainTimeout`), 비-Spring 실행기는 경고 + `awaitDb` |
| I2 Batch Job·Runner·동거 스케줄이 두 경로에서 실행됨 | 채택 | `--spring.batch.job.enabled=false` 상시 부착, 외부화 동거 작업 무력화(`-`, `PT24H`, 먼 미래 Quartz cron), 하드코딩 동거 작업은 경고·프로퍼티 경로 `unsupported`, Runner 경고, `coexisting[]` 기록 |
| I3 누수 검사가 run 범위를 넘음, 이름 길이 미정의 | 채택 | `LIKE '<base>\_T<runId>%'`, 레지스트리 잔존 집합, 길이 예산 ≤ 60 |
| I4 allowance가 부하 조건과 다름, 복구 없음 | 채택 | `scheduled` 서비스를 빈 프로브 스키마로 측정 × 2 × (1 + 병렬도/4), 최대 120초, 실측 기동 시간 포함 메시지, best-effort 명시 |
| I5 Quartz `auto-startup=false` 부착 범위 불일치 | 채택 | 모든 대상에 부착(Quartz classpath 시) |
| I6 JDBC store `PAUSED` 영구화(lock 모드) | 채택 | 종료 직전 `resumeTrigger` 복원 |
| I7 UTC 의미가 컬럼·세션 TZ에 의존 | 채택 | DB `--default-time-zone=+00:00`, URL `connectionTimeZone=UTC`, 공식 ShedLock DDL, 프로브 실측 |
| I8 프로퍼티 경로 lockHeld는 공허 | 채택 | lockHeld는 주입 경로 전용 |
| I9 fixedDelay/initialDelay 규칙 자기모순 | 채택 | 결정표 |
| I10 레지스트리 원자성, `init-db` GRANT가 기존 볼륨에 미적용 | 채택 | append-only + `FileChannel.lock`, `TestSchema.create`가 스키마별 GRANT, 프로브 ③ |
| I11 무간섭·lock 모드·exit 4 E2E 부재, exactly-once 창 | 채택 | E2E-S13·S14 추가, 주기 1회분 추가 대기 |
| I12 compose entrypoint 하드코딩, MANIFEST `PropertiesLauncher` 오판 | 채택 | `prepare-test-env`가 `launcher_class` 기록, `JarLauncher`/`PropertiesLauncher`/`WarLauncher` 인정 |
| I13 SB5 문구가 setup 없는 테스트를 위반 처리 | 채택 | "있다면 선행" + `launch(`도 대상 |
| I14 `precheck_compose` 공유 방법 미정 | 채택 | `common_lib`로 이동, `service="batch"` 기본 |
| I15 마이그레이션 도구와 DDL 충돌 | 채택 | `ddl_strategy=files|app_migration`, 판정 불가 → `lock` |
| I16 nudge 2회 발화/미발화 경쟁 | 채택(문서화) | best-effort·Should 유지·S5 flake율 기록 |
| glm-5(부분 출력) "계획 vs 기존 상태 불명확" | 채택 | §12 머리말에 "전부 미구현(계획)" 명시 |

기각한 소견: 없음. 모든 소견이 위치·근거가 있는 결함이었다.
