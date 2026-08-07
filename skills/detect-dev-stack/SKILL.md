---
name: detect-dev-stack
description: >
  Analyze a Java/Spring project directory to automatically detect and extract its core development stack.
  Identifies build system, language version, database/ORM (with exact driver version), API & communication libraries,
  security frameworks, productivity tools, testing tools, and legacy framework detection.
  Optionally saves artifact to `.bbtg/artifacts/dev-stack/` for token-efficient reuse.
license: Apache-2.0
metadata:
  author: custom
  version: "2.0"
  compatibility: "Java, Spring Boot, Spring Framework (legacy), Maven/Gradle"
---

# Detect Development Stack

Analyzes a Java/Spring project's build files (`pom.xml`, `build.gradle`) and configuration files
(`application.yml`, `application.properties`) to determine the technology stack used.

## Usage

```bash
# 기본: stdout JSON 출력만
python3 "$CLAUDE_PLUGIN_ROOT"/skills/detect-dev-stack/main.py --path [PROJECT_DIR]

# 산출물 파일 저장 (`.bbtg/artifacts/dev-stack/{ProjectName}.md`)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/detect-dev-stack/main.py --path [PROJECT_DIR] --save-artifact
```

## Arguments

- `--path`: (필수) The root directory of the project to analyze.
- `--save-artifact`: (선택) 산출물을 `.bbtg/artifacts/dev-stack/{ProjectName}.md`에 저장.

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
