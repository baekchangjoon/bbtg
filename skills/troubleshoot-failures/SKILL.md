---
name: troubleshoot-failures
description: 테스트 실행 실패 시 Maven 로그를 분석하여 rule-based 진단 힌트를 생성합니다. 26개 진단 카테고리(로그 정규식 25개 + 소스 구성 검사 1개: AUTH, DB, WireMock, FK, 시퀀스 경쟁, 병렬 미활성 등)를 자동 매칭하고, 동일 에러 반복 시 BLOCKED 처리합니다.
---

# troubleshoot-failures

테스트 실패 → 에러 분석 → 수정 방향 제시의 자가 치유(Self-Healing) 루프 핵심 스킬입니다.

## 진단 규칙 (26개 카테고리)

로그 정규식 규칙 19개와 소스 구성 검사 1개(`PARALLEL_NOT_ENABLED`)로 구성됩니다. 소스 구성 검사는 로그에 흔적이 남지 않는 무음 실패 유형이라 `--java-file` 로 전달된 테스트 소스와 `junit-platform.properties` 를 직접 읽어 판정합니다.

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
| RESIDENT_EFFECT_NOT_OBSERVED | `resident effect not observed within` (4a F6a, 분류 `시한 초과`) | 효과 조건을 만족하는 setup 행·테스트 스키마 DDL·주기/관측 창 확인 |
| SUT_EXITED_BEFORE_EFFECT | `SUT exited before effect` (4a F6a, 분류 `환경`) | 메시지의 마지막 로그 50줄 확인 — DB 접속·필수 프로퍼티·Ready 리스너 예외 |
| OVERRIDE_NOT_EFFECTIVE | `DB override may not be effective` / `override not effective` (4a F2·F6a, 분류 `환경`) | `forms-probe.json` 의 verified·log_tail, 기본 스키마 행 수 변화, inspect-batch overrides 확인 |
| F2_LAUNCH_ENVIRONMENT | `JOB_NOT_PROVIDED`·`NO_SUCH_JOB`·`No job configuration with the name` (4a F2 exit 1 또는 2, 분류 `환경`) | Job 이름·XML 경로가 batch-map `launch.runtime_main` 과 같은지 확인 |
| SUT_STARTUP_FAILED | `SUT startup failed (exit ` (4b 비 Boot 상주, 분류 `환경`) | 마지막 로그 50줄 — 클래스패스·DB 접속·필수 설정·`BBTG_AGENT error=` |
| SUT_READINESS_TIMEOUT | `SUT readiness timeout after ` (4b, 분류 `시한 초과`) | 첨부된 스레드 덤프, readiness.timeout_s·`.bbtg/forms-readiness.json` 선택자 |
| SUT_READY_TOO_CLOSE | `SUT ready too close to fire time` (4b, 분류 `환경`) | readiness.fire_lead_s 증가·기동 속도 확인 |
| AGENT_TARGET_NOT_REGISTERED | `agent target not registered within ` (4b, 분류 `환경`) | site.class/method/line·스케줄러 이름·agent 설정 일치 |
| QUARTZ_NUDGE_UPDATED | `quartz nudge updated N rows` (4b, 분류 `환경`) | SCHED_NAME·JobKey·QRTZ_TRIGGERS 확인 |
| BBTG_AGENT_ERROR | `BBTG_AGENT error=` (4b, 분류 `환경`) | agent 설정 읽기·변환 설치(JDK 버전) 실패 사유 확인 |

### 4a 형태별 실패 분류 (spec §10.4, REQ-553)

`bucket` 키는 4a 형태 규칙(위 표의 4개)만 결과에 붙습니다. 나머지 규칙의 결과 모양은 그대로입니다.

| 상황 | 분류 |
|---|---|
| F2 exit 1 + 상관 행 있음 + `STATUS=FAILED` | SUT 결함 (1차와 같음) |
| F2 exit 1 + 상관 행 없음 | 환경 (컨텍스트 로드·설정 주입·DB 접속) — `forms-probe.json` 확인 |
| F2 exit 1 또는 2 + 미등록 Job 로그 | 환경 (Job 이름·XML 경로 — 5.1 은 미등록 Job 에도 exit 1 을 줄 수 있어 로그로 판정) |
| F2 시한 초과 | 시한 초과 (`TIMEOUT`) |
| F6a `resident effect not observed` | 시한 초과 |
| F6a `SUT exited before effect` | 환경 |
| F6a `override not effective` | 환경 |

exit 1 의 상관 행 유무는 로그만으로는 알 수 없어 정규식 규칙이 아니라 이 표로 판정합니다.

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
