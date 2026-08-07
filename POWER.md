---
name: "bbtg"
displayName: "BBTG — Black-Box Test Generator"
description: "Java/Spring API의 Black-Box Integration Test를 정적 분석 기반으로 자동 생성합니다. 내부 모킹 없이 실제 서버를 검증하며, 소스코드 분석부터 테스트 코드 생성, 커버리지 측정까지 전 과정을 파이프라인으로 수행합니다."
keywords: ["api-test", "integration-test", "black-box", "restassured", "wiremock", "jacoco", "java", "spring"]
author: "BBTG"
---

# BBTG — Black-Box Test Generator

내부 클래스 import 없이 RestAssured + WireMock + JDBC로 검증하는 Black-Box 테스트를 생성합니다. JaCoCo 구문 커버리지 70% 이상을 목표로 합니다.

## 필수 확인 사항

파이프라인 실행 전 아래 3가지가 준비되었는지 반드시 확인한다. 미충족 시 사용자에게 안내하고 파이프라인을 진행하지 않는다.

1. **Python 의존성**: `tree-sitter`, `tree-sitter-java` 패키지가 설치되어 있어야 한다.
   ```bash
   pip install tree-sitter tree-sitter-java
   ```
2. **bbtg 소스 경로 확인**: `.kiro/steering/`에 bbtg steering 파일(`test-generation.md`, `test-execution.md`)이, `.kiro/skills/`에 bbtg 스킬 파일(`detect-dev-stack/`, `dependency-tree/` 등)이 존재하는지 확인한다. 하나라도 없으면 사용자에게 "bbtg Power를 git clone한 디렉토리의 절대 경로를 알려주세요."라고 질문한다. `find`, `ls` 등으로 직접 탐색하지 않는다.
3. **steering 지침 복사**: 사용자가 알려준 경로에서 steering을 복사한다.
   ```bash
   mkdir -p .kiro/steering
   cp -r {bbtg 경로}/steering/* .kiro/steering/
   ```
4. **스킬 복사**: 같은 경로에서 skills를 복사한다.
   ```bash
   mkdir -p .kiro/skills
   cp -r {bbtg 경로}/skills/* .kiro/skills/
   ```

위 3가지가 확인되면, `.bbtg/` 디렉토리를 생성하고 사용자에게 참조 데이터를 안내한다.

```bash
mkdir -p .bbtg/references .bbtg/artifacts
```

사용자에게 아래 참조 데이터를 `.bbtg/references/`에 넣어달라고 요청한다 (선택사항이지만 테스트 정확도가 높아진다):

| 유형 | 파일 패턴 | 용도 |
|------|----------|------|
| DDL | `*.sql` | 테이블 구조, FK, 트리거 등 DB 스키마 참조 |
| API 스펙 | `*api*.yml`, `*api*.yaml` | 엔드포인트 요청/응답 스펙 교차 검증 |

## Available Steering Files

- **test-generation.md** (always) — 전체 테스트 생성 파이프라인 상세 지침. 테스트 코드 생성 시 반드시 참조
- **test-execution.md** (auto) — 테스트 실행 및 JaCoCo 커버리지 기반 보강 루프. 테스트 실행/커버리지 관련 요청 시 자동 로드
