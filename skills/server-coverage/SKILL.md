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

`--start-cmd`로 서버 기동 커맨드를 지정합니다. 스킬이 `JAVA_OPTS`와 `JAVA_TOOL_OPTIONS` 환경변수에
JaCoCo agent를 자동 설정합니다.

### 서버 종료 방식

- Docker Compose 모드: `docker compose stop app` → 컨테이너 SIGTERM → exec 파일 생성
- 로컬 프로세스 모드: SIGTERM → JVM shutdown hook → exec 파일 생성

### 빌드 시스템 자동 감지

테스트 실행 시 Maven/Gradle을 자동 감지합니다:
- `build.gradle` 존재 → `./gradlew test --tests <TestClass>`
- 그 외 → `mvn test -Dtest=<TestClass>`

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
