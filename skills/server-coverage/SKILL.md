---
name: server-coverage
description: >
  JaCoCo 서버 인프라 관리 스킬. Docker Compose로 앱 서버를 JaCoCo agent 포함하여 기동하고,
  테스트 실행 후 앱 컨테이너를 종료하여 커버리지 리포트(HTML/XML)를 생성합니다.
  리포트 분석은 assess-coverage 스킬이 담당합니다.
license: Apache-2.0
metadata:
  author: custom
  version: "5.0"
  compatibility: "Java, Spring Boot, Spring Framework, JPA, MyBatis, Docker Compose, Maven, Gradle"
---

# JaCoCo Server Infrastructure

Docker Compose로 앱 서버에 JaCoCo agent를 붙여서 Black-Box API 테스트의 서버 사이드 커버리지를 측정합니다.

## 핵심 원리

Black-Box 테스트는 RestAssured로 HTTP 요청을 보내고, 실제 비즈니스 로직은 서버 JVM에서 실행됩니다.
따라서 커버리지를 측정하려면 **서버 JVM에 JaCoCo agent를 붙여야** 합니다.

### Docker Compose 모드 (권장)

`--docker-compose`로 Docker Compose 파일을 지정합니다. app 서비스의 `JAVA_TOOL_OPTIONS` 환경변수에
JaCoCo agent가 설정되어 있어야 합니다. 스킬이 app 서비스를 빌드/기동하고, 테스트 후 종료하여 exec 파일을 수집합니다.

docker-compose.yml의 app 서비스 설정 예시:
```yaml
app:
  environment:
    JAVA_TOOL_OPTIONS: >-
      -javaagent:/jacoco/jacocoagent.jar=destfile=/jacoco-output/server-coverage.exec,append=false,includes=com.example.demo.*
  volumes:
    - ./jacoco-agent:/jacoco
    - ./jacoco-output:/jacoco-output
```

`jacoco-agent/`(agent JAR 자동 복사)와 `jacoco-output/`(exec 출력) 디렉토리는 **docker-compose 파일 위치 기준**으로 생성·사용된다 (예: `docker/docker-compose.yml`이면 `docker/jacoco-agent/`, `docker/jacoco-output/`). volume 경로도 compose 파일 기준 상대경로로 작성한다.

```yaml
```

### 로컬 프로세스 모드 (fallback)

`--start-cmd`로 서버 기동 커맨드를 지정합니다. 스킬이 `JAVA_TOOL_OPTIONS` 환경변수에
JaCoCo agent를 자동 설정합니다.

### JAVA_TOOL_OPTIONS는 덮어쓰지 않고 append한다

스킬은 **호스트 프로세스 환경**의 `JAVA_TOOL_OPTIONS`를 보존한 채 JaCoCo agent를 뒤에 덧붙인다.
통째로 치환하면 다른 javaagent(예: OpenTelemetry)가 사라져 trace/baggage 전파가 끊기고,
그 결과 WireMock 라우팅이 404가 되는 식으로 **원인 파악이 어려운 실패**가 난다.
이미 jacoco `-javaagent`가 들어 있으면 그 항목만 제거해 중복 로드를 막는다(케이싱 무시).

> ⚠️ **Docker Compose 모드의 한계**: 병합 대상은 스킬이 `docker compose`에 넘기는 **호스트 env**다.
> compose 파일의 서비스 `environment:`에 값이 **직접** 적혀 있으면 그 값이 우선하므로, 여기서
> 병합한 결과는 컨테이너에 반영되지 않는다. 스킬은 compose 파일에서 이 상황을 감지하면 기동 시
> 경고를 출력한다. 해결책은 둘 중 하나다:
>
> 1. compose에서 호스트 값을 보간한다 — `JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}` (권장).
>    이러면 스킬이 만든 "기존 옵션 + JaCoCo agent" 문자열이 그대로 주입된다.
> 2. compose 파일 안에서 JaCoCo agent와 기존 agent(OTEL 등)를 **모두 명시**한다.
>    아래 예시처럼 agent를 직접 적는 경우가 여기에 해당하며, 이때 OTEL agent 보존은
>    compose 파일 작성자의 책임이다.

### 전제 조건: JaCoCo agent/CLI JAR 준비

스킬은 JAR을 **네트워크에서 내려받지 않는다**. Maven 로컬 저장소(`~/.m2/repository`) 또는
Gradle 캐시(`~/.gradle/caches/modules-2/files-2.1`)에 이미 있는
`org.jacoco.agent`(`-runtime.jar`)와 `org.jacoco.cli`(`-nodeps.jar`)를 찾아 쓰고,
**둘 다 존재하는 가장 높은 공통 버전**을 사용한다(버전 불일치 방지). 없으면 실행 전에 아래로
캐시에 내려받아 둔다.

```bash
# 1) 원하는 버전 확인 후 (예: 0.8.12) Maven으로 두 JAR을 로컬 저장소에 받는다
mvn -q org.apache.maven.plugins:maven-dependency-plugin:3.6.1:get \
    -Dartifact=org.jacoco:org.jacoco.agent:0.8.12:jar:runtime
mvn -q org.apache.maven.plugins:maven-dependency-plugin:3.6.1:get \
    -Dartifact=org.jacoco:org.jacoco.cli:0.8.12:jar:nodeps

# 2) 확인 — 두 JAR이 같은 버전으로 존재해야 한다
ls ~/.m2/repository/org/jacoco/org.jacoco.agent/0.8.12/
ls ~/.m2/repository/org/jacoco/org.jacoco.cli/0.8.12/
```

Gradle만 쓰는 프로젝트라면 `build.gradle`에 `id 'jacoco'` 플러그인을 추가하고 `./gradlew test`를
한 번 실행하면 agent JAR이 캐시에 생기지만, **리포트 생성용 `org.jacoco.cli`는 그 경로로 받아지지
않는다.** CLI JAR은 위 `mvn dependency:get`으로 별도 확보해야 한다 (미확보 시 리포트 단계에서
"JaCoCo CLI JAR을 찾을 수 없음"으로 중단된다).

### 서버 종료 방식

- Docker Compose 모드: `docker compose stop app` → 컨테이너 SIGTERM → exec 파일 생성
- 로컬 프로세스 모드: SIGTERM → JVM shutdown hook → exec 파일 생성

### 빌드 시스템 자동 감지

테스트 실행 시 Maven/Gradle을 자동 감지합니다:
- `build.gradle` 존재 → `./gradlew test <재실행 플래그> --tests <TestClass>`
- 그 외 → `mvn test -Dtest=<TestClass>`

**Gradle 재실행 플래그는 버전에 따라 분기한다.** `--rerun`은 Gradle 7.6~8.x의 태스크 옵션이며,
Gradle 9.x에서는 제거되어 `Unknown command-line option '--rerun'`으로 즉시 실패한다. 스킬은
`gradle/wrapper/gradle-wrapper.properties`(없으면 `gradlew --version`)에서 버전을 읽어
7.6~8.x면 `--rerun`, 그 외(9.x·7.5 이하·버전 불명)면 `--rerun-tasks`를 사용한다.

리포트 생성 시 클래스 경로도 자동 감지:
- Gradle → `build/classes/java/main`, 리포트 → `build/reports/server-coverage/`
- Maven → `target/classes`, 리포트 → `target/site/server-coverage/`

## 사용법

```bash
# 전체 워크플로우 — Maven 프로젝트
python3 "$CLAUDE_PLUGIN_ROOT"/skills/server-coverage/cli.py \
  --project-dir . \
  --start-cmd "./mvnw spring-boot:run" \
  --test-classes "CouponEnablerBlackBoxTest" \
  --base-package com.example.app \
  --server-url http://localhost:8080 \
  --db-url "jdbc:mariadb://localhost:3307/mydb" \
  --db-user test --db-password test

# 전체 워크플로우 — Gradle 프로젝트
python3 "$CLAUDE_PLUGIN_ROOT"/skills/server-coverage/cli.py \
  --project-dir . \
  --start-cmd "./gradlew bootRun" \
  --test-classes "OrderControllerBlackBoxTest" \
  --base-package com.example.app \
  --server-url http://localhost:8080 \
  --db-url "jdbc:mysql://localhost:3306/mydb" \
  --db-user test --db-password test

# Docker Compose 모드 (권장)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/server-coverage/cli.py \
  --project-dir . \
  --docker-compose docker/docker-compose.yml \
  --test-classes "MyBlackBoxTest" \
  --base-package com.example.app \
  --server-url http://localhost:8080 \
  --db-url "jdbc:mysql://localhost:13306/mydb" \
  --db-user test --db-password test \
  --wiremock-url http://localhost:9090

# Tomcat 기반 프로젝트 예시
python3 "$CLAUDE_PLUGIN_ROOT"/skills/server-coverage/cli.py \
  --project-dir . \
  --start-cmd "bash target/tomcat-local/start.sh" \
  --server-dir target/tomcat-local \
  --test-classes "MyBlackBoxTest" \
  --base-package com.example.app \
  --server-url http://localhost:8080

# 리포트만 생성 (서버가 이미 종료된 경우)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/server-coverage/cli.py \
  --project-dir . \
  --base-package com.example.app \
  --report-only

# 서버 기동만 (테스트는 별도 실행)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/server-coverage/cli.py \
  --project-dir . \
  --start-cmd "./gradlew bootRun" \
  --base-package com.example.app \
  --start-only

# 서버 종료 + 리포트 생성
python3 "$CLAUDE_PLUGIN_ROOT"/skills/server-coverage/cli.py \
  --project-dir . \
  --base-package com.example.app \
  --stop-and-report
```

## Arguments

| 인자 | 필수 | 설명 |
|------|------|------|
| `--project-dir` | ✅ | 프로젝트 루트 디렉토리 |
| `--docker-compose` | ✅* | Docker Compose 파일 경로 (권장, *start-cmd와 택1) |
| `--start-cmd` | ✅* | 서버 기동 커맨드 (fallback, *docker-compose와 택1) |
| `--project-name` | ❌ | docker compose 프로젝트 이름(`-p`). 병렬 실행·스코프 격리용 |
| `--app-service` | ❌ | Docker Compose에서 앱 서비스 이름 (기본: app) |
| `--test-classes` | ❌ | 실행할 테스트 클래스 (쉼표 구분) |
| `--server-url` | ❌ | 테스트 대상 서버 URL (기본: http://localhost:8080) |
| `--db-url` | ❌ | DB JDBC URL |
| `--db-user` | ❌ | DB 사용자 |
| `--db-password` | ❌ | DB 비밀번호 |
| `--wiremock-url` | ❌ | WireMock URL (테스트 시스템 프로퍼티로 전달) |
| `--server-dir` | ❌ | 서버 작업 디렉토리 (미지정 시 빌드 시스템에 따라 자동 결정) |
| `--includes` | ❌ | JaCoCo includes 패턴 (미지정 시 base-package 기반 자동 생성) |
| `--base-package` | ❌ | 커버리지 대상 패키지 (기본: com/example/demo) |
| `--max-wait` | ❌ | 서버 기동 대기 시간 초 (기본: 60) |
| `--start-only` | ❌ | 서버 기동만 수행 |
| `--report-only` | ❌ | 리포트만 생성 |
| `--stop-and-report` | ❌ | 서버 종료 + 리포트 생성 |

## Output

- Maven: `target/site/server-coverage/` — HTML/XML 커버리지 리포트
- Gradle: `build/reports/server-coverage/` — HTML/XML 커버리지 리포트
- `<server-dir>/server-coverage.exec` — JaCoCo 실행 데이터

## Docker Compose 모드 워크플로우

```
1. docker compose up -d --build app (JaCoCo agent는 JAVA_TOOL_OPTIONS로 이미 설정됨)
2. 서버 준비 대기 (health check)
3. ./gradlew test --tests <TestClass> (또는 mvn test)
4. docker compose stop app → 컨테이너 SIGTERM → exec 파일 생성
5. docker/jacoco-output/server-coverage.exec → target/server/ 복사
6. jacococli report → HTML/XML 리포트
7. 커버리지 요약 출력
```

## 연계 스킬

리포트 생성 후 커버리지 분석은 `assess-coverage` 스킬을 사용합니다:

```bash
# 타겟 클래스 커버리지 판정
python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-coverage/cli.py \
  --classes "SampleChgDataPgController,PartnerService"

# 미커버 라인 분석
python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-coverage/cli.py \
  --classes "SampleChgDataPgController" --uncovered
```
