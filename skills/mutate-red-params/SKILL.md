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

## ⚠️ 프로젝트 계약은 하드코딩하지 않는다 (필독)

인증 헤더와 응답 엔벨로프(성공/실패 필드, 에러코드 필드, 실패 상태코드)는 **프로젝트마다 다르다**.
이 스킬은 그 값을 절대 추측하지 않으며, **실측으로 주입된 값만** 코드로 생성한다.

| 항목 | 주입 경로 | 미주입 시 동작 |
|------|-----------|---------------|
| 인증 헤더 | `inspect-auth` 산출물의 `required_headers` (`--auth-artifact`, 또는 `.bbtg/artifacts/inspect-auth`에서 자동 탐색) | `.header(...)`를 **생성하지 않고** "실측 후 확정" TODO 주석 |
| 실패 상태코드 | `--error-status` | `.statusCode(...)` 생략 + TODO |
| 실패 엔벨로프 | `--envelope-field` + `--failure-value` | `.body(...)` 생략 + TODO |
| 에러코드 필드 | `--code-field` | 에러코드 단언 생략 (정적 분석 추정값은 주석으로만) |
| `resetWireMock();` | `--wiremock-reset` | 삽입하지 않음 |

필수 헤더가 **없는 것이 확인된** API는 `--no-auth-headers`를 명시하라 (TODO 주석까지 생략된다).
생성된 artifact 상단의 `## 적용된 실측 계약` 섹션에서 무엇이 확인되고 무엇이 미확인인지 확인할 수 있다.

**"미확인"과 "확인 결과 없음"은 다르다.** inspect-auth 산출물의 `required_headers`가
빈 배열(`[]`)이면 "헤더 없음이 확인됨"이지만, 키가 없거나 `null`이면 **미확인**으로 처리되어
TODO 주석이 남는다.

**실패 값의 타입은 보존된다.** 응답의 실패 판정 값이 문자열이 아니면(`false`, `0` 등)
`--response-contract` JSON으로 넘겨라 — 그 타입 그대로 Java 리터럴이 된다
(`equalTo(false)`). CLI 플래그 `--failure-value`는 항상 문자열로 해석된다.
문자열 값에 포함된 따옴표·역슬래시·개행은 자동으로 이스케이프되어 컴파일 가능한 코드가 나온다.

```json
// response-contract.json — 실측 후 작성
{"error_status": 400, "envelope_field": "success", "failure_value": false, "code_field": "code"}
```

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
| BAD_HEADER | 잘못된 Content-Type 전송 (GET/DELETE는 body 미전송) |
| STRUCTURE_TAMPER | 필드 타입 변경/Body 구조 변조 (GET/DELETE는 body 없이 query 기반 변조) |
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
| `--http-method` | ❌ | HTTP 메서드 오버라이드. 생략 시 key-params JSON의 `http_method`(plan-tests가 컨트롤러 핸들러에서 감지해 기록) → 없으면 POST |
| `--content-type` | ❌ | URLENC \| JSON \| MULTIPART (기본: URLENC) |
| `--output` | ❌ | artifact 출력 디렉토리 (기본: .bbtg/artifacts/invalid-input-plan) |
| `--auth-artifact` | ❌ | inspect-auth 산출물 JSON (required_headers 주입). 생략 시 자동 탐색 |
| `--no-auth-headers` | ❌ | 필수 헤더가 없음을 명시 (헤더·TODO 모두 생략) |
| `--response-contract` | ❌ | 실측 응답 계약 JSON `{error_status, envelope_field, failure_value, code_field}` |
| `--error-status` | ❌ | 검증 실패 시 실측 HTTP 상태코드 |
| `--envelope-field` / `--failure-value` | ❌ | 실패 판정 응답 필드명 / 그 실패 값 |
| `--code-field` | ❌ | 에러코드 응답 필드명 |
| `--wiremock-reset` | ❌ | 스니펫 서두에 `resetWireMock();` 삽입 |

> `--api-path`는 RED 파라미터가 0건이어도 API 레벨 변조 6건과 Markdown artifact를 생성한다.

## HTTP 메서드·파라미터명 계약 (key-params 연동)

- **HTTP 메서드**: `GET`/`DELETE`면 스니펫이 `.get(API_PATH)`/`.delete(API_PATH)` +
  `.queryParam(...)`(contentType 생략)으로 생성된다. 그 외에는 Content-Type에 맞는
  form/body 전송 + 해당 메서드 호출. 메서드는 `--http-method` > key-params JSON의
  `http_method` > POST 순으로 결정되며, 출력 JSON의 `http_method_source`로 출처를 확인한다.
- **파라미터명**: key-params JSON의 파라미터에 `http_name`(plan-tests가 컨트롤러 핸들러의
  `@RequestParam`/`@PathVariable`/`request.getParameter` 이름을 해석해 기록)이 있으면
  그 이름을 스니펫에 쓴다. 서비스 시그니처 이름(`orderId`)과 실제 요청 파라미터명
  (`order_id`)이 다른 경우를 바로잡는다. `http_name`이 없으면 기존대로 accessor leaf 이름.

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
