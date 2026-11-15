---
name: inspect-stack
description: >
  Analyze a Java/Spring project directory to automatically detect and extract its core development stack.
  Identifies build system, language version, database/ORM (with exact driver version), API & communication libraries,
  security frameworks, productivity tools, testing tools, and legacy framework detection.
  Optionally saves artifact to `.bbtg/artifacts/dev-stack/` for token-efficient reuse.
license: Apache-2.0
metadata:
  author: custom
  version: "2.0"
  compatibility: "Java 8+, Spring Boot 2.x/3.x, Spring Framework (legacy), Maven/Gradle"
---

# Detect Development Stack

Analyzes a Java/Spring project's build files (`pom.xml`, `build.gradle`) and configuration files
(`application.yml`, `application.properties`) to determine the technology stack used.

## Usage

```bash
# 기본: stdout JSON 출력 + 산출물 저장 (`.bbtg/artifacts/dev-stack/{ProjectName}.md`)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-stack/cli.py --path [PROJECT_DIR]

# 산출물 파일 저장 없이 stdout JSON만 출력
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-stack/cli.py --path [PROJECT_DIR] --no-save-artifact

# docker-compose.yml / start-server.sh 스캐폴딩 생성 (없을 때만)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-stack/cli.py --path [PROJECT_DIR] --generate-test-infra
```

## Arguments

- `--path`: (필수) The root directory of the project to analyze.
- `--no-save-artifact`: (선택) 산출물 파일 저장을 생략하고 stdout JSON만 출력.
- `--save-artifact`: (선택, 하위 호환) 기본 동작과 동일 — 지정하지 않아도 산출물은 저장됩니다.
- `--generate-test-infra`: (선택) `docker/docker-compose.yml`, `scripts/start-server.sh`가 없으면 생성.

## Detection notes

- `application.yml`/`application.yaml`의 **중첩 YAML**과 `application.properties`의 flat 형식을
  모두 파싱하여 `server.port`, `server.servlet.context-path`,
  `spring.datasource.{url,username,password,driver-class-name}`를 읽습니다 (표준 라이브러리만 사용).
- 서버 기동 명령은 `mvnw`/`gradlew` 래퍼가 프로젝트에 존재하면 래퍼(`./mvnw`, `./gradlew`)를,
  없으면 시스템 명령(`mvn`, `gradle`)을 제시합니다.

## Output

Outputs a structured JSON object detailing the detected stack:

- `project_info`: Build system, language version.
- `framework`: Spring Boot/Framework version, WebFlux usage, **legacy detection**.
- `database`: RDBMS (with **exact driver version**), NoSQL, ORM.
- `api_layer`: REST, documentation tools, validation.
- `communication`: Sync (Feign, RestTemplate) / Async (Kafka, RabbitMQ).
- `security`: Auth framework (Spring Security, JWT).
- `testing`: Testing frameworks (JUnit, Mockito).
- `observability`: Actuator, metrics, tracing.
- `test_env_compat`: Java 버전별 **WireMock, JUnit, RestAssured, Surefire 호환 버전**.
