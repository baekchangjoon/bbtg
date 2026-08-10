---
name: mutate-red-params
description: >
  collect-key-params의 RED 파라미터에 대해 변조 룰(NULL, EMPTY, WHITE_SPACE, SPECIAL_CHAR 등)을
  적용하여 Invalid Input 테스트 계획과 Java 코드 스니펫을 자동 생성합니다.
  API 레벨 변조 패턴(빈 body, 오버플로우, XSS, 비정상 헤더, 구조 변조, 잘못된 HTTP 메서드)도 생성합니다.
license: Apache-2.0
metadata:
  author: custom
  version: "1.0"
  compatibility: "Java, Spring Boot, RestAssured, JUnit 5"
---

# Generate Invalid Input from RED Parameters

RED로 분류된 API 파라미터에 대해 체계적인 Invalid Input(Validation Test Case) 변조 테스트를 생성합니다.

## 변조 룰

### 파라미터 레벨

| Rule | 적용 조건                                   | 이유 |
|------|-----------------------------------------|------|
| NULL | RED 파라미터 전체 무조건                         | 거의 항상 분기 존재 |
| EMPTY | RED 파라미터 전체 무조건                         | isEmpty 체크 보편적 |
| WHITE_SPACE | RED 파라미터 중(DB_WHERE & EQUALITY_CHECK)   | trim 누락 버그 탐지 |
| SPECIAL_CHAR | RED 파라미터 중 DB_WHERE                     | SQL injection 방어 검증 |
| LENGTH_EXCEEDED | RED 파라미터 중 boundary 힌트 또는 DDL 컬럼 길이 확인 가능한 것 | 길이 제약 없으면 무의미 |
| LENGTH_SHRUNK | RED 파라미터 중 boundary 힌트 또는 DDL 컬럼 길이 확인 가능한 것 | 길이 제약 없으면 무의미 |
| INVALID_FORMAT | RED 파라미터 중 날짜/숫자 파싱 로직이 있는 것만                | String 파라미터엔 무의미 |

### 간접 제어 (accessor 패턴 기반 자동 판별)

DB 데이터나 외부 API 응답에서 파생되는 파라미터를 accessor 패턴으로 자동 판별합니다.
특정 프로젝트의 도메인 용어(enc_key, partner 등)에 의존하지 않습니다.

**판별 기준:**
- `(db-derived)` 접두사 → DB 조회 결과에서 파생
- `request.getAttribute("...")` → 인터셉터/필터에서 DB 조회 후 세팅
- reason detail에 외부 호출 패턴 (RestTemplate, WebClient, FeignClient 등) → 외부 API 응답

| Rule | 적용 조건 | 제어 방법 | 이유 |
|------|-----------|-----------|------|
| DB_DATA_NULL | accessor가 DB 파생 또는 request attribute | SQL: 해당 필드를 NULL로 설정 | DB 조회 결과 null 검증 |
| DB_DATA_EMPTY | accessor가 DB 파생 또는 request attribute | SQL: 해당 필드를 빈 문자열로 설정 | DB 조회 결과 빈 값 검증 |
| DB_DATA_INVALID | 위 조건 + BRANCH_CONDITION reason 존재 | SQL: 해당 필드를 비정상 상태로 설정 | 비정상 상태 데이터 검증 |
| EXTERNAL_ERROR | reason detail에 외부 호출 패턴 감지 | Mock: HTTP 500 응답 | 외부 API 에러 시 처리 검증 |
| EXTERNAL_INVALID | reason detail에 외부 호출 패턴 감지 | Mock: 잘못된 응답 반환 | 파싱 실패 시 처리 검증 |
| EXTERNAL_EMPTY | reason detail에 외부 호출 패턴 감지 | Mock: 빈 응답 반환 | 빈 응답 시 처리 검증 |

### API 레벨 (--api-path 지정 시)

| 패턴 | 설명 |
|------|------|
| EMPTY_BODY | 데이터를 아예 안 보내거나 빈 값 전송 |
| OVERFLOW | 정상보다 훨씬 큰 데이터 전송 |
| XSS_INJECTION | XSS/SQL injection 공격 문자열 전송 |
| BAD_HEADER | 잘못된 Content-Type 전송 |
| STRUCTURE_TAMPER | 필드 타입 변경/Body 구조 변조 |
| WRONG_METHOD | 잘못된 HTTP 메서드 전송 |

## Usage

```bash
# Mode 1: collect-key-params JSON 직접 사용
python3 "$CLAUDE_PLUGIN_ROOT"/skills/mutate-red-params/cli.py \
  --params-json .bbtg/artifacts/key-params/MyService_myMethod.json

# Mode 2: Service 파일에서 직접 추출
python3 "$CLAUDE_PLUGIN_ROOT"/skills/mutate-red-params/cli.py \
  --file src/main/java/.../MyService.java \
  --method myMethod

# 전체 옵션 (DDL + API 레벨 변조 포함)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/mutate-red-params/cli.py \
  --params-json params.json \
  --ddl-path docker/init-db/00-schema.sql \
  --api-path /api/chgDataPgpay \
  --http-method POST \
  --content-type URLENC
```

## Arguments

| 인자 | 필수 | 설명 |
|------|------|------|
| `--params-json` | ✅* | collect-key-params JSON 파일 (*--file과 택1) |
| `--file` | ✅* | Service Java 파일 (*--params-json과 택1) |
| `--method` | --file 시 필수 | 분석 대상 메서드명 |
| `--ddl-path` | ❌ | DDL SQL 파일 (LENGTH_EXCEEDED/SHRUNK용) |
| `--test-plan` | ❌ | 기존 test-plan artifact (중복 방지) |
| `--api-path` | ❌ | API 경로 (API 레벨 변조 생성) |
| `--http-method` | ❌ | HTTP 메서드 (기본: POST) |
| `--content-type` | ❌ | URLENC \| JSON \| MULTIPART (기본: URLENC) |
| `--output` | ❌ | artifact 출력 디렉토리 (기본: .bbtg/artifacts/invalid-input-plan) |

## Output

### JSON (stdout)

```json
{
  "class": "MyService",
  "method": "myMethod",
  "case_cases": [
    {
      "id": "invalidInput_phone_NULL",
      "param": "phone",
      "mutation": "NULL",
      "mutated_value": null,
      "expected_error": "6026",
      "java_snippet": "..."
    }
  ],
  "api_level_cases": [...],
  "summary": {
    "param_cases": 14,
    "api_level_cases": 6,
    "total": 20,
    "by_mutation": {"NULL": 5, "EMPTY": 5, "WHITE_SPACE": 2, "SPECIAL_CHAR": 2}
  },
  "artifact_path": ".bbtg/artifacts/invalid-input-plan/MyService_myMethod.md"
}
```

### Markdown Artifact

`.bbtg/artifacts/invalid-input-plan/{ClassName}_{MethodName}.md`에 저장:
- RED 파라미터 변조 테이블
- API 레벨 변조 테이블
- Java 코드 스니펫 (복사하여 기존 BlackBoxTest에 붙여넣기 가능)

## 연계 스킬

```
collect-key-params → [이 스킬] → test code에 Invalid Input 추가
```

- **입력**: `collect-key-params` 출력 (RED 파라미터 + reasons)
- **출력**: Invalid Input 테스트 계획 + Java 코드 스니펫
- **활용**: 생성된 코드를 기존 `*BlackBoxTest.java`에 추가
