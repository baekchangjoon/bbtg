---
name: collect-test-scenarios
description: 컨트롤러 메서드의 내부 분기문(if) 및 예외 던짐(throw), catch re-throw 등 제어 흐름을 추적하여 Happy Path/Invalid Input/Error Path 테스트 시나리오를 식별합니다.
---

# collect-test-scenarios

컨트롤러 메서드의 비즈니스 로직을 AST(tree-sitter)로 정적 분석하여, 어떤 조건에서 성공/실패하는지를 시나리오 배열로 제공합니다.

## 주요 기능

- Invalid Input/Error Path 자동 분류 휴리스틱
- validation_hints (boundary, empty_check, state_value)
- depth=2 Service 레이어 throw 추적
- --auth-flow 인터셉터 분기 병합
- 중복 제거 (dedup)
- Fallback 시나리오
- catch 절 re-throw 추출 (CATCH_RETHROW)
- 같은 클래스 내 private 메서드 재귀 추적
- 에러 코드 컨텍스트 추출 (code="XXXX" 할당)

## 시나리오 분류

| 타입 | 설명 | 추출 방법 |
|------|------|----------|
| Happy Path | 정상 성공 케이스 | `ResponseEntity.ok()`, `setResult("success")` 패턴 |
| Invalid Input | 입력값 검증 실패 | throw 분기 중 isEmpty, length(), isNumber 등 검증 조건 |
| Error Path | 비즈니스 로직 예외 | throw 분기 중 Invalid Input 외 나머지 + catch re-throw |

## 사용법

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/plan-tests/lib/collect-test-scenarios/scripts/collect_scenarios.py \
  --file <Controller파일경로> \
  --method <메서드명> \
  --http-method <GET|POST|PUT|DELETE> \
  [--output <결과경로.json>] \
  [--project-root .] \
  [--depth 1|2] \
  [--auth-flow <auth_flow.json>] \
  [--path <엔드포인트경로>]
```

### 옵션

| 옵션 | 필수 | 기본값 | 설명 |
|------|------|--------|------|
| `--file` | ✅ | — | 컨트롤러 Java 파일 경로 |
| `--method` | ✅ | — | 분석 대상 메서드명 |
| `--http-method` | ✅ | — | HTTP 메서드 (GET, POST, PUT, DELETE 등) |
| `--output` | ❌ | stdout | 결과 JSON 파일 경로 |
| `--project-root` | ❌ | `.` | 프로젝트 루트 (depth=2 Service 탐색 기준) |
| `--depth` | ❌ | `1` | `1`=컨트롤러만, `2`=Service 레이어까지 |
| `--auth-flow` | ❌ | — | auth_flow.json 경로 (인터셉터 분기 병합) |
| `--path` | ❌ | — | 엔드포인트 URL 경로 (인터셉터 URL 매칭용) |

## 출력 형식

```json
{
  "method": "sampleIssue",
  "http_method": "PUT",
  "depth": 1,
  "summary": { "total": 20, "ntc_count": 1, "case_count": 5, "atc_count": 14 },
  "scenarios": [
    {
      "type": "Happy Path",
      "description": "쿠폰 발행 성공",
      "expected_status": 200,
      "source": "setter_pattern"
    },
    {
      "type": "Invalid Input",
      "description": "ApiException (code=3002)",
      "expected_status": 200,
      "exception_type": "ApiException",
      "error_code": "3002",
      "error_category": "API.ERROR",
      "condition": "StringUtils.isEmpty(issue_no) || issue_no.length() != 20 || ...",
      "validation_hints": [
        {"field": "issue_no", "operator": "!=", "value": "20", "hint": "boundary"},
        {"field": "issue_no", "hint": "empty_check"}
      ]
    },
    {
      "type": "Error Path",
      "description": "catch(Exception) → DbException (code=5002)",
      "expected_status": 500,
      "exception_type": "DbException",
      "source": "catch_rethrow",
      "caught_exception": "Exception",
      "error_code": "5002",
      "error_category": "DB.ERROR"
    }
  ]
}
```

### source 필드 값

| source | 설명 |
|--------|------|
| `controller` | 컨트롤러 메서드의 if-throw 분기 |
| `catch_rethrow` | catch 블록 안의 re-throw (유저 원본 로직) |
| `service:ClassName.method` | depth=2에서 추적된 Service 레이어 분기 |
| `interceptor` | --auth-flow로 병합된 인터셉터 분기 |
| `setter_pattern` / `ResponseEntity` / `fallback` | Happy Path 추출 출처 |

### validation_hints 타입

| hint | 설명 | 예시 |
|------|------|------|
| `empty_check` | 빈값/null 검증 | `isEmpty(x)` |
| `boundary` | 경계값 검증 | `x.length() != 20` |
| `state_value` | 상태값 비교 | `"00".equals(status)` |

## 중복 제거

- if 분기: `(error_code, exception_type, condition_text)` 기준
- catch 분기: `(error_code, exception_type, "catch")` 기준
- Service 레이어: 컨트롤러와 `(exception_type, status, error_code)` 중복 시 컨트롤러 우선

## Limitations

- `@ControllerAdvice` 전역 ExceptionHandler의 HTTP 상태 매핑은 미추적
- depth=2는 `@Autowired` 필드의 직접 메서드 호출만 추적
- Invalid Input/Error Path 분류는 조건문 텍스트 기반 휴리스틱
