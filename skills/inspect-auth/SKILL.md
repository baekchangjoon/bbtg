---
name: inspect-auth
description: 대상 API의 인증/인가 흐름(HandlerInterceptor, Filter, SecurityFilterChain)을 정적 분석하여, 테스트에 필요한 인증 헤더, throw 분기, 인증 타입, 상태값 비교를 추출합니다. 프로젝트 특화 로직은 인터셉터 소스 원문을 포함하여 LLM에게 위임합니다.
---

# inspect-auth

인터셉터/필터 체인을 분석하여 블랙박스 테스트가 인증을 통과하기 위해 필요한 정보를 추출합니다.

## 설계 원칙: 범용 추출 + LLM 위임

### 스킬이 직접 추출 (범용, tree-sitter + regex)
- 인터셉터/필터 클래스 탐색 (`HandlerInterceptor`, `Filter`, `OncePerRequestFilter`, `SecurityFilterChain`)
- `WebMvcConfigurer.addInterceptors()` URL 패턴 매핑
- `request.getHeader("...")` 기반 필수 HTTP 헤더 추출
- `throw new XxxException(...)` 분기에서 에러 코드/HTTP 상태 추출 (변수 역추적 포함)
- 인증 타입 추론 (헤더명 패턴 기반)
- `.equals("값")` 상태값 비교 추출 + DDL 주석 교차 검증

### LLM에게 위임 (프로젝트 특화)
`interceptor_sources` 필드에 소스 원문을 포함하여 LLM이 분석:
- URL 세그먼트 검증 규칙
- DB 인증 조회 패턴
- 인증 통과 조건
- 테스트 데이터 INSERT에 필요한 테이블과 필수 컬럼

## 사용법

```bash
# stdout JSON 출력 (기본)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-auth/cli.py \
  --src-root src/main/java \
  --endpoint "/api/issue/{issue_no}/{phone}/**"

# DDL 교차 검증 포함
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-auth/cli.py \
  --src-root src/main/java \
  --ddl-path db/00-init-schema.sql

# 산출물 파일 저장 (선택)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-auth/cli.py \
  --src-root src/main/java \
  --save-artifact .bbtg/artifacts/inspect-auth/result.json
```

산출물 저장 규칙 — 저장은 **한 곳**에만 한다:

- `--save-artifact <path>` 지정 시: 그 경로에만 저장한다.
- 미지정 + `--endpoint` 지정 시: 기본 네이밍 `.bbtg/artifacts/inspect-auth/<endpoint_slug>.json`
  으로 자동 저장한다.
- 둘 다 미지정 시: stdout JSON 출력만 한다.

## 출력 스키마

```json
{
  "auth_type": "custom_header | jwt_or_bearer | none | unknown",
  "interceptors": [{"class_name": "...", "class_type": "HandlerInterceptor", "file": "...", "headers_extracted": 3, "throw_branches": 13, "state_value_checks": 2}],
  "registrations": [{"config_file": "...", "url_patterns": ["/api/**"], "interceptor_refs": ["interceptorDemo"]}],
  "required_headers": [{"name": "Api-Id", "required": true}],
  "throw_branches": [{"exception_type": "AuthException", "http_status": 401, "error_code": "4014", "error_category": "AUTH.ERROR", "line": 97}],
  "state_value_checks": [{"variable": "status", "expected_value": "P", "comparison_method": "equals", "ddl_match": "matched"}],
  "interceptor_sources": [{"class_name": "...", "file": "...", "source": "// 소스 원문"}],
  "auth_db_dependencies": [
    {
      "interceptor_class": "InterceptorDemo",
      "service_type": "OpenApiService",
      "service_method": "getOpenApiAuth",
      "caller_method": "preHandle",
      "tables": ["API_CREDENTIAL", "PARTNER"],
      "columns": ["SERVICE_LIFE", "KEY_TYPE", "USE_YN", "CP_ID"],
      "resolution": "resolved"
    }
  ],
  "ddl_missing_tables": [{"table": "FAIL_USERS", "referenced_by": "..."}],
  "ddl_missing_columns": [{"table": "API_CREDENTIAL", "column": "SERVICE_LIFE", "referenced_by": "..."}],
  "llm_analysis_required": true,
  "llm_analysis_hints": ["URL_SEGMENT_VALIDATION", "DB_AUTH_QUERY_PATTERN"]
}
```

### auth_db_dependencies (인터셉터/필터 DB 의존성)

인터셉터/필터가 DI로 주입받은 Service/DAO를 통해 호출하는 DB 쿼리의 테이블/컬럼을 추출합니다.
이 정보는 테스트용 DDL(스키마)에 누락된 테이블/컬럼이 없는지 검증하는 데 사용됩니다.

- `resolution` 값:
  - `resolved`: Service → Mapper/Repository → SQL 경로를 성공적으로 추적하여 테이블/컬럼 추출 완료
  - `service_file_not_found`: Service 소스 파일을 찾지 못함
  - `service_parse_failed`: Service 소스 파싱 실패
  - `method_not_found`: Service에서 해당 메서드를 찾지 못함
  - `no_sql_found`: Mapper/Repository는 찾았으나 SQL 정의를 찾지 못함

### ddl_missing_tables / ddl_missing_columns (DDL 교차 검증)

`auth_db_dependencies`에서 추출한 테이블/컬럼이 DDL에 실제 존재하는지 교차 검증합니다.
DDL은 `--ddl-path` 옵션이 우선하며, 옵션이 없으면 프로젝트 루트 기준 표준 경로
(`.bbtg/references/*.sql`, `docker/init-db/*.sql`, `db/*.sql`)에서 자동 탐색합니다.
`CREATE TABLE \`NAME\``처럼 백틱/따옴표로 감싼 테이블명도 인식합니다.
누락된 항목이 있으면 DDL 보강이 필요하다는 경고를 출력합니다.

이 검증이 없으면 인터셉터가 호출하는 인증 쿼리가 런타임에 실패하여 모든 테스트가 인증 단계에서 차단될 수 있습니다.
```
