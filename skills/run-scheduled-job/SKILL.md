---
name: run-scheduled-job
description: >
  Use when the user asks to run generated scheduled-job (@Scheduled / Quartz) black-box tests and measure coverage —
  e.g. '스케줄 테스트 실행하고 커버리지 측정해줘', 'run the scheduled black-box tests'.
  generate-scheduled-tests 가 만든 *ScheduledBlackBoxTest·*QuartzBlackBoxTest 를 실행합니다. pre-step 으로 오버라이드 jar 빌드
  (--build-override)와 기동 프로브(--probe-startup)를 수행하고, 테스트별 DB 스키마 레지스트리·컨테이너/스키마 누수·중단 시 정리를 맡습니다.
license: Apache-2.0
metadata:
  author: custom
  version: "1.0"
  compatibility: "Java 8-21 SUT (host JDK 17+), Spring Boot 2.7/3.x, Spring Framework 5.3/6.x, plain Java, @Scheduled/Quartz/ShedLock/Timer/Executor/cron, Docker Compose, MySQL/MariaDB, Maven/Gradle/Ant/Eclipse"
---

# run-scheduled-job

스케줄 배치 블랙박스 테스트 실행기입니다. 테스트 코드가 `ScheduledLauncher`(프로퍼티 경로: SUT 원래 entrypoint 를 1회 발화 값으로 띄움)와
`InvokeLauncher`(주입 경로: `scheduled-inject` 서비스로 대상 메서드를 1회 호출)로 컨테이너를 실행하고, 이 스킬은 그 주변의
pre-step·인프라·커버리지·정리를 맡습니다. 1차 `run-batch-job` 의 인자와 동작을 그대로 상속하며, 공통 로직은
`common_lib.coverage_tools`, `common_lib.startup_probe`, `common_lib.run_resources`(스키마 레지스트리·누수·override 빌드 — 3a `run-listener-tests` 와 공유)를 재사용합니다.

**프로퍼티 경로는 best-effort, 주입 경로가 기본**입니다. 프로퍼티 경로는 SUT 를 바꾸지 않는 참 블랙박스지만 기동 시간·하드코딩된
동거 작업에 따라 결과가 흔들릴 수 있고, 주입 경로는 bbtg 빈 3개(`BbtgOverrideConfig`, BeanDefinitionRegistryPostProcessor `bbtgLastSchedulingConfigurerRegistrar`, `LastSchedulingConfigurer`)가 SUT 컨텍스트에 들어가는 그레이박스입니다.

## 사용 순서

1. **오버라이드 jar 빌드** (SUT jar 를 다시 만들 때마다)

   ```bash
   mvn -q -DskipTests package
   python3 "$CLAUDE_PLUGIN_ROOT"/skills/run-scheduled-job/cli.py \
     --project-dir . --docker-compose docker/docker-compose.yml --build-override
   ```

   batch-map 에 `injection.mode: agent` 가 있으면 같은 명령에 `--build-agent` 를 더합니다(아래 "`--build-agent`"). 비 Boot 앱(F3·F5·F8)은 1·2단계가 건너뛰어지고 `--build-agent` 만 의미가 있습니다.

2. **기동 프로브** (오버라이드 jar 를 만든 뒤 1회)

   ```bash
   python3 "$CLAUDE_PLUGIN_ROOT"/skills/run-scheduled-job/cli.py \
     --project-dir . --docker-compose docker/docker-compose.yml --probe-startup \
     --probe-shedlock-target com.example.settle.schedule.SettleScheduler#settleDaily
   ```

3. **테스트 실행**

   ```bash
   python3 "$CLAUDE_PLUGIN_ROOT"/skills/run-scheduled-job/cli.py \
     --project-dir . --docker-compose docker/docker-compose.yml --project-name myapp \
     --test-classes SettleSchedulerSettleDailyScheduledBlackBoxTest,SettleNightlyQuartzBlackBoxTest --base-package com.example.settle \
     --db-url jdbc:mysql://localhost:13307/settledb --db-user settle_user --db-password … \
     --db-admin-user root --db-admin-password … --wiremock-url http://localhost:9091
   ```

## `--build-override` (pre-step)

`skills/generate-scheduled-tests/templates/override/io/bbtg/override/` 의 Java 소스 4종(`BbtgOverrideConfig`, `NoopTaskScheduler`,
`InvokeRunner`, `QuartzTriggerRunner`)을 `docker/bbtg-override/src/` 에 복사하고, SUT fat jar(`target/*.jar` 또는 `build/libs/*.jar`)를
임시 디렉터리에 풀어 `BOOT-INF/lib/*.jar` + `BOOT-INF/classes` 를 classpath 로 `javac --release <N>` 컴파일한 뒤
`docker/bbtg-override/override.jar` 를 씁니다. compose `scheduled-inject` 서비스가 이 디렉터리를 `/bbtg` 로 연결합니다.

- `<N>` 은 pom 의 `maven.compiler.release`/`java.version`(Gradle 은 toolchain/`release`/`sourceCompatibility`)이며, 없으면 17. `--java-release` 로 지정할 수 있습니다.
- 호스트 javac 는 17 이상이어야 합니다(`$JAVA_HOME/bin/javac` → PATH 순, `--javac` 로 지정 가능).
- `BOOT-INF/lib` 에 `quartz-<버전>.jar` 가 없으면 `QuartzTriggerRunner` 는 복사·컴파일하지 않습니다(이전 빌드의 소스도 지웁니다).
- jar 없음, JDK < 17, SUT 대상 Java < 17, 비-Boot 레이아웃, 컴파일 실패 → 종료 코드 3.

## `--build-agent` (pre-step, 4b)

batch-map 중 `injection.mode: agent`(하드코딩 지연·주기·크론의 Timer·Executor·`TaskScheduler`, 하드코딩 크론의 Quartz RAM, agent 로만 무력화되는 동거 작업)가 있으면
테스트 실행 전에 한 번 실행합니다.

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/run-scheduled-job/cli.py \
  --project-dir . --docker-compose docker/docker-compose.yml --build-agent
```

- 소스 `skills/run-scheduled-job/agent/src/`(Java 8 문법)를 JDK 17+ javac 의 `--release 8` 로 boot·main·impl 따로 컴파일해(class major 52 — Java 8~21 SUT JVM 에 붙는다) `<compose 디렉터리>/bbtg-agent/` 에
  `bbtg-agent.jar`(premain)·`bbtg-agent-boot.jar`·`bbtg-agent-impl.jar`·`lib/byte-buddy-1.14.19.jar`·`build.json` 을 씁니다. 파일 단위로 원자 교체하고
  `build.json` 을 마지막에 바꾸며, 같은 디렉터리의 `.build.lock` 으로 동시 빌드를 막습니다.
- ByteBuddy jar 는 `~/.m2/repository/net/bytebuddy/byte-buddy/1.14.19/` 에서 찾고, 없으면 `mvn -q dependency:copy`(네트워크 필요)로 받습니다.
- 소스·ByteBuddy jar·빌드 형식의 다이제스트를 `build.json` 에 남기고, 같으면 다시 빌드하지 않습니다.
- javac 17 미만(`--javac` 로 지정 가능), ByteBuddy jar 없음·다운로드 실패, 컴파일 실패 → 종료 코드 3.
- 테스트 코드는 agent 를 다루지 않습니다. `ScheduledLauncher` 가 batch-map `agent` 를 테스트별 설정 `<compose 디렉터리>/bbtg-agent-cfg/<tid>.properties` 로 쓰고
  `JAVA_TOOL_OPTIONS` 에 JaCoCo 뒤로 `-javaagent` 를 붙이며 `docker compose run -v` 로 jar 디렉터리와 설정 파일을 붙이고, 끝나면 설정을 지웁니다.
- agent 는 실패하면 기동을 막습니다(fail closed): 설정을 못 읽거나 변환 설치가 실패하면 stderr 에 `BBTG_AGENT error=<사유>` 를 찍고 JVM 기동이 실패합니다.
  JVM 이 찍는 CDS 공유 경고(`Sharing is only supported for boot loader classes …`) 한 줄은 무해합니다.
- **테스트 전용 프로퍼티** `bbtg.agent.test.fail-transform=<클래스명>` 은 agent selftest 가 fail-closed 경로를 검증하려고 그 타입 변환을 일부러 실패시키는 스위치입니다.
  생성 테스트·실행기는 쓰지 않으며, 실제 실행에 주면 SUT 가 기동하지 않습니다.
  `bbtg.agent.test.fail-cron=<이벤트>`(예: `c4j-pre`, `cu-timeToNextExecution`)도 같은 시험용 스위치로, cron advice 처리 중 예외를 일으켜 `BBTG_AGENT error=cron …` 신호를 검증합니다.
  `bbtg.agent.test.clock-trace`(변환·사전 필터 제외 클래스를 `BBTG_AGENT clock test …` 줄로 남김)·`bbtg.agent.test.clock-fail=<클래스명>`(그 범위 안 타입의 시계 변환을 일부러 실패시킴 — 설치 중이면 fail closed, 설치 뒤면 `error=transform` 신호)도 시계 이동 selftest 전용 스위치입니다.
  네 스위치(`fail-transform`·`fail-cron`·`clock-trace`·`clock-fail`)는 JVM `-D`로만 켜지며, 앱 설정 키가 `-D` 재정의로 이 접두(`bbtg.agent.test.`)를 넘기려 하면 재정의 수단 없음(`config_source_dynamic:`)으로 처리합니다. 런처가 `-D`를 `JAVA_TOOL_OPTIONS`로 합치는 경로(`BatchLauncher.jvmPropsOf`)도 이 접두의 키를 거부합니다.

## 순수 Java `main` 크론 (F9, 4c)

상주형 `cron_main` batch-map(`kind: cron_main`, `lifecycle: resident`, 테스트 클래스 `<pascal_name>ScheduledBlackBoxTest` — 새 접미사 없음)도 이 실행기가 돌립니다. 4b 비 Boot(F5·F8)와 같은 `scheduled` 서비스·`runtime.json` 사전 검사·샌드박스 규칙을 쓰며, `--build-override`·`--probe-startup`은 건너뛰어집니다(exit 0). 1회 실행형 `cron_main`(`terminating`)은 `*BatchBlackBoxTest`이므로 `run-batch-job`이 돌립니다.

- **`--build-agent`**: F9에서는 거의 항상 필요합니다. cron-utils·cron4j의 하드코딩 크론(`cronutils_fire`·`cron4j_fire`), 같은 `main` 동거 크론 억제(`*_suppress`), hand_rolled 시계 이동(`agent.clock`) 모두 `injection.mode == "agent"`입니다. 설정 크론·설정 시각(`property` 경로)만 있는 엔트리는 agent 없이 돕니다.
- **agent 액션 4종**: `cron4j_fire`(등록한 작업을 `start()` 뒤 1회 발사), `cron4j_suppress`(작업을 no-op으로 바꿔 등록), `cronutils_fire`(`ExecutionTime`의 첫 다음-실행 계산만 lead 뒤로 돌려줌), `cronutils_suppress`(매 계산을 36500일 뒤로). 시계 이동은 `clock.scope` 접두 클래스의 시각 호출만 바꿉니다(JDK·라이브러리·JDBC·DB 시각은 그대로).
- **크론 라이브러리 버전**: prepare-test-env가 classpath의 `pom.properties` → jar 파일명 순으로 버전을 정해 `runtime.json` `cron_libs`에 기록합니다. 지원 목록은 cron4j 2.2.5, cron-utils 9.2.0·9.2.1이며 밖이면 inspect가 `trigger_unavailable: cron library version <v> not supported`를 낸다.
- **발화 시각 placeholder**: `${FIRE_CRON}`·`${FIRE_CRON_QUARTZ}`·`${FIRE_CRON_UNIX}`·`${FIRE_TIME}`는 `ScheduledLauncher`가 치환합니다. 분 단위(`${FIRE_CRON_UNIX}`, 분 단위 `${FIRE_TIME}`)는 다음 분 경계로 올립니다. 분·초 단위가 섞이면 `mixed fire placeholder units`로 거부합니다.
- **시계 이동 신호**: 런처가 `BBTG_AGENT clock action=shift … fire_real_ms=<n>` 줄을 읽어 `fireAt`을 정합니다. 시한 안에 없으면 `clock shift not effective: agent shift signal missing`, 효과 0이고 `BBTG_AGENT clock first_read`도 없으면 `clock shift not effective: no app-scope time read (scope=<..>)`, 효과가 `[fireAt − 1s, fireAt + 30s]` 밖이면 `clock shift fired outside window (fireAt=<..>, observed=<..>)`입니다. 원복은 컨테이너 정지·삭제(프로세스 종료)이므로 별도 작업이 없습니다.
- **억제 미적용은 즉시 중단**: 동거 억제 사이트가 준비 신호 뒤 시한 안에 `BBTG_AGENT applied` 줄을 내지 않으면 런처가 정지하고 `agent suppress not applied: <사이트 id>`로 실패합니다(무력화되지 않은 동거가 원래 주기로 돌아 관측을 오염시키지 않게). 대상은 cron4j·cron-utils 억제 사이트(모든 엔트리)와 cron_main 엔트리의 4b `suppress` 사이트입니다. 4b 엔트리의 4b `suppress`는 4b 동작 그대로(검사 없음)입니다.
- **agent 설정 v2**: cron 액션·`site.N.expr`·`clock.*`가 있으면 `version=2`, 없으면 4b와 같은 `version=1`. launcher만 쓰고 지웁니다.

## `--probe-startup` (pre-step)

`common_lib.startup_probe.probe_startup` 을 호출합니다. 고유 compose 프로젝트(`bbtgprobe<난수>`, 호스트 포트 비공개)로 DB 를 따로 띄우고,
빈 프로브 스키마 `<base>_probe` 에 DDL(prepare-test-env `isolation.db_per_test.ddl_files`, 없으면 `docker/init-db/*.sql`)을 적용한 뒤 다음을 실측합니다.

| 단계 | 내용 | 기록 필드 |
|---|---|---|
| ① | `scheduled-inject` 를 `--bbtg.invoke.target=none --bbtg.invoke.exit=true` 로 실행 → `BBTG_INVOKE target=none result=OK` + exit 0 | `injection_ok`, `launcher_class`, `loader_path` |
| ② | `scheduled`(원래 entrypoint) 기동 → `Started … in N seconds` 파싱, `docker stop -t 10` 정상 종료 확인 | `startup_seconds` |
| ③ | 앱 사용자로 프로브 스키마 접속(GRANT 유효성) | `grant_ok` |
| ④ | `--probe-shedlock-target` 이 있고 `docker/init-db/02-shedlock.sql` 이 있으면: 선점 행 삽입 → 대상 주입 호출 → `locked_at` 불변 확인, 이어서 대조로 락을 만료시킨 뒤 같은 호출 → `locked_at` 갱신 확인(락 이름·ShedLock 활성 확인). 조건이 없으면 `null` | `shedlock_lock_held_ok` |
| 계산 | `ceil(startup_seconds × 2 × (1 + 병렬도/4))` 를 `[10, 120]` 으로 자름 (병렬도 = `--batch-parallelism`, 기본 2) | `recommended_allowance_seconds` |

결과는 `.bbtg/artifacts/test-env/scheduled-startup.json` 에 위 7필드로 기록하고 "권장 allowance N초" 를 출력합니다. 실패 시 `error`
(예: `"BBTG_INVOKE 미출력"`), ShedLock 판정이 false 면 `shedlock_detail` 이 추가됩니다. 기록·출력의 비밀값은 마스킹합니다.

- 락 이름: `--probe-shedlock-target FQN#method=<락이름>` 으로 지정하거나, 생략하면 `.bbtg/artifacts/batch-map/*.json` 의 `shedlock.name`, 그것도 없으면 메서드명을 씁니다.
- 컨테이너는 `bbtg-<RUN_ID>-probe*` 이름과 `--label bbtg.run=<RUN_ID>` 로 띄우고, 프로브 스키마는 `batch-runs/<RUN_ID>/schemas.txt` 에 CREATE 전 `+`, DROP 후 `-` 로 기록합니다. 끝나면 컨테이너·네트워크·볼륨·빌드 이미지를 모두 제거합니다.
- 비-Boot MANIFEST(shaded/커스텀 Main) → ①④ 와 `scheduled-inject`·override.jar 요구를 건너뛰고 ②③ 만 실측해 `injection_ok: false` + `error`(사유) + `startup_seconds`·`recommended_allowance_seconds` 를 기록한 뒤 **종료 코드 0**(정상 판정 — 프로퍼티 경로만 생성). Boot 레이아웃인데 ①이 실패하거나 override.jar 가 없으면 **종료 코드 3**.
- Boot 로더 인정 범위: `Main-Class` 가 `JarLauncher`·`PropertiesLauncher`·`WarLauncher`(신 `org.springframework.boot.loader.launch.*`, 구 `org.springframework.boot.loader.*`) + `Start-Class` + `BOOT-INF/classes`·`BOOT-INF/lib`.

## 테스트 실행 (기본 모드)

1. **사전 검사** — 아래 항목 중 하나라도 실패하면 종료 코드 3. 비용이 큰 단계 전에 모두 확인합니다.
   - `--run-id` 형식(영숫자 1~10자)
   - `docker compose config --no-interpolate --format json` 기준 `scheduled` 서비스: `profiles: [scheduled]`, `JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}`, `TZ: UTC`
   - 주입 경로를 쓸 수 있는 클래스(`*ScheduledBlackBoxTest`·`*QuartzBlackBoxTest`, 또는 `--test-classes` 생략)가 있고 `scheduled-startup.json` 의 `injection_ok` 가 `true`(또는 파일이 아직 없음)이면 `scheduled-inject` 서비스도 검사한다(`injection_ok: false`(비-Boot jar, 프로퍼티 경로 전용)면 이 항목과 override.jar 는 요구하지 않는다): 위 항목 + `/bbtg` 대상 볼륨 + entrypoint 에 Boot 로더 클래스와 `-Dloader.path=/bbtg,BOOT-INF/classes,BOOT-INF/lib`, 그리고 `docker/bbtg-override/override.jar` 존재(없으면 "`--build-override`" 안내)
   - `scheduled-startup.json` 존재(없으면 "`--probe-startup`" 안내)
   - `injection.mode: agent` 인 batch-map(Boot F7 포함)이 있으면 `<compose 디렉터리>/bbtg-agent/build.json` 이 있고 현재 agent 소스와 다이제스트가 같음(아니면 "`--build-agent`" 안내)
   - **비 Boot 앱**(4b F3·F5·F8)은 `scheduled-inject`·override.jar·`scheduled-startup.json` 을 요구하지 않고 대신 다음을 확인합니다:
     `runtime.json` 이 있고 `unsupported` 가 없으며 `services` 에 `scheduled` 가 있음, `runtime.json` 의 `jar_digest`(prepare-test-env 가 기록한 jar 내용 다이제스트)가 있고 지금 jar 와 같음(없으면 "runtime.json 에 jar_digest 가 없습니다", 다르면 "stale jar: … re-run prepare-test-env" — 둘 다 종료 코드 3. 패키징을 바꿨으면 `mvn package` 뒤 `prepare-test-env --resolve-classpath` 를 다시 실행), `forms-probe.json` 이 있으면 그 jar 다이제스트도 지금 jar 와 같음,
     `scheduled` 서비스가 internal `bbtg-sandbox` 네트워크에만 붙음(compose 모델과 YAML 원문 둘 다 — `run-batch-job` 과 같은 검사),
     batch-map `overrides[]` 중 값이 비었거나 모르는 role 의 `jvm_sysprop`·`env`·`overlay_file` 이 없음(`schedule`·`cohabitant_schedule` 은 생성 테스트가 값을 줌),
     선택한 테스트 클래스(`<pascal_name>ScheduledBlackBoxTest`)의 batch-map 이 `generation: unsupported` 가 아님
   - db-per-test 이면 `--db-url` 이 MySQL/MariaDB JDBC URL 이고 DB 이름을 읽을 수 있음(compose 의 컨테이너 기준 URL 로 대신하지 않음)
   - JaCoCo JAR(`--no-coverage` 가 아니면), 테스트 선택 규칙
2. **`--dry-run`** 이면 여기서 테스트 명령과 sys props 전부를 비밀값을 가려 출력하고 종료 코드 0 으로 끝냅니다(docker 기동 없음).
3. **정리 장치 설치** — SIGINT/SIGTERM 이 오면 테스트 프로세스 그룹 종료 → `bbtg.run=<RUN_ID>` 컨테이너 제거 → 레지스트리 잔존 스키마 `DROP DATABASE IF EXISTS` → 종료 코드 128+시그널.
4. **실행 기록 초기화** — `batch-runs/<RUN_ID>/` 를 비웁니다(레지스트리 `schemas.txt` 포함).
5. **인프라 기동** — `docker compose up -d --wait` (scheduled 프로파일 서비스는 뜨지 않음).
6. **스키마 생성 권한 확인** — admin 자격으로 `docker compose exec -T db mysql … -e "CREATE DATABASE bbtg_precheck_<RUN_ID>; DROP DATABASE bbtg_precheck_<RUN_ID>"`. 이 이름도 레지스트리에 `+`/`-` 로 기록해 도중에 중단되면 정리 대상이 됩니다. DB 가 아직 기동 중이면 최대 90초 재시도하고, 권한 오류면 종료 코드 3 + "`--isolation lock`" 안내(inspect-batch `--isolation lock` 으로 lock 모드 테스트를 생성해 `--isolation lock` 으로 실행).
7. **패키징 + 이미지 빌드** — `mvn -q -DskipTests package`(Gradle 은 `./gradlew -q bootJar`, `--skip-package` 로 생략) 후 `docker compose build <서비스>` — 서비스는 compose 모델(`--profile scheduled`)에 있는 `scheduled`·`scheduled-inject` 만입니다(비 Boot 는 `scheduled` 하나).
8. **테스트 실행** — 1차와 같은 방식(새 프로세스 그룹, `--test-timeout`, 결과 건수 파싱; 0건·파싱 불가는 실패). 타임아웃이면 그룹 종료 → 컨테이너 정리 → 레지스트리 잔존 스키마 DROP → 종료 코드 1.
9. **커버리지** — 이 run 의 `batch-T<RUN_ID>*.exec` 를 `server-coverage.exec` 로 머지하고 리포트를 만듭니다. `--server-dir` 을 지정했고 그 위치에 기존 `server-coverage.exec` 가 있으면 함께 머지합니다(1차 `run-batch-job` 결과와 합산).
10. **누수 검사** — 아래 "누수 검사" 참조.

## 인자

| 인자 | 설명 |
|---|---|
| `--project-dir`, `--docker-compose` | 대상 프로젝트, compose 파일(프로젝트 기준 경로). 필수 |
| `--project-name` | compose 프로젝트명 (기본 `bbtg-<디렉터리>`) |
| `--test-classes`, `--test-task`, `--test-cmd` | 실행할 테스트와 호출 방식 (`Class#method` 선택 가능, run-tests 와 동일 규칙) |
| `--base-package` | 커버리지 대상 패키지 (JaCoCo includes) |
| `--db-url/--db-user/--db-password` | 앱 사용자 접속 정보. `--db-url` 의 DB 이름이 스키마 이름의 기준(`<base>`)입니다. `--db-user`/`--db-password` 를 생략하면 compose `scheduled` 의 `SPRING_DATASOURCE_USERNAME`/`SPRING_DATASOURCE_PASSWORD`(리터럴)를 쓰고, db-per-test 인데 사용자를 끝내 모르면 종료 코드 3 |
| `--db-admin-user/--db-admin-password` | 스키마 CREATE/DROP 용 admin 자격 (기본 `root` / compose `db` 의 `MYSQL_ROOT_PASSWORD`) |
| `--wiremock-url` | 테스트 JVM 에 `-Dtest.wiremock.url` 로 전달 |
| `--batch-parallelism N` | JUnit `fixed.parallelism` 값이자 allowance 산식의 병렬도 (기본 2). 동시 컨테이너 수의 상한이 아닙니다 |
| `--run-id` | 라벨·exec·스키마 식별자 (기본 6자리 hex, 영숫자 1~10자) |
| `--no-coverage` | JaCoCo 주입·머지·리포트 생략 |
| `--include-tags <tag>` | 해당 태그만 실행 (`-Dgroups=`). 기본은 `diagnostic` 제외. Maven 전용 |
| `--launch -- <args>` | 테스트 없이 `scheduled-inject` 1회 실행(진단). exit code 전파, stdout 꼬리 200줄(마스킹) 출력·`batch-runs/<RUN_ID>/launch.json` 기록 |
| `--server-dir` | 머지 exec/리포트 위치 (기본 `target/server` 또는 `build/server`). 1차 실행기와 공유 가능 |
| `--test-timeout` | 테스트 전체(또는 `--launch` 1회) 타임아웃(초, 기본 1800) |
| `--skip-package` | 패키징 단계 생략 |
| `--build-agent` | pre-step(4b): bbtg Java agent 를 `<compose 디렉터리>/bbtg-agent/` 에 빌드 (`--javac`; 소스·ByteBuddy 다이제스트가 같으면 다시 빌드하지 않음). `injection.mode: agent` 인 batch-map 이 있으면 테스트 실행 전에 필요합니다 |
| `--build-override` | pre-step: override.jar 빌드 (`--javac`, `--java-release` 로 조정). **Boot 앱 전용** — 비 Boot 앱이면 건너뛴다는 안내를 출력하고 종료 코드 0 |
| `--probe-startup` | pre-step: 기동 프로브 (`--probe-shedlock-target FQN#method[=락이름]`, `--probe-timeout` 초, 기본 180). **Boot 앱 전용** — 비 Boot 앱이면 건너뛴다는 안내를 출력하고 종료 코드 0 |
| `--max-await-seconds` | `-Dtest.scheduled.max-await-seconds` (런타임 가드 관측 창, 기본 600) |
| `--extra-sys-prop KEY=VALUE` | 테스트 JVM 에 `-DKEY=VALUE` 추가 (반복 가능; 예: `test.scheduled.coexisting-crons=…`) |
| `--isolation db-per-test\|lock` | 격리 모드. lock 은 이 인자로 지정하거나 prepare-test-env 가 `isolation.db_per_test.supported: false` 로 판정했을 때만 쓰며(사유 출력), 그 밖에는 db-per-test 입니다. db-per-test 인데 `--db-url` 이 없거나 MySQL/MariaDB URL 이 아니면 종료 코드 3. `lock` 이면 스키마 권한 확인·스키마 질의를 생략 |
| `--test-env` | prepare-test-env 산출물 경로 (기본 `.bbtg/artifacts/test-env/*.json` 자동 탐색) |
| `--dry-run` | 사전 검사 후 테스트 명령과 sys props 를 출력하고 종료 |

pre-step 인자는 함께 줄 수 있고 `--build-agent` → `--build-override` → `--probe-startup` 순서로 실행합니다. 비 Boot 앱은
`runtime.json` 의 `runtime` 이 `spring`·`plain` 이거나 상주형 비 Boot batch-map(F3·F5·F8)이 있는 앱입니다.

## 테스트 JVM 시스템 프로퍼티

1차의 `test.db.url/user/password`, `test.wiremock.url`, `test.run.id`, `test.batch.launch-argv`, `test.batch.jacoco-opts`,
`test.batch.run-dir`, `test.batch.jacoco-output-dir`, 병렬도·태그 프로퍼티에 더해 다음을 전달합니다.

| 프로퍼티 | 값 |
|---|---|
| `test.db.admin.url/user/password` | `--db-url` / `--db-admin-*` |
| `test.scheduled.service`, `test.scheduled.inject-service` | `scheduled`, `scheduled-inject` |
| `test.scheduled.launcher-class` | prepare-test-env `scheduled.launcher_class` (없으면 프로브 기록값) |
| `test.scheduled.startup-allowance` | 프로브 `startup_seconds` 와 현재 `--batch-parallelism` 으로 다시 계산한 allowance(초). `ScheduledLauncher` 는 테스트 리터럴과 이 값 중 큰 값을 씁니다 |
| `test.scheduled.max-await-seconds` | `--max-await-seconds` |
| `test.scheduled.batch-map-dir` | `<프로젝트>/.bbtg/artifacts/batch-map` — `ScheduledLauncher`·`InvokeLauncher`가 진입점(동거 무력화, `injection.mode = agent`)을 읽습니다. 지정한 디렉터리가 없거나 진입점 JSON을 파싱할 수 없으면 `InvokeLauncher`가 컨테이너를 띄우기 전에 실패합니다 |
| `test.scheduled.quartz-on-classpath` | prepare-test-env `quartz.present` (없으면 jar 의 `BOOT-INF/lib/quartz-*.jar` 유무) |
| `test.schema.base` | `--db-url` 의 DB 이름 |
| `test.schema.ddl`, `test.schema.ddl-strategy` | prepare-test-env `isolation.db_per_test.ddl_files`(절대경로, 쉼표 구분)·`ddl_strategy` (없으면 `docker/init-db/*.sql`, `files`) |
| `test.schema.registry` | `<프로젝트>/.bbtg/artifacts/batch-runs/<RUN_ID>/schemas.txt` |
| `test.schema.container-url` | compose `scheduled` 의 `SPRING_DATASOURCE_URL` (컨테이너에서 본 JDBC URL) |
| `test.schema.dialect`, `test.schema.grant` | `mysql`\|`mariadb`, `true` |
| `test.kafka.bootstrap` | compose 에 `kafka` 서비스가 있을 때만: `localhost:<컨테이너 19092 의 호스트 포트>` (기본 19092) |
| `test.broker.url`, `test.rabbit.mgmt-url` | compose 에 `rabbitmq` 서비스가 있을 때만: `amqp://guest:guest@localhost:<5672 의 호스트 포트>`, `http://localhost:<15672 의 호스트 포트>` |
| `test.scheduled.extra-args` | 브로커 서비스가 있을 때만: `--spring.kafka.listener.auto-startup=false,--spring.rabbitmq.listener.simple.auto-startup=false,--spring.rabbitmq.listener.direct.auto-startup=false`. `InvokeLauncher`·`ScheduledLauncher` 가 SUT 인자 끝(테스트의 extraArgs 앞)에 붙여, 스케줄 테스트 SUT 가 리스너 공유 SUT 의 경쟁 소비자가 되지 않게 합니다 |
| `test.scheduled.agent-dir`, `test.scheduled.agent-cfg-dir`, `test.scheduled.overlay-dir` | 4b: `<compose 디렉터리>/bbtg-agent`, `/bbtg-agent-cfg`, `/bbtg-overlay` — `ScheduledLauncher` 가 테스트별 agent 설정·overlay 를 쓰고 `docker compose run -v` 로 붙입니다. `InvokeLauncher` 도 `injection.mode = agent` 진입점(F6c 대상 + F7 동거)의 주입 실행에 같은 방식으로 agent 를 붙입니다 |
| `test.scheduled.runtime-json`, `test.scheduled.project-dir` | 4b: `<프로젝트>/.bbtg/artifacts/test-env/runtime.json`, `<프로젝트>` |
| `test.scheduled.forms` | 4b 비 Boot 앱만: `required`. 이 표식이 있으면 테스트 JVM 에 env `BBTG_SCHED_SECRET_VALUES`(비밀 리터럴 JSON 배열, 없으면 `[]`)가 반드시 있어야 하며, 없으면 `ScheduledLauncher` 가 실패합니다(env 미상속 감지). 비밀 값은 argv 가 아니라 이 env 로만 넘깁니다 |

브로커 프로퍼티 4종은 `--extra-sys-prop` 로 같은 키를 주면 그 값만 씁니다. 비 Boot 앱에서 `--db-user` 를 생략하면 `runtime.json`
`container_db.user` 를 앱 사용자로 씁니다. 앱 사용자 비밀번호는 `--db-password`(또는 compose `SPRING_DATASOURCE_PASSWORD`)를 **env `BBTG_DB_PASSWORD` 로만** 넘기고(4c, argv 에 싣지 않음), 비 Boot 앱에서
둘 다 없으면 `runtime.json` `container_db.password` 를 **env `BBTG_SCHED_DB_PASSWORD` 로만** 넘깁니다. `TestSchema.db()` 는 `-Dtest.db.password` → `BBTG_DB_PASSWORD` → `BBTG_SCHED_DB_PASSWORD` 순으로 읽습니다.
비 Boot db-per-test 인데 두 곳 모두 비밀번호가 없으면 종료 코드 3 입니다.

## 비밀번호 전달과 마이그레이션 (4c)

- 관리자·앱 DB 비밀번호는 테스트 명령(mvn/gradle)과 docker argv 에 싣지 않습니다. 테스트 JVM 에는 env `BBTG_DB_ADMIN_PASSWORD`(관리자, `TestSchema`)·`BBTG_DB_PASSWORD`(앱 사용자, `Db`·`BatchMeta`·`TestSchema.db()`·`ListenerEnv`·`DbJobEnv`)로만 넘기고, `-Dtest.db.admin.password`·`-Dtest.db.password` 는 보내지 않습니다. 컨테이너 안 mysql 호출은 `docker compose exec -e MYSQL_PWD db mysql …` 형태로, 값은 실행기 프로세스 env 로만 넘깁니다.
- 4c 이전에 복사한 지원 클래스(`TestSchema`·`Db`·`BatchMeta`·`ListenerEnv`·`DbJobEnv`)에는 이 env 폴백이 없습니다. 실행기는 `src/test/java` 아래의 이런 사본을 찾으면 인프라를 띄우기 전에 종료 코드 3 으로 멈추고 `<파일> predates 4c env-only secrets — regenerate tests or re-copy support classes` 를 출력합니다. 생성 스킬을 다시 실행하거나 템플릿(`skills/common_lib/java_templates/`, `skills/generate-*-tests/templates/`)을 다시 복사하세요(첫 줄 `package` 만 바꿉니다).
- 4d부터 지원 클래스 템플릿은 Java 8 소스이고 2행에 `// bbtg-support-version: 4d` 표식이 있습니다(`J8.java`·`J8Http.java` 헬퍼 포함). 실행기는 지원 클래스 이름(`run_resources.SUPPORT_CLASS_NAMES`)의 사본에서 앞 5행에 이 표식이 없으면 같은 방식으로 종료 코드 3 으로 멈추고 `<파일> predates 4d Java 8 support classes — regenerate tests or re-copy support classes` 를 출력합니다. 프로젝트가 같은 이름으로 직접 작성할 수 있는 일반 이름(`run_resources.GENERIC_SUPPORT_NAMES` = `Db`·`WireMockStubs`·`MiniJson`·`CronEval`·`TestSchema`·`SchemaDb`·`JavaSerial`)은 표식 줄을 뺀 본문에 bbtg 문구도 옛 bbtg 템플릿 지문도 없으면 프로젝트 고유 클래스로 보고 검사하지 않습니다. 그 밖의 지원 클래스 이름(`BatchLauncher`·`QuartzMeta`·`DbJobAdapter`·`J8` 등)은 내용과 무관하게 항상 표식이 있어야 합니다. 다시 복사할 때 2행 표식을 지우지 마세요.
- 그대로 두는 것: 사용자가 직접 주는 CLI 인자 `--db-password`·`--db-admin-password` 는 이 실행기 프로세스의 argv 에 남습니다(생략하면 compose `MYSQL_ROOT_PASSWORD`·`SPRING_DATASOURCE_PASSWORD` 를 읽어 argv 없이 동작합니다). prepare-test-env 가 만든 compose 의 db healthcheck(`mysqladmin … -p…`)는 컨테이너 안 명령이라 호스트 argv 에는 없지만 `docker inspect` 로 보입니다(일회용 테스트 자격 증명). HTTP 파이프라인(`run-tests`·server-coverage 의 `run_tests`)은 생성 HTTP 테스트가 `-Dtest.db.password` 를 직접 읽으므로 이번에 바꾸지 않았습니다.

## 누수 검사

모든 컨테이너는 `--label bbtg.run=<RUN_ID>` 로 기동되고, 테스트 스키마 이름은 `<base>_T<RUN_ID><nonce 4><seq 4>` 입니다
(`<base>` 40자 이하 → 60자 이하). 정리·검증은 이 라벨과 이 run 의 스키마로만 범위를 한정합니다. 다른 run-id·다른 개발자의 스키마는 보지도 지우지도 않습니다.

| 경로 | 동작 |
|---|---|
| 정상 종료 | compose 에 `rabbitmq` 가 있으면 `rabbitmqctl list_queues` 로 이 run 의 프로브 큐(`bbtg-probe-T<RUN_ID>…`)도 봅니다 — 남아 있으면 목록을 출력하고 삭제하지 않은 채 종료 코드 4(조회 실패도 4). 라벨 컨테이너 잔존 → 제거 후 종료 코드 4. 스키마는 레지스트리 잔존 ∪ `SHOW DATABASES LIKE '<base>\_T<RUN_ID>%'`(tid 형식만) 을 **목록으로 출력하고 삭제하지 않은 채** 종료 코드 4 — `TestSchema.close()`/`drop()` 누락 같은 teardown 결함 신호입니다. 스키마 질의가 실패해도 누수 0 으로 보지 않고 종료 코드 4. 4b: 이 run 의 agent 설정 `bbtg-agent-cfg/T<RUN_ID>….properties`·overlay `bbtg-overlay/T<RUN_ID>…/` 가 남아 있으면 목록을 출력하고 지운 뒤(overlay 에는 테스트 DB 비밀번호가 있음) 종료 코드 4, 실행 기록에 `leak: true`(또는 기록 없는 tid 의 `<tid>.leak` 표식)가 있어도 종료 코드 4. 다른 run 의 파일·`PROBE-*` 는 건드리지 않습니다 |
| 중단(SIGINT/SIGTERM/타임아웃) | 프로세스 그룹 종료 → 컨테이너 제거 → 이 run 의 agent 설정·overlay 삭제 → **레지스트리에 남은 이름만** `DROP DATABASE IF EXISTS`(예약만 되고 생성 전에 중단된 이름도 오류 없음) 후 `-` 줄을 이어 써서 레지스트리 잔존을 비웁니다 |

레지스트리는 append-only(`+name`/`-name`)이고 Java(`FileChannel.lock`)와 Python(`fcntl.lockf`)이 같은 POSIX 레코드 락으로 씁니다.

**같은 `--run-id` 로 두 invocation 을 동시에 실행하는 것은 지원하지 않습니다** — 실행 기록·레지스트리를 invocation 마다 비우고,
컨테이너 라벨·exec 접두사·스키마 접두사가 모두 run-id 범위라 서로의 기록과 자원을 지웁니다. 동시 실행은 run-id 를 달리 주거나 생략하세요.

## 종료 코드

| 코드 | 의미 |
|---|---|
| 0 | 성공 (`--probe-startup` 에서 비-Boot jar 로 `injection_ok: false` 판정한 경우, 비 Boot 앱에서 `--build-override`·`--probe-startup` 을 건너뛴 경우 포함) |
| 1 | 테스트/빌드 실패, 테스트 타임아웃, 결과 파싱 불가, 0건 실행("실행 건수 0"), exec 없음, 리포트 생성 실패 |
| 3 | 사전 검사 실패 (compose 규약, override.jar·scheduled-startup.json 없음, agent 미빌드, 비 Boot 사전 검사(`jar_digest` 없음·stale jar·앱 DB 비밀번호 없음 포함), 스키마 생성 권한 없음, JaCoCo JAR 없음, `--build-override`·`--build-agent`·`--probe-startup` 전제 미충족) |
| 4 | 누수 발견 (컨테이너·agent 설정·overlay 는 제거됨, 스키마는 목록만 출력) |
| 128+n | 시그널 n 으로 중단 (정리 수행 후) |

`--launch` 는 `scheduled-inject` 컨테이너의 exit code 를 그대로 돌려줍니다.

## 한계

- DB 스키마 격리는 MySQL/MariaDB 만 지원합니다. 그 밖의 DB 는 lock 모드(`--isolation lock`)로 실행합니다.
- allowance 는 실행 환경의 기동 시간에 따라 달라집니다. 머신이 바뀌면 `--probe-startup` 을 다시 실행하세요.
- 프로브 ④ 는 `@SchedulerLock` 이 적용된 대상 1개로 lockHeld 의미를 확인할 뿐, 모든 진입점의 락 설정을 검증하지는 않습니다.
