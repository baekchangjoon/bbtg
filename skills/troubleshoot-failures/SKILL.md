---
name: troubleshoot-failures
description: 테스트 실행 실패 시 Maven 로그를 분석하여 rule-based 진단 힌트를 생성합니다. 16개 진단 카테고리(로그 정규식 15개 + 소스 구성 검사 1개: AUTH, DB, WireMock, FK, 시퀀스 경쟁, 병렬 미활성 등)를 자동 매칭하고, 동일 에러 반복 시 BLOCKED 처리합니다.
---

# troubleshoot-failures

테스트 실패 → 에러 분석 → 수정 방향 제시의 자가 치유(Self-Healing) 루프 핵심 스킬입니다.

## 진단 규칙 (16개 카테고리)

로그 정규식 규칙 15개와 소스 구성 검사 1개(`PARALLEL_NOT_ENABLED`)로 구성됩니다. 소스 구성 검사는 로그에 흔적이 남지 않는 무음 실패 유형이라 `--java-file` 로 전달된 테스트 소스와 `junit-platform.properties` 를 직접 읽어 판정합니다.

| 카테고리 | 매칭 패턴 | 진단 방향 |
|---------|----------|----------|
| AUTH | 401, Unauthorized, AuthException | 인증 헤더/DB 인증 데이터 확인 |
| URL_PARAM | 400, Bad Request, segment | URL 세그먼트/path param 확인 |
| DB_CONNECTION | Connection refused | DB 서버 기동/JDBC URL 확인 |
| MISSING_TABLE | Table doesn't exist | DDL 스키마 적용 확인 |
| DB_AUTH | Access denied | DB 자격증명 확인 |
| IMPORT_MISSING | cannot find symbol | import/의존성 확인 |
| STATUS_MISMATCH | expected 200 but was 4xx | 요청 스펙/setup 데이터 확인 |
| TIMEOUT | timed out | 서버 기동/WireMock 확인 |
| JSON_MAPPING | JsonMappingException | JSON 필드명/타입 확인 |
| BUSINESS_ERROR | error_code, result_cd | 비즈니스 전제 조건 확인 |
| WIREMOCK_CONNECTION | Connection refused 9090 | WireMock 서버 기동 확인 |
| WIREMOCK_MAPPING | No response could be served | WireMock 매핑 URL 확인 |
| DUPLICATE_KEY | Duplicate entry | PK/UNIQUE 충돌 확인 |
| FK_VIOLATION | foreign key constraint | INSERT/DELETE 순서 확인 |
| SEQUENCE_LAZY_INIT_RACE | 키 이름에 `SEQUENCE`/`SEQ_`/`_SEQ` 가 포함된 PRIMARY 중복 (`for key 'TB_SEQUENCES.PRIMARY'`, `'SEQ_MASTER.PRIMARY'`), 값이 `SEQ_*` 인 PRIMARY 중복 (`Duplicate entry 'SEQ_ORDER_NO' for key 'PRIMARY'`), `FUN_NEXT_SEQ_VAL` | 시퀀스 행 lazy 생성 경쟁 → 해당 `SEQ_*` 행을 init-db에 사전 시드 |
| PARALLEL_NOT_ENABLED | (소스 구성 검사) `--java-file` 에 `@Execution(CONCURRENT)` 존재 + `src/test/resources/junit-platform.properties` 부재 또는 `junit.jupiter.execution.parallel.enabled=true` 없음 | 병렬 미활성 → `junit-platform.properties`에 `parallel.enabled=true` 추가. properties 위치가 관례와 다르면 `--junit-properties` 로 지정 |

## 사용법

```bash
# Maven 로그 파일 지정
python3 "$CLAUDE_PLUGIN_ROOT"/skills/troubleshoot-failures/cli.py \
  --maven-log target/surefire-reports/test-output.log \
  --java-file src/test/java/.../Test.java \
  --sql-file src/test/resources/sql/setup.sql \
  --wiremock-dir src/test/resources/wiremock

# stdin으로 Maven 출력 전달
mvn test -Dtest="XxxTest" 2>&1 | python3 "$CLAUDE_PLUGIN_ROOT"/skills/troubleshoot-failures/cli.py \
  --java-file src/test/java/.../Test.java

# 산출물 저장
python3 "$CLAUDE_PLUGIN_ROOT"/skills/troubleshoot-failures/cli.py \
  --maven-log test-output.log \
  --save-artifact .bbtg/artifacts/diagnosis/result.json

# 병렬 설정 검사(PARALLEL_NOT_ENABLED)는 --java-file 경로에서 src/test/resources/junit-platform.properties 를
# 자동 유추한다. 관례와 다른 위치면 명시한다:
python3 "$CLAUDE_PLUGIN_ROOT"/skills/troubleshoot-failures/cli.py \
  --maven-log test-output.log \
  --java-file src/test/java/.../Test.java \
  --junit-properties config/junit-platform.properties
```

## Exit Code

| Code | 의미 | 후속 동작 |
|------|------|----------|
| 0 | 테스트 성공 (소스 구성 결함 없음) | 루프 종료 |
| 1 | 입력 오류 | 에러 처리 |
| 3 | 진단 완료, 수정 필요. 테스트가 통과했더라도 `PARALLEL_NOT_ENABLED` 같은 소스 구성 결함이 있으면 `status: SUCCESS` + `diagnostics` 와 함께 3 을 반환한다 | 에이전트 재시도 |
| 4 | BLOCKED (동일 에러 반복) | 수동 개입 요청 |

## 동일 에러 반복 감지

`.bbtg/artifacts/.last_error_hash`에 직전 에러 로그의 MD5 해시를 저장합니다.
동일 해시가 연속 발생하면 BLOCKED(exit 4)로 처리하여 무한 루프를 방지합니다.
