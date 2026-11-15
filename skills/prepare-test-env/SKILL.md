---
name: prepare-test-env
description: 프로젝트를 정적 분석하여 테스트 환경 구성(빌드 시스템, DB, 서버 기동 방식, WireMock 포트, DDL 위치)을 감지하고 JSON 산출물을 생성합니다. DDL/스토어드 함수 스캔 시 동시성 위험 패턴을 분류하여 리포트합니다.
metadata:
  compatibility: "Spring Boot 2.7/3.x, Spring Framework 5.3/6.x, plain Java, Java 8-21, Maven/Gradle/Ant/Eclipse, multi-module, Docker Compose"
---

# prepare-test-env

프로젝트 구조를 독립 분석하여 테스트 환경 구성에 필요한 정보를 JSON 산출물로 생성합니다.  
LLM이 이 산출물을 읽고 Dockerfile, docker-compose.yml을 프로젝트에 맞게 자동 생성합니다.

## 감지 항목

- 빌드 시스템 (Maven / Gradle)
- Java 버전
- 프로젝트 버전과 실제 빌드 산출물 파일명 (`project.version`, `project.artifact_file`, `project.artifact_dir`)
- DB 종류/접속 정보 (`spring.datasource.{url,username,password,driver-class-name}`)
- 서버 기동 방식 (Spring Boot / WAR+Tomcat / custom script)
- 서버 포트 (`server.port`)
- WireMock 포트
- Context path (`server.servlet.context-path`)
- DDL 파일 위치
- Spring Batch 존재 여부와 메타 스키마 초기화 정책 (`batch` 섹션, 아래 참조)
- 스케줄(`@Scheduled`/Quartz/ShedLock) 존재 여부, DB 스키마 격리 가능성, compose 레시피 (스케줄 섹션, 아래 참조)

설정 파일은 `application.yml`/`application.yaml`의 **중첩 YAML**과 `application.properties`의
flat 형식을 모두 파싱합니다 (표준 라이브러리만 사용, 외부 yaml 패키지 불필요).
서버 기동 명령은 `mvnw`/`gradlew` 래퍼가 프로젝트에 존재하면 래퍼(`./mvnw`, `./gradlew`)를,
없으면 시스템 명령(`mvn`, `gradle`)을 제시합니다.

## 사용법

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/prepare-test-env/cli.py --path .
```

## 산출물

`.bbtg/artifacts/test-env/{project-name}.json`

### 빌드 산출물 파일명 (`project.artifact_file`)

`project.final_name`은 호환성을 위해 기존 의미(Maven `<finalName>` 또는 artifactId)를
유지하지만, **실제 빌드 산출물 파일명은 `project.artifact_file`을 사용**해야 합니다.
Dockerfile의 `COPY {artifact_dir}/{artifact_file}` 등에는 이 필드를 쓰세요.

계산 규칙:

| 빌드 | 규칙 |
|------|------|
| Maven, `<finalName>` 명시 | `{finalName}.{packaging}` |
| Maven, `<finalName>` 미지정 | Maven 기본 규칙 `${artifactId}-${version}.{packaging}` (예: `order-api-1.0.0-SNAPSHOT.jar`) |
| Gradle | `{rootProject.name 또는 디렉토리명}-{version}.{packaging}` (version 미지정 시 `{name}.{packaging}`; war 플러그인 감지 시 packaging=war) |

`project.version`은 Maven은 자체 `<version>`(없으면 부모 `<version>` 상속),
Gradle은 `version = '...'` 선언에서 탐지하며, 실패 시 `"unknown"`입니다.
`project.artifact_dir`은 Maven `target`, Gradle `build/libs`입니다.
version에 미해석 `${...}` 프로퍼티가 남으면 `artifact_file`은 `null`입니다
(잘못된 파일명 조립 방지 — 이때는 빌드 후 실제 파일명을 확인하세요).

## `batch` 섹션 (Spring Batch)

`spring-boot-starter-batch`, `spring-batch-core`, `spring-cloud-starter-task` 의존성이 있거나
`inspect-batch/detect.py`가 Job/Runner 진입점을 찾으면 산출물에 `batch` 섹션이 생깁니다.
없으면 `{"present": false}` 만 출력합니다.

| 필드 | 설명 |
|---|---|
| `present` / `supported` | 배치 존재 여부 / 1차 지원 DB 여부 |
| `entry_points` | `detect.scan_entry_points` 결과 (`kind`: `batch_job`, `runner` 등) |
| `schema_init` | `configured`(설정값), `effective`(미설정 시 `embedded`), `db_type`, `provision_required`, `schema_resource` |
| `compose_service` / `compose_image` | `batch` / DB 매트릭스의 이미지 |
| `output_volume` / `jacoco_output_pattern` | `./batch-output:/batch-output` / `batch-*.exec` |
| `isolation_level_for_create` | 격리수준 권고 (PostgreSQL 은 `null` = 기본값 유지) |
| `warnings` | 비지원 DB, 진입점 탐지 경고 |

`docker_compose.services`에도 `batch`가 추가됩니다 (`profiles: [batch]`로 두어 `up`에서 기동하지 않음).

### 1차 지원 DB 매트릭스

| DB type | compose 이미지 | Spring Batch 스키마 리소스 | 격리수준 권고 |
|---|---|---|---|
| mysql | `mysql:8` | `org/springframework/batch/core/schema-mysql.sql` | `READ_COMMITTED` (REPEATABLE READ 갭락 회피) |
| mariadb | `mariadb:11` | `schema-mariadb.sql` | `READ_COMMITTED` |
| postgresql | `postgres:16` | `schema-postgresql.sql` | 기본값 유지 (이미 READ COMMITTED) |

Spring Batch 4.x(Boot 2 · 비 Boot Spring 5 · 빌드 파일의 명시 batch 4.x)에는 `schema-mariadb.sql` 이 없으므로 mariadb 는 `schema-mysql.sql` 로 대체하고 `schema_resource_fallback: schema-mariadb.sql → schema-mysql.sql (Batch 4.3)` 경고를 낸다. 판정은 빌드 파일의 버전 증거만 쓰며 로컬 `~/.m2` 내용에는 의존하지 않는다(증거가 없으면 `schema-mariadb.sql` 유지).
| h2 / oracle / 기타 | - | - | **비지원**: `supported=false` + 경고. 메타 스키마·compose 는 사용자가 채운다 |

### 메타 스키마 provisioning

| `spring.batch.jdbc.initialize-schema` | 처리 |
|---|---|
| `always` | 앱이 기동 시 생성 - `provision_required=false` |
| `embedded`(Boot 기본값) 또는 미설정 | 외부 DB 에는 생성되지 않음 - `provision_required=true` |
| `never` | 생성되지 않음 - `provision_required=true` |

`provision_required`가 true 이면 사용 중인 `spring-batch-core` 버전의 jar 에서 추출합니다.

```bash
JAR=$(find ~/.m2 -name "spring-batch-core-<ver>.jar" | head -1)   # Gradle 은 ~/.gradle/caches
unzip -p "$JAR" org/springframework/batch/core/schema-<db>.sql > docker/init-db/01-spring-batch-schema.sql
```

### compose `batch` 서비스 레시피

```yaml
batch:
  build: { context: .., dockerfile: docker/Dockerfile }
  profiles: [batch]
  depends_on: { db: { condition: service_healthy }, wiremock: { condition: service_started } }
  environment:
    SPRING_DATASOURCE_URL: ${BBTG_DB_URL}                           # prepare-test-env 산출물의 db.url (컨테이너 내부 호스트명)
    SPRING_BATCH_JOB_ENABLED: "true"
    SPRING_BATCH_JDBC_ISOLATION_LEVEL_FOR_CREATE: ${BBTG_BATCH_ISOLATION:-READ_COMMITTED}
    JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}                       # BatchLauncher 가 -e 로 덮어씀
  volumes:
    - ./jacoco-agent:/jacoco
    - ./jacoco-output:/jacoco-output
    - ./batch-output:/batch-output
  entrypoint: ["java", "-jar", "/app/app.jar"]
```

## 리스너 섹션 (Kafka / RabbitMQ)

`brokers[]`에 `kafka` 또는 `rabbitmq`가 있으면 산출물에 아래 키가 생깁니다. 지원 브로커가 없으면 키를 추가하지 않습니다.

| 키 | 내용 |
|---|---|
| `brokers[].app_config_keys[]` | 앱에 실제 설정된 접속 키 전부(기존 `app_config_key`는 유지). 설정이 없으면 기본 키 1개 |
| `listener` | `present`(`@KafkaListener`/`@RabbitListener` 존재), `brokers`, `launcher_class`(2차 값), `compose_services` |
| `compose_recipe.services` | 서비스명 -> YAML 블록 텍스트: `kafka`, `rabbitmq`, (리스너가 있고 MySQL/MariaDB면) `listener`, `listener-isolated` |
| `recipes.compose_listener` | db + wiremock + 브로커 + 리스너 서비스를 합친 전체 compose 레시피 |

- `kafka`: `apache/kafka:3.8.0` KRaft 단일 노드, `INTERNAL://kafka:9092`·`EXTERNAL://localhost:<kafka-host-port>`, `KAFKA_GROUP_INITIAL_REBALANCE_DELAY_MS: 0`.
- `rabbitmq`: `rabbitmq:3.13-management`, `collect_statistics_interval 500`.
- `listener`: 원래 entrypoint(`java -jar /app/app.jar`), `profiles: [listener]`. `listener-isolated`: 2차 `scheduled-inject`와 같은 PropertiesLauncher entrypoint와 `./bbtg-override:/bbtg:ro`.
- 두 서비스 env: `SPRING_KAFKA_BOOTSTRAP_SERVERS: kafka:9092`(consumer/producer로 나뉜 키는 해당 `SPRING_KAFKA_*_BOOTSTRAP_SERVERS`도 추가), `SPRING_RABBITMQ_HOST: rabbitmq`·`SPRING_RABBITMQ_PORT: "5672"`. 앱이 `spring.rabbitmq.addresses`를 쓰면 `SPRING_RABBITMQ_ADDRESSES: rabbitmq:5672`로 바꾼다.
- 브로커가 탐지되면 `recipes.compose_scheduled`의 `scheduled`/`scheduled-inject`에도 같은 env와 브로커 `depends_on`이 붙고 브로커 블록이 함께 나온다. 브로커가 없으면 2차 레시피는 그대로다.
- 호스트 포트 인자: `--kafka-host-port`(19092), `--rabbit-host-port`(5673), `--rabbit-mgmt-host-port`(15673).

## DB 저장 잡 섹션 (JobRunr / db-scheduler)

어댑터 레지스트리(`common_lib/dbjob_adapters`)의 신호(빌드 파일 의존성·import 접두)로 JobRunr 또는 db-scheduler 가 탐지될 때만 아래 키가 생깁니다. 신호가 없으면 키를 추가하지 않습니다(1·2·3a 산출물 불변).

| 키 | 내용 |
|---|---|
| `dbjob` | `present`, `libs[]`(`lib`, `version`, `adapter`), `ddl`(`strategy`, `file`, `files`, `per_lib`), `datasource_separate`, `compose_services`, `launcher_class`, `warnings` |
| `compose_recipe.services` | `dbjob`, (MySQL/MariaDB면) `dbjob-isolated` YAML 블록 |
| `recipes.compose_dbjob` | db + wiremock + `dbjob` + `dbjob-isolated` 전체 compose 레시피 |
| `isolation.db_per_test.ddl_files` | 업무 DDL(`00-init-schema.sql`)과 `04-<lib>-<db>.sql`. 2차 스케줄 섹션이 있으면 그 목록에 덧붙인다 |

- `dbjob`: 공유 SUT, 원래 entrypoint(`java -jar /app/app.jar`), `profiles: [dbjob]`, `TZ: UTC`. `dbjob-isolated`: 주입 대상 전용 PropertiesLauncher entrypoint, `./bbtg-override:/bbtg:ro`, `restart: "no"`.
- PostgreSQL 이면 `dbjob-isolated` 를 만들지 않고 경고하며, `SPRING_DATASOURCE_URL` 에 `?options=-c%20TimeZone=UTC` 를 붙입니다.
- `ddl.strategy`: 어댑터 `ddl()` 결과 — `files`(db-scheduler 테이블을 앱이 만들지 않음), `app_migration`(`db/migration/**/*.sql`·Liquibase `db/changelog/**`가 이미 만듦), `library_auto`(JobRunr), `unknown`.
- 앱 마이그레이션 탐지 범위: 기본 위치(`db/migration/**/*.sql`, `db/changelog/**`)와, Flyway/Liquibase 의존성이 있을 때 `spring.flyway.locations`·`spring.liquibase.change-log`(spring_props 해석)가 가리키는 **프로젝트 안**의 `classpath:`/`filesystem:` 위치. 위치를 읽지 못하거나(프로젝트 밖·없는 경로·플레이스홀더) Java 기반 Flyway 마이그레이션이 있으면 `dbjob.warnings` 에 "04-dbscheduler DDL 이 앱이 만든 테이블과 중복될 수 있음"이 나온다. 자동 override 플래그는 없다: 앱이 테이블을 만든다면 `init-db` 에서 `04-*.sql` 을 제거한다.
- **소비자(run-dbjob-tests 등)는 라이브러리별 동작에 `ddl.per_lib` 를 읽어야 하며 `ddl.strategy`(합성 값, 우선순위 files > unknown > app_migration > library_auto)로 라이브러리별 판단을 하지 않는다.** `per_lib` 에 `unknown` 이 있으면 `isolation.db_per_test.supported` 는 false 다.
- 라이브러리는 탐지됐지만 어댑터를 고르지 못하면 `dbjob` 는 `present: true`, `libs: []`, `warnings`(사유)로 나오고 compose 서비스는 만들지 않으며 `db_per_test` 는 미지원이다.
- `--write-ddl <dir>` 은 `files` 인 라이브러리에 한해 어댑터가 실제 테이블 이름(`db-scheduler.table-name`)으로 렌더한 `04-dbscheduler-<db>.sql` 을 씁니다. JobRunr 는 라이브러리가 만들므로 파일이 없습니다.

## 스케줄 섹션 (`@Scheduled` / Quartz / ShedLock)

`@EnableScheduling`, `@Scheduled` 메서드·Quartz JobDetail 빈(`inspect-batch/detect_sched.py`의 `scan_scheduled` 재사용),
`spring-boot-starter-quartz`, `shedlock-spring` 중 하나라도 있으면 산출물에 아래 키가 생깁니다.
**없으면 키를 추가하지 않으므로** 1차(배치) 프로젝트의 산출물은 그대로입니다.

| 키 | 필드 |
|---|---|
| `scheduling` | `enabled`(`@EnableScheduling`), `entry_points`(스케줄 진입점 수) |
| `quartz` | `present`, `job_store_type`(기본 `memory`), `table_prefix`(기본 `QRTZ_`), `clustered`, `datasource`(`primary`/`separate`), `ddl_resource` |
| `shedlock` | `present`, `provider`, `using_db_time`, `datasource` |
| `datasources` | `@Bean ... DataSource` 메서드 목록 `[{bean, qualifier}]` (단일이면 `[]`) |
| `isolation.db_per_test` | `supported`, `reason`, `create_sql`, `grant_sql`, `ddl_strategy`, `ddl_files` |
| `scheduled` | `service`(`scheduled`), `inject_service`(`scheduled-inject`), `launcher_class`, `loader_path`, `compose_services`, `warnings` |
| `recipes.compose_scheduled` | compose 레시피 문자열 (MySQL/MariaDB 만 생성) |

`docker_compose.services`에 `scheduled`, `scheduled-inject`가 추가됩니다.

### 테스트별 DB 스키마 격리 (`isolation.db_per_test`)

- MySQL/MariaDB 이고 Quartz·ShedLock 이 모두 primary DataSource 를 쓰면 `supported=true`.
- **PostgreSQL 은 이번 릴리스 미지원** — `supported=false`, `reason="postgresql db_per_test 미지원 — lock 모드"`(`inspect-batch`가 `lock` 모드로 내려감).
- Quartz/ShedLock 이 별도 DataSource 를 쓰면 `supported=false` (스키마 URL 오버라이드가 미치지 않음).
- `ddl_strategy` (이 값이 정본, `inspect-batch`는 복사만 한다):
  `flyway-core`/`liquibase-core` 의존성 또는 `spring.sql.init.mode=always` 면 `app_migration`
  (테스트는 앱이 만들지 않는 인프라 DDL — `shedlock`/`QRTZ_*`/Spring Batch 메타 — 만 적용), 아니면 `files`
  (`00-init-schema.sql` + `02-shedlock.sql` + JDBC store 면 `03-quartz-<db>.sql`).
  `spring.quartz.jdbc.initialize-schema=always` 는 업무 스키마 전략을 바꾸지 않는다 — 앱이 `QRTZ_*` 만 만들므로 `03-quartz-<db>.sql` 만 뺀다.
  Spring Batch 가 classpath 에 있고 `batch.schema_init.provision_required` 이면(예: `@Scheduled` 가 `JobLauncher` 로 Job 실행)
  `ddl_files` 에 `docker/init-db/01-spring-batch-schema.sql`(00 다음)을 넣고 `scheduled.warnings` 로 추출을 안내한다.
  `DataSourceInitializer` 커스텀 초기화 코드만 있으면 판정 불가 → `supported=false`, `ddl_strategy=null`.

### `scheduled` / `scheduled-inject` compose 서비스

- `scheduled` — 원래 entrypoint(`java -jar /app/app.jar`)로 오래 실행되는 SUT. 프로퍼티 경로(best-effort)에서 쓴다.
- `scheduled-inject` — `java -cp /app/app.jar -Dloader.path=/bbtg,BOOT-INF/classes,BOOT-INF/lib <launcher_class>`,
  볼륨 `./bbtg-override:/bbtg:ro`. 주입 경로(기본)에서 쓴다. `launcher_class`는 Boot 3.2 이상이면
  `org.springframework.boot.loader.launch.PropertiesLauncher`, 미만이면 `org.springframework.boot.loader.PropertiesLauncher`.
- 두 서비스 모두 `profiles: [scheduled]`, `restart: "no"`, `TZ: UTC`, DB URL 에 `connectionTimeZone=UTC`(MariaDB 는 `timezone=UTC`).
  따라서 프로필 없이 `docker compose up`을 하면 기동되지 않는다.
- DB 서비스는 `--default-time-zone=+00:00`.

### `--write-ddl <dir>`

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/prepare-test-env/cli.py --path . --write-ddl docker/init-db
```

`02-shedlock.sql`(ShedLock 공식 MySQL DDL)과, JDBC job store 면 `03-quartz-<db>.sql`을 씁니다. DB 저장 잡(db-scheduler)이 있으면 `04-dbscheduler-<db>.sql` 도 씁니다.
Quartz DDL 은 `~/.m2`·Gradle 캐시의 `quartz-<version>.jar`(`quartz-jobs` 제외)에서 `org/quartz/impl/jdbcjobstore/tables_mysql_innodb.sql` 을
꺼내며(`table_prefix`가 기본이 아니면 치환), 버전은 빌드 파일(`quartz` 의존성, 또는 Boot 가 관리하는 값 — 로컬 `~/.m2`의 `spring-boot-dependencies` pom)에서 해석하고, 해석에 실패하면 로컬 캐시의 가장 최신 jar 를 쓰며 경고합니다(`--quartz-version`으로 고정 가능).
jar 를 못 찾으면 경고와 함께 `unzip -p <jar> <resource> > <out>` 명령을 안내합니다.

## DDL 스캔 동시성 위험 탐지

DDL 및 스토어드 함수/프로시저 스캔 시, "조회 후 없으면 INSERT(check-then-insert)" 패턴을 **동시성 위험(concurrency hazard)** 으로 분류하여 리포트하고 init-db 사전 시드를 권고합니다.

### 위험 패턴

두 세션이 동시에 SELECT → 둘 다 없다고 판단 → 동시에 INSERT → `Duplicate entry` 충돌:

```sql
-- 위험: check-then-insert 패턴
IF NOT EXISTS (SELECT 1 FROM SEQUENCES WHERE SEQ_ID = ?) THEN
    INSERT INTO SEQUENCES (SEQ_ID, SEQ_VAL) VALUES (?, 0);
END IF;
```

### 탐지 대상

| 패턴 | 설명 |
|------|------|
| `FUN_NEXT_SEQ_VAL`, `fun_next_seq_val` | 커스텀 시퀀스 채번 함수 |
| `getNextSeq`, `getNext*Seq` | Java 서비스 레이어 시퀀스 조회 |
| `SELECT … FROM SEQUENCES WHERE SEQ_ID` | SEQUENCES 테이블 직접 조회 |
| `IF NOT EXISTS … INSERT INTO` | check-then-insert 패턴 (SQL) |

### 리포트 형식

동시성 위험이 감지되면 산출물 JSON에 `concurrency_hazards` 필드로 포함합니다:

```json
{
  "concurrency_hazards": [
    {
      "type": "SEQUENCE_LAZY_INIT",
      "location": "FUN_NEXT_SEQ_VAL in stored_functions.sql",
      "pattern": "check-then-insert on SEQUENCES table",
      "recommendation": "init-db에서 SEQ_ORDER, SEQ_PAYMENT 등 사용되는 모든 SEQ_* 행을 사전 시드"
    }
  ]
}
```

## 비 Boot 앱 (4a, `--resolve-classpath`)

Spring Boot가 아닌 Spring Batch 앱(F2)은 빌드한 뒤 `python3 "$CLAUDE_PLUGIN_ROOT"/skills/prepare-test-env/cli.py --path . --resolve-classpath`를 실행한다(먼저 `mvn -q -DskipTests package`). 런타임이 `spring`·`plain`이고 그 런타임 형태의 신호가 소스에 하나라도 있는 비 Boot 앱에만 적용되며(`forms.nonboot_signals_present`, 주석·식별자 일부는 신호가 아니다) Boot 앱 출력은 바뀌지 않는다.

- **실행 jar 판정**: shade/assembly 산출물 여부, `Main-Class`, XML 네임스페이스 항목, `jdeps` 폐포를 보고 실행 jar로 쓸 수 있으면 그대로, 아니면 `mvn dependency:copy-dependencies` 폴백(명령행 인자만, 빌드 파일은 수정하지 않는다)을 쓴다. 근거는 `checks`에 기록된다(`packager_profile`, `jdeps: "error"` 포함).
- **산출물**: 출력 JSON의 `runtime`(판정)·`recipes.compose_batch_plain`·`recipes.dockerfile_batch_plain`, 그리고 `.bbtg/artifacts/test-env/runtime.json`.
- **샌드박스 네트워크**: `bbtg-sandbox`(`internal: true`). `db`·`wiremock`은 default와 샌드박스 둘 다, `batch`는 샌드박스에만 붙는다.
- **4a 범위 밖**: Gradle 빌드(`build_unsupported:`)나 MySQL/MariaDB 밖 방언(`dialect_unsupported:`)이면 비 Boot 레시피를 만들지 않고 `runtime.unsupported`에 사유를 남기며 exit 2다. `run-batch-job`·`--probe-forms`는 이를 사전 검사에서 exit 3으로 거부한다.
- 다음 단계는 `run-batch-job --probe-forms`다.

### 빌드·Java 수준·모듈 (4d)

- **공통 인자**: `--build {maven,gradle,ant,eclipse}`·`--module <path>`·`--java-release N`·`--boot-major {2,3}`·`--maven-profile`·Ant·Eclipse 플래그·`--layout`은 실행기와 같은 정의(`common_lib/build_cli.py`)다. 빌드 판정은 `build_adapters.registry.classify`(Maven·Gradle 값은 이전과 같다).
- **`--module`**: 멀티 모듈에서 배치 진입점(main 또는 XML Job)이 있는 모듈이 둘 이상이고 `--module`이 없으면 `ERROR: multiple modules contain batch entry points: a, b — use --module <path>`로 exit 2다. 후보가 하나면 그 모듈을 쓰고, 후보 밖 모듈을 지정하면 경고만 남기고 진행한다. 소스·리소스 루트는 그 모듈의 레이아웃(`<sourceDirectory>`·Gradle `sourceSets` 등)에서 읽는다.
- **runtime 섹션 추가 필드**: `build_evidence`·`modules`·`module`·`java_release`(정수)·`java_release_source`(`build`|`user_flag`)·`runtime_image`(`eclipse-temurin:<8|11|17|21>-jre`)·`app_artifact`(프로젝트 루트 기준, 모듈 접두 포함 — 예 `batch-app/target/batch-app-1.0.jar`). 기존 `jar`·`strategy`·`lib_dir` 값의 의미는 같다(`lib_dir`은 모듈 접두 포함). Java 수준을 판정할 수 없으면 `runtime.unsupported`에 `java_level_unknown: <module>`이 들어가고 레시피를 만들지 않는다.
- **project 추가 필드**: `java_release`·`runtime_image`(Boot 앱 포함). `java_version` 문자열은 그대로다.
- **Dockerfile**: `FROM <runtime_image>`, `COPY <app_artifact> /app/app.jar`(classes 디렉터리면 `/app/classes/`), `COPY <lib_dir> /app/lib`. 단일 모듈 Maven(Java 17)은 이전과 바이트 단위로 같다.

### 비 Boot 상주형 (4b — Quartz F3·F5, Timer·Executor F8)

- **`scheduled` 서비스**: 상주형 신호가 있으면 `recipes.compose_scheduled_plain`에 `scheduled` 서비스(`profiles: [scheduled]`, `bbtg-sandbox`만, 엔트리포인트는 `batch`와 같은 `java -cp /bbtg-overlay:…`)를 만든다. `scheduled-inject`는 만들지 않는다. 종료형(F2)과 같이 있으면 한 compose에 `batch`·`scheduled`를 모두 넣고 `compose_batch_plain`·`compose_scheduled_plain`이 같은 내용이다. agent jar·설정·overlay는 실행기가 `docker compose run -v`로 붙인다.
- **runtime.json**: 상주형이 있을 때만 `services`(`["batch"?, "scheduled"]`)와 `wiremock_aliases`를 더한다(없으면 소비자는 `["batch"]`로 본다). `container_db`의 사용자·비밀번호가 없으면 compose 머리와 같은 기본값 `app_user`·`app_pass`를 쓴다.
- **Quartz DDL**: 비 Boot JDBC Quartz(`quartz.properties`의 jdbcjobstore, Spring 스케줄러 팩토리 빈에 dataSource)면 `isolation.db_per_test.ddl_files`에 `docker/init-db/03-quartz-<db>.sql`을 등록하고 실행 때 그 파일을 직접 쓴다(`--write-ddl` 불필요). quartz jar는 `~/.m2`·Gradle 캐시에서 찾는다. 생성 파일의 첫 줄은 `-- bbtg:generated quartz-ddl v1 (prefix …, quartz …)` 표식이다. 표식이 있으면 다시 만들고, 표식 없는 기존 파일은 사용자 파일로 보고 그대로 둔 채 경고한다(`--write-ddl docker/init-db`를 주면 덮어쓴다). 표식 파일은 `database.ddl_files`·`existing_infra.init_db_dir`에 넣지 않아 재실행 출력이 같다. Quartz 데이터소스는 앱 DB와 같은 것(`quartz.datasource: "primary"`)으로 본다 — `org.quartz.dataSource.*` URL이 앱 DB와 다른 앱도 테스트별 스키마(db_per_test)로 판정하므로, 그런 앱은 Quartz 테이블이 실제로 다른 DB에 생긴다는 점을 확인해야 한다(정적 근사).
- **하드코딩 외부 URL**: 소스의 `http://<host>:8080/…` 리터럴은 `wiremock` 서비스의 샌드박스 네트워크 별칭(`aliases: ["<host>"]`, 따옴표 문자열)으로 WireMock에 보낸다. `https`·다른 포트·`localhost`·IP·compose 서비스 이름(거부 목록 정본 `config_sources.NOT_ALIASABLE`)은 별칭을 만들지 않는다(`external_url_hardcoded:`). 추출 규칙은 `common_lib/config_sources.external_hosts`·`wiremock_aliases`로 inspect-batch와 같다.
- **비표준 JDBC URL**: `jdbc:<db>://host[:port]/<db>` 꼴이 아니면(다중 호스트, `loadbalance:` 등. host·port 자리의 `${…}` placeholder 하나는 표준으로 보고 compose `db`로 바꾼다) `runtime.unsupported`에 `dialect_unsupported: non-standard JDBC URL …`을 남기고 레시피를 만들지 않는다.
