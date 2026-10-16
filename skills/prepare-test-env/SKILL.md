---
name: prepare-test-env
description: 프로젝트를 정적 분석하여 테스트 환경 구성(빌드 시스템, DB, 서버 기동 방식, WireMock 포트, DDL 위치)을 감지하고 JSON 산출물을 생성합니다. DDL/스토어드 함수 스캔 시 동시성 위험 패턴을 분류하여 리포트합니다.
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
