---
name: troubleshoot-failures
description: 테스트 실행 실패 시 Maven 로그를 분석하여 rule-based 진단 힌트를 생성합니다. 32개 진단 카테고리(로그 정규식 31개 + 소스 구성 검사 1개: AUTH, DB, WireMock, FK, 시퀀스 경쟁, 병렬 미활성, 빌드 실패 등)를 자동 매칭하고, 동일 에러 반복 시 BLOCKED 처리합니다.
---

# troubleshoot-failures

테스트 실패 → 에러 분석 → 수정 방향 제시의 자가 치유(Self-Healing) 루프 핵심 스킬입니다.

## 진단 규칙 (32개 카테고리)

로그 정규식 규칙 28개(1~3b 15개 + 4a 형태 4개 + 4b 형태 6개 + 4c 형태 3개)와 소스 구성 검사 1개(`PARALLEL_NOT_ENABLED`)로 구성됩니다. 소스 구성 검사는 로그에 흔적이 남지 않는 무음 실패 유형이라 `--java-file` 로 전달된 테스트 소스와 `junit-platform.properties` 를 직접 읽어 판정합니다.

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
| OVERRIDE_NOT_EFFECTIVE | `DB override may not be effective` / `override not effective` · `one_shot overrides did not take effect` (4a F2·F6a·4c 1회 실행형, 분류 `환경`) | `forms-probe.json` 의 verified·log_tail, 기본 스키마 행 수 변화, inspect-batch overrides 확인 |
| F2_LAUNCH_ENVIRONMENT | `JOB_NOT_PROVIDED`·`NO_SUCH_JOB`·`No job configuration with the name` (4a F2 exit 1 또는 2, 분류 `환경`) | Job 이름·XML 경로가 batch-map `launch.runtime_main` 과 같은지 확인 |
| SUT_STARTUP_FAILED | `SUT startup failed (exit ` (4b 비 Boot 상주, 분류 `환경`) | 마지막 로그 50줄 — 클래스패스·DB 접속·필수 설정·`BBTG_AGENT error=` |
| SUT_READINESS_TIMEOUT | `SUT readiness timeout after ` (4b, 분류 `시한 초과`) | 첨부된 스레드 덤프, readiness.timeout_s·`.bbtg/forms-readiness.json` 선택자 |
| SUT_READY_TOO_CLOSE | `SUT ready too close to fire time` (4b, 분류 `환경`) | readiness.fire_lead_s 증가·기동 속도 확인 |
| AGENT_TARGET_NOT_REGISTERED | `agent target not registered within ` (4b, 분류 `환경`) | site.class/method/line·스케줄러 이름·agent 설정 일치 |
| QUARTZ_NUDGE_UPDATED | `quartz nudge updated N rows` (4b, 분류 `환경`) | SCHED_NAME·JobKey·QRTZ_TRIGGERS 확인 |
| BBTG_AGENT_ERROR | `BBTG_AGENT error=` · `agent neutralization failed: ` · `agent suppress not applied: ` (4b·4c, 분류 `환경`) | agent 설정 읽기·변환 설치(JDK·Quartz 버전) 실패, 실행 중 무력화(suppress·pause)·발화 실패(`result=error:`), 같은 줄 사이트 중복 사유 확인 |
| CLOCK_SHIFT_NOT_EFFECTIVE | `clock shift not effective` (4c F9 시계 이동, 분류 `환경`) | `clock.scope` 가 시각을 읽는 앱 클래스를 덮는지, 탐지 `clock read outside app scope` 확인. 리플렉션·`MethodHandle` 로 조회한 시각은 치환하지 않음. `BBTG_AGENT clock action=shift` 줄·agent 마운트 확인 |
| CLOCK_SHIFT_OUTSIDE_WINDOW | `clock shift fired outside window` (4c, 분류 `시한 초과`) | 폴링 간격(clock.loop_sleep_ms)·`--fire-lead`·관측 창 확인 |
| MIXED_FIRE_PLACEHOLDER_UNITS | `mixed fire placeholder units` (4c, 분류 `환경`) | 한 엔트리 overrides 에 분·초 단위 발화 placeholder 를 섞지 않음 — 한 단위로 맞춰 inspect 재실행 |
| BUILD_FAILED | `build_failed:` (4d Ant 대상·Eclipse javac·테스트 컴파일, 분류 `환경`) | 출력 마지막 40줄, 도구 JDK(`--tool-java-home`)·대상 release(`--java-release`)·classpath 매핑 플래그(`--ant-target`·`--eclipse-var`·`--eclipse-userlib`) 확인 |
| TOOL_JDK_TOO_OLD | `build_unsupported: tool JDK` (4d, 분류 `환경`) | 도구 JDK 17+ 를 `--tool-java-home`(또는 `BBTG_TOOL_JAVA_HOME`)으로 지정 — 앱 빌드 JDK 는 `--build-java-home` |
| BOOT_LOADER_MISMATCH | `Could not find or load main class org.springframework.boot.loader…` (4d, 분류 `환경`) | Boot 2·3 로더 패키지 차이 — Boot 버전 지정(`--boot-major 2`)으로 prepare-test-env 재실행 |

### 4a 형태별 실패 분류 (spec §10.4, REQ-553)

`bucket` 키(`SUT 결함`·`환경`·`시한 초과`)는 형태·빌드 규칙 16개(위 표의 4a 4개 `RESIDENT_EFFECT_NOT_OBSERVED`·`SUT_EXITED_BEFORE_EFFECT`·`OVERRIDE_NOT_EFFECTIVE`·`F2_LAUNCH_ENVIRONMENT`, 4b 6개 `SUT_STARTUP_FAILED`·`SUT_READINESS_TIMEOUT`·`SUT_READY_TOO_CLOSE`·`AGENT_TARGET_NOT_REGISTERED`·`QUARTZ_NUDGE_UPDATED`·`BBTG_AGENT_ERROR`, 4c 3개 `CLOCK_SHIFT_NOT_EFFECTIVE`·`CLOCK_SHIFT_OUTSIDE_WINDOW`·`MIXED_FIRE_PLACEHOLDER_UNITS`, 4d 3개 `BUILD_FAILED`·`TOOL_JDK_TOO_OLD`·`BOOT_LOADER_MISMATCH`)의 결과에만 붙고, 결과 JSON 의 `diagnostic_buckets`(category → bucket)에 모입니다. 나머지 규칙의 결과 모양은 그대로입니다.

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

### 4b 형태별 실패 분류 (spec §11.3, REQ-553)

| 상황 | 분류 | 규칙 |
|---|---|---|
| `SUT startup failed (exit …)`(비 Boot) · `SUT exited before effect`(Boot F7) | 환경 — 마지막 로그 50줄 | `SUT_STARTUP_FAILED` · `SUT_EXITED_BEFORE_EFFECT` |
| `SUT readiness timeout …` | 시한 초과 — 스레드 덤프 첨부 | `SUT_READINESS_TIMEOUT` |
| `agent target not registered …` · `quartz nudge updated N rows …` · `SUT ready too close to fire time` | 환경(주입 실효) | `AGENT_TARGET_NOT_REGISTERED` · `QUARTZ_NUDGE_UPDATED` · `SUT_READY_TOO_CLOSE` |
| `BBTG_AGENT error=` · `agent neutralization failed: <줄>`(런처가 agent 오류 신호 — `BBTG_AGENT quartz … result=error:` 포함 — 를 보고 정지) | 환경 | `BBTG_AGENT_ERROR` |
| `agent suppress not applied: <site id>`(동거 suppress 사이트가 준비 판정까지 `BBTG_AGENT applied` 줄을 내지 않음) | 환경 | `BBTG_AGENT_ERROR` |
| `clock shift not effective: no app-scope time read (scope=…)` · `…: agent shift signal missing` | 환경 | `CLOCK_SHIFT_NOT_EFFECTIVE` |
| `clock shift fired outside window (fireAt=…, observed=…)` | 시한 초과 | `CLOCK_SHIFT_OUTSIDE_WINDOW` |
| `mixed fire placeholder units …` | 환경 | `MIXED_FIRE_PLACEHOLDER_UNITS` |
| `override_unverified: one_shot overrides did not take effect`(1회 실행형 프로브) | 환경 | `OVERRIDE_NOT_EFFECTIVE` |
| `build_failed: test compile failed:` · `build_failed: ant artifact missing: …`(4d Ant·Eclipse) | 환경 | `BUILD_FAILED` |
| `build_unsupported: tool JDK <n> < required <m>` · `… tool JDK javac not found` | 환경 | `TOOL_JDK_TOO_OLD` |
| `Could not find or load main class org.springframework.boot.loader.…`(Boot 버전 불명 → Boot 3 가정) | 환경 | `BOOT_LOADER_MISMATCH` |
| `override not effective: first effect at …` | 환경 | `OVERRIDE_NOT_EFFECTIVE` |
| `override not effective: only <n> of <m> effects within <w>s …`(주기 재정의를 줬는데 창 안 효과가 일부만 — 앱이 주기 키를 덮어씀) | 환경 | `OVERRIDE_NOT_EFFECTIVE` |
| 로그의 Quartz `JobExecutionException`·Executor/Timer 작업 예외 + 업무 단언 실패 | SUT 결함 | (규칙 없음 — 에이전트가 이 표로 판정) |

마지막 행은 정규식 규칙으로 만들지 않습니다. 작업 예외 로그는 실패 시나리오 테스트(`jobFailure_`·`failureStops_`·`timerSiblingStopsOnFailure_`, green이 정상)에서도 나오므로 로그만으로는 결함인지 알 수 없습니다. **에이전트가** 실패한 테스트가 실패 시나리오가 아니고 업무 단언(`assertEquals`·`assertTrue` 의 효과 행·외부 호출 수)이 깨졌는지 확인한 뒤 이 표에 따라 `SUT 결함`으로 분류합니다. agent 부착 시 JVM 이 찍는 CDS 공유 경고 줄(`Sharing is only supported for boot loader classes …`)은 매칭 전에 걸러지므로 진단에 나타나지 않습니다.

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
