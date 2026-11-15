"""
troubleshoot-failures: 테스트 실행 실패 시 에러 로그를 분석하여
구조화된 진단 결과를 생성합니다.

girihan 원본과의 차이:
  - shared.file_utils 의존 제거 → stdlib만 사용
  - Jinja2 의존 제거 → string formatting 사용
  - 입력: TestResult.json 대신 Maven 출력 직접 수용 (--maven-log 또는 stdin)
  - Docker/Testcontainers 힌트 → 실서버/JaCoCo 힌트로 교체
  - 출력: stdout JSON (기본) + --save-artifact 옵션
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common_lib import build_cli, forms  # noqa: E402  (4d R-12·P-11: --layout 은 build_cli 하나)


# ---------------------------------------------------------------------------
# Rule-based 진단 규칙 테이블
# 실서버 + JaCoCo + WireMock 환경에 맞게 조정
# ---------------------------------------------------------------------------
DIAGNOSTIC_RULES = [
    # ── 4d 빌드·도구 JDK·Boot 로더 (spec §8.2·§15, REQ-553) — 실행기 사전 검사·junit_runner 가 내는 접두라 다른 규칙보다 먼저 본다 ──
    {
        "pattern": r"build_failed:",
        "category": "BUILD_FAILED",
        "bucket": "환경",
        "hint": ("빌드·컴파일 실패(Ant 대상·Eclipse javac·테스트 컴파일). 출력 마지막 40줄을 보고, 도구 JDK(--tool-java-home)·대상 release(--java-release)·"
                 "classpath 매핑 플래그를 확인하세요:\n"
                 "1. `build_failed: test compile failed:` — bbtg-test/java 의 생성 테스트가 대상 release 문법(Java 8 이면 var·record·텍스트 블록 금지)을 지키는지, "
                 "앱 classes·lib 이 classpath 에 있는지\n"
                 "2. `build_failed: ant artifact missing:` — Ant 대상이 실제로 jar/클래스 디렉터리를 만들었는지(--ant-target)\n"
                 "3. Eclipse — --eclipse-var·--eclipse-userlib·--eclipse-workspace 매핑과 Eclipse classpath 파일의 lib 경로"),
    },
    {
        "pattern": r"build_unsupported: tool JDK",
        "category": "TOOL_JDK_TOO_OLD",
        "bucket": "환경",
        "hint": ("bbtg 가 쓰는 도구 JDK(javac·Console Launcher)가 17 미만이거나 대상 release 보다 낮거나 javac 가 없습니다. "
                 "JDK 17+ 홈을 --tool-java-home(또는 BBTG_TOOL_JAVA_HOME)으로 지정하세요. 앱 빌드 JDK(Ant 대상 실행)는 --build-java-home 으로 따로 둡니다."),
    },
    {
        "pattern": r"Could not find or load main class org\.springframework\.boot\.loader",
        "category": "BOOT_LOADER_MISMATCH",
        "bucket": "환경",
        "hint": ("Boot 로더 클래스를 찾지 못했습니다 — Boot 2(org.springframework.boot.loader.JarLauncher)와 Boot 3.2+(…loader.launch.JarLauncher)의 "
                 "로더 패키지가 다릅니다. Boot 버전을 정적으로 확정하지 못해 Boot 3 로 가정했을 수 있습니다(경고 boot_version_unknown). "
                 "Boot 버전 지정(--boot-major 2)으로 prepare-test-env 를 다시 돌리세요."),
    },
    {
        "pattern": r"resident effect not observed within",
        "category": "RESIDENT_EFFECT_NOT_OBSERVED",
        "bucket": "시한 초과",
        "hint": ("상주형(F6a) 루프의 효과가 관측 창 안에 보이지 않았습니다. 다음을 확인하세요:\n"
                 "1. setup 이 효과 조건을 만족하지 않는 상태로 대상 행을 넣었는지 (UPDATE 대상이면 대상 행이 있어야 한다)\n"
                 "2. 루프가 쓰는 테이블이 테스트 스키마 DDL(test.schema.ddl)에 있는지\n"
                 "3. 주기가 창보다 길면 주기 키를 줄이는 periodShrink 케이스를 쓰거나 observe.window_s 를 늘린다"),
    },
    {
        "pattern": r"SUT exited before effect",
        "category": "SUT_EXITED_BEFORE_EFFECT",
        "bucket": "환경",
        "hint": ("상주형 SUT 가 효과를 내기 전에 종료됐습니다 — 메시지의 마지막 로그 50줄을 보세요. DB 접속(테스트 스키마 URL·자격),\n"
                 "필수 프로퍼티 누락, Ready 리스너 예외가 흔한 원인입니다."),
    },
    {
        "pattern": r"SUT startup failed \(exit ",
        "category": "SUT_STARTUP_FAILED",
        "bucket": "환경",
        "hint": ("비 Boot 상주 SUT 가 기동 중 종료됐습니다(spec §11.3) — 메시지의 마지막 로그 50줄을 보세요. 클래스패스·main 클래스,\n"
                 "DB 접속(테스트 스키마 URL·자격), 필수 설정, `BBTG_AGENT error=` 줄(agent 설치 실패, JDK 버전)을 확인하세요."),
    },
    {
        "pattern": r"SUT readiness timeout after ",
        "category": "SUT_READINESS_TIMEOUT",
        "bucket": "시한 초과",
        "hint": ("준비 신호(readiness)가 시한 안에 오지 않았습니다 — 메시지에 첨부된 스레드 덤프로 기동이 어디서 멈췄는지 보세요.\n"
                 "느린 앱이면 batch-map readiness.timeout_s 와 .bbtg/forms-readiness.json 의 선택자를 확인하세요."),
    },
    {
        "pattern": r"SUT ready too close to fire time",
        "category": "SUT_READY_TOO_CLOSE",
        "bucket": "환경",
        "hint": ("SUT 준비가 재정의 발화 시각 직전에 끝나 1회 발화를 놓칠 수 있어 중단했습니다 — 느린 기동입니다.\n"
                 "readiness.fire_lead_s 를 늘리거나 기동 속도(JIT·CDS·DB 접속)를 확인하세요."),
    },
    {
        "pattern": r"agent target not registered within ",
        "category": "AGENT_TARGET_NOT_REGISTERED",
        "bucket": "환경",
        "hint": ("agent 가 대상 사이트를 등록하지 못했습니다(주입 실효 실패). batch-map site.class/method/line 이 소스와 같은지(여러 줄 체인 호출 줄 번호),\n"
                 "스케줄러 이름·대상 API 가 agent 설정과 일치하는지, `BBTG_AGENT` 로그 줄을 확인하세요."),
    },
    {
        "pattern": r"quartz nudge updated \d+ rows?",
        "category": "QUARTZ_NUDGE_UPDATED",
        "bucket": "환경",
        "hint": ("Quartz 트리거 당기기(nudge)가 기대한 행 수를 갱신하지 못했습니다(주입 실효 실패). SCHED_NAME·JobKey 가 batch-map 과 같은지,\n"
                 "QRTZ_TRIGGERS 가 테스트 스키마에 있는지, 같은 JobKey 를 가진 다른 스케줄러가 없는지 확인하세요."),
    },
    {
        "pattern": r"BBTG_AGENT error=|agent neutralization failed: |agent suppress not applied: ",
        "category": "BBTG_AGENT_ERROR",
        "bucket": "환경",
        "hint": ("agent 가 fail closed 로 JVM 기동을 실패시켰거나(`BBTG_AGENT error=<사유>`), 실행 중 무력화(suppress·pause)·발화에 실패해 런처가 테스트를\n"
                 "실패시켰습니다(`agent neutralization failed: <줄>` — `BBTG_AGENT quartz … result=error:` 포함). 사유 문구를 보세요: 설정 파일 읽기 실패,\n"
                 "변환 설치 실패(JDK·Quartz 버전), 같은 줄의 사이트 중복, agent jar 경로. 테스트 소스는 agent 설정을 직접 건드리지 않습니다(R-F4)."),
    },
    {
        "pattern": r"clock shift not effective",
        "category": "CLOCK_SHIFT_NOT_EFFECTIVE",
        "bucket": "환경",
        "hint": ("시계 이동(F9 clock.hardcoded)이 앱에 적용되지 않았습니다(4c). 메시지 뒤 사유를 보세요: `no app-scope time read (scope=<..>)` 는\n"
                 "앱 범위 클래스가 시각을 읽지 않았다는 뜻이고, `agent shift signal missing` 은 준비 시한 안에 `BBTG_AGENT clock action=shift` 줄이 없다는 뜻입니다.\n"
                 "1. batch-map agent.clock.scope(clock.scope)가 시각을 읽는 앱 클래스 패키지를 덮는지, inspect-batch 의 탐지 사유 `clock read outside app scope` 가 있는지 확인\n"
                 "2. 리플렉션·`MethodHandle` 로 조회한 시각 읽기는 치환하지 않습니다 — 그 경로면 이동이 보이지 않습니다\n"
                 "3. agent jar·cfg 마운트와 `BBTG_AGENT error=` 줄(JDK 버전, 변환 설치 실패)을 확인. 테스트 소스는 clock 설정을 직접 건드리지 않습니다(R-F4)"),
    },
    {
        "pattern": r"clock shift fired outside window",
        "category": "CLOCK_SHIFT_OUTSIDE_WINDOW",
        "bucket": "시한 초과",
        "hint": ("시계 이동 뒤 효과가 기대 창(fireAt 기준) 밖에서 관측됐습니다(4c, `fireAt=<..>, observed=<..>`). 앱의 폴링 간격이 길면 발화가 늦게 보입니다:\n"
                 "1. 폴링 간격(clock.loop_sleep_ms)이 비교 창보다 충분히 짧은지 확인\n"
                 "2. `--fire-lead`(readiness.fire_lead_s)를 늘려 발화를 준비 완료 뒤로 밀고, 관측 창(observe.window_s)이 폴링 간격을 덮는지 확인\n"
                 "3. 호스트 부하로 기동이 느리면 observed 가 fireAt 보다 훨씬 늦을 수 있습니다 — 재실행 전 부하를 확인"),
    },
    {
        "pattern": r"mixed fire placeholder units",
        "category": "MIXED_FIRE_PLACEHOLDER_UNITS",
        "bucket": "환경",
        "hint": ("한 엔트리의 overrides 가 분 단위(`${FIRE_CRON…}`)와 초 단위(`${FIRE_TIME}` 의 초 granularity) 발화 placeholder 를 섞어 썼습니다(4c).\n"
                 "한 엔트리에는 같은 단위만 쓰세요 — inspect-batch 의 overrides 와 entry clock.granularity 를 확인하고 한 단위로 맞춰 다시 inspect 하세요."),
    },
    {
        "pattern": r"DB override may not be effective|override not effective|one_shot overrides did not take effect",
        "category": "OVERRIDE_NOT_EFFECTIVE",
        "bucket": "환경",
        "hint": ("설정 주입이 SUT 에 먹지 않았을 수 있습니다. F2 는 .bbtg/artifacts/test-env/forms-probe.json 의 verified·log_tail 을,\n"
                 "F6a 는 기본 스키마 행 수 변화(효과가 원래 DB 로 감)를 확인하고 inspect-batch 의 overrides 를 다시 보세요."),
    },
    {
        "pattern": r"(?:%s|NO_SUCH_JOB|No job configuration with the name|Cannot load job)" % forms.signal("F2", "exit_not_provided"),
        "category": "F2_LAUNCH_ENVIRONMENT",
        "bucket": "환경",
        "hint": forms.signal("F2", "launcher_simple") + " exit 1 또는 2 — Job 이름이나 XML 경로가 batch-map launch.runtime_main 과 다릅니다 (Spring Batch 5.1 은 미등록 Job 에도 exit 1 을 줄 수 있어 종료 코드가 아니라 로그로 판정합니다).",
    },
    {
        "pattern": r"(?:401|Unauthorized|AUTH\.ERROR|AuthException|authentication.*fail)",
        "category": "AUTH",
        "hint": (
            "인증 실패(401)가 발생했습니다. 다음을 확인하세요:\n"
            "1. 요청 헤더에 인증 키가 올바르게 설정되어 있는지 (inspect-auth 출력의 required_headers 참조)\n"
            "2. setup SQL에 인증 테이블 데이터가 삽입되어 있는지\n"
            "3. 인증 키 값이 DB 데이터와 일치하는지 (대소문자, 공백 주의)"
        ),
    },
    {
        "pattern": r"(?:400|Bad Request|1015|segment|URL.*length|path.*param|Missing.*parameter)",
        "category": "URL_PARAM",
        "hint": (
            "URL 경로 또는 파라미터 오류(400)가 발생했습니다. 다음을 확인하세요:\n"
            "1. URL 경로 세그먼트 개수가 인터셉터의 length 검증 규칙과 일치하는지\n"
            "2. Path variable에 '/' 문자가 포함되지 않았는지 (Base64 인코딩 값 주의)\n"
            "3. REST-assured에서 path param 방식을 사용하고 있는지\n"
            "4. 불필요한 추가 경로 세그먼트를 붙이지 않았는지"
        ),
    },
    {
        "pattern": r"(?:Connection refused|Cannot connect|CannotGetJdbcConnection|Communications link failure)",
        "category": "DB_CONNECTION",
        "hint": (
            "DB 연결 실패가 발생했습니다. 다음을 확인하세요:\n"
            "1. 대상 DB 서버가 정상 기동되었는지\n"
            "2. test.db.url 시스템 프로퍼티의 호스트/포트가 정확한지\n"
            "3. 방화벽/네트워크 설정이 JDBC 연결을 허용하는지\n"
            "4. MariaDB/MySQL 서비스가 실행 중인지 확인"
        ),
    },
    {
        "pattern": r"(?:Table.*doesn.t exist|Table.*not found|relation.*does not exist|Unknown table)",
        "category": "MISSING_TABLE",
        "hint": (
            "테이블이 존재하지 않습니다. 다음을 확인하세요:\n"
            "1. setup SQL에 해당 테이블이 참조되는 경우, 테이블명이 정확한지\n"
            "2. DDL 스키마가 대상 DB에 적용되어 있는지\n"
            "3. 테이블명의 대소문자가 DB 설정과 일치하는지"
        ),
    },
    {
        "pattern": r"(?:Access denied for user|password authentication failed|Login failed)",
        "category": "DB_AUTH",
        "hint": (
            "DB 인증 실패가 발생했습니다. 다음을 확인하세요:\n"
            "1. test.db.user / test.db.password 시스템 프로퍼티가 올바른지\n"
            "2. 해당 DB 사용자에게 대상 스키마 접근 권한이 있는지\n"
            "3. JDBC URL의 데이터베이스명이 정확한지"
        ),
    },
    {
        "pattern": r"(?:cannot find symbol|package .* does not exist|cannot resolve symbol)",
        "category": "IMPORT_MISSING",
        "hint": (
            "컴파일 에러 — import 누락 또는 의존성 문제입니다. 다음을 확인하세요:\n"
            "1. 사용된 클래스의 import 문이 빠져있지 않은지\n"
            "2. pom.xml에 필요한 의존성(rest-assured, wiremock, junit 등)이 선언되어 있는지\n"
            "3. 클래스명/패키지명의 오타가 없는지\n"
            "4. 내부 프로젝트 클래스를 import하고 있지 않은지 (블랙박스 테스트 원칙 위반)"
        ),
    },
    {
        "pattern": r"(?:expected.*(?:200|201|204).*(?:got|but was|actual).*(?:4\d{2}|5\d{2})|status.*(?:4\d{2}|5\d{2}).*expected.*(?:200|201|204))",
        "category": "STATUS_MISMATCH",
        "hint": (
            "HTTP 상태 코드 Assertion 실패입니다. 다음을 확인하세요:\n"
            "1. 요청 헤더/바디가 API 스펙과 일치하는지\n"
            "2. setup SQL 데이터가 비즈니스 로직의 전제 조건을 충족하는지\n"
            "3. 대상 서버 로그에서 실제 에러 원인을 확인하세요\n"
            "4. WireMock 스텁이 올바른 응답을 반환하는지 확인"
        ),
    },
    {
        "pattern": r"(?:timed? ?out|TimeoutException|deadline exceeded|Read timed out)",
        "category": "TIMEOUT",
        "hint": (
            "타임아웃이 발생했습니다. 다음을 확인하세요:\n"
            "1. 대상 서버가 정상 기동되어 응답 가능한 상태인지\n"
            "2. test.server.url 시스템 프로퍼티가 올바른지\n"
            "3. WireMock 스텁 서버가 기동되어 있는지 (외부 연동 타임아웃 가능)\n"
            "4. DB 쿼리 지연으로 인한 서버 응답 지연이 아닌지"
        ),
    },
    {
        "pattern": r"(?:JsonParseException|JsonMappingException|Unrecognized field|Cannot deserialize)",
        "category": "JSON_MAPPING",
        "hint": (
            "JSON 직렬화/역직렬화 에러입니다. 다음을 확인하세요:\n"
            "1. 요청 바디의 JSON 필드명이 API 스펙과 일치하는지\n"
            "2. 응답 JSON의 필드 타입이 assertion과 일치하는지\n"
            "3. 날짜/숫자 포맷이 올바른지"
        ),
    },
    {
        "pattern": r"(?:error[_\s]?code|result_cd|errCd)\s*[:=]\s*['\"]?(\w+)",
        "category": "BUSINESS_ERROR",
        "hint": (
            "앱 내부에서 비즈니스 에러 코드가 반환되었습니다. 다음을 확인하세요:\n"
            "1. setup SQL 데이터가 비즈니스 로직의 전제 조건(상태값, 유효기간 등)을 충족하는지\n"
            "2. collect-test-scenarios 출력의 Error Path/Invalid Input 시나리오와 대조하세요\n"
            "3. collect-key-params 출력의 RED 파라미터 조건을 확인하세요"
        ),
    },
    {
        "pattern": r"(?:Connection refused.*wiremock|Connection refused.*9090|ConnectException.*9090)",
        "category": "WIREMOCK_CONNECTION",
        "hint": (
            "WireMock 스텁 서버 연결 실패입니다. 다음을 확인하세요:\n"
            "1. @BeforeAll에서 WireMockServer가 정상 start()되었는지\n"
            "2. WireMock 포트(기본 9090)가 다른 프로세스와 충돌하지 않는지\n"
            "3. 대상 서버의 외부 API URL이 WireMock 주소(localhost:9090)를 가리키도록 설정되었는지"
        ),
    },
    {
        "pattern": r"(?:No response could be served|Request was not matched|wiremock.*404|/__admin.*not found)",
        "category": "WIREMOCK_MAPPING",
        "hint": (
            "WireMock 매핑 불일치입니다. 다음을 확인하세요:\n"
            "1. wiremock/*.json 매핑 파일이 loadWireMockStub()으로 로딩되었는지\n"
            "2. 매핑 파일의 urlPath가 실제 외부 API 요청 URL과 일치하는지\n"
            "3. HTTP 메서드(GET/POST)가 매핑과 일치하는지\n"
            "4. Content-Type 헤더 매칭 조건이 너무 엄격하지 않은지"
        ),
    },
    {
        # 시퀀스 행을 첫 사용 시점에 lazy 생성하는 프로젝트에서, 병렬 테스트가 같은 SEQ_* 행을
        # 동시에 INSERT 하면 시퀀스 테이블 PK 중복이 난다. 일반 DUPLICATE_KEY 보다 먼저 판정한다.
        "pattern": (
            r"(?:Duplicate entry '[^']*' for key '[^']*(?:SEQUENCE|SEQ_|_SEQ)[^']*PRIMARY'"   # 키에 시퀀스 테이블명
            r"|Duplicate entry 'SEQ_[^']*' for key '[^']*PRIMARY'"                              # 값이 SEQ_* (테이블명 미부착 서버)
            r"|FUN_NEXT_SEQ_VAL)"
        ),
        "category": "SEQUENCE_LAZY_INIT_RACE",
        "hint": (
            "시퀀스 행 lazy 생성 경쟁입니다. 병렬 테스트가 같은 SEQ_* 행을 동시에 생성하려 했습니다. 다음을 확인하세요:\n"
            "1. 해당 SEQ_* 행을 docker/init-db DDL(또는 setup SQL)에 사전 시드하여 런타임 INSERT 가 일어나지 않게 하기\n"
            "2. 시퀀스 발급 함수(FUN_NEXT_SEQ_VAL 등)가 INSERT ... ON DUPLICATE KEY UPDATE 또는 SELECT ... FOR UPDATE 로 보호되는지\n"
            "3. 사전 시드가 불가능하면 해당 테스트 클래스만 @Execution(SAME_THREAD) 로 직렬화"
        ),
    },
    {
        "pattern": r"(?:Duplicate entry|Duplicate key|unique constraint|UNIQUE.*violation)",
        "category": "DUPLICATE_KEY",
        "hint": (
            "중복 키 에러입니다. 다음을 확인하세요:\n"
            "1. setup SQL의 INSERT 데이터가 기존 데이터와 PK/UNIQUE 키가 겹치지 않는지\n"
            "2. teardown SQL이 이전 테스트 데이터를 정상 삭제했는지\n"
            "3. 테스트 ID에 고유한 접두사(TEST_)를 사용하고 있는지"
        ),
    },
    {
        "pattern": r"(?:foreign key constraint|FK_|CONSTRAINT.*FOREIGN|Cannot delete or update a parent row)",
        "category": "FK_VIOLATION",
        "hint": (
            "외래 키 제약 위반입니다. 다음을 확인하세요:\n"
            "1. setup SQL에서 부모 테이블 → 자식 테이블 순서로 INSERT하고 있는지\n"
            "2. teardown SQL에서 자식 테이블 → 부모 테이블 순서로 DELETE하고 있는지\n"
            "3. FK 참조 대상 레코드가 setup SQL에 포함되어 있는지"
        ),
    },
]


_CDS_WARNING = "Sharing is only supported for boot loader classes because bootstrap classpath has been appended"


def filter_error_logs(raw_logs, status=None):
    """전체 Maven 로그에서 에러 핵심 부분만 추출합니다."""
    lines = raw_logs.splitlines()

    if status == "COMPILATION_ERROR" or "COMPILATION ERROR" in raw_logs:
        for i, line in enumerate(lines):
            if "COMPILATION ERROR" in line or "Compilation failed" in line:
                return "\n".join(lines[max(0, i - 5): i + 50])

    if status == "TEST_FAILED" or "<<< FAILURE!" in raw_logs or "<<< ERROR!" in raw_logs:
        for i, line in enumerate(lines):
            if "<<< FAILURE!" in line or "<<< ERROR!" in line or "Failures:" in line:
                return "\n".join(lines[max(0, i - 10): i + 100])

    # fallback: 마지막 100줄
    tail_lines = lines[-100:] if len(lines) > 100 else lines
    return "\n".join(tail_lines)


def detect_status(raw_logs):
    """Maven 로그에서 테스트 상태를 자동 감지합니다."""
    if "BUILD SUCCESS" in raw_logs and "Tests run:" in raw_logs:
        # Tests run: X, Failures: 0, Errors: 0
        if re.search(r'Failures:\s*0.*Errors:\s*0', raw_logs):
            return "SUCCESS"
    if "COMPILATION ERROR" in raw_logs or "Compilation failed" in raw_logs:
        return "COMPILATION_ERROR"
    if "<<< FAILURE!" in raw_logs or "<<< ERROR!" in raw_logs:
        return "TEST_FAILED"
    if "BUILD FAILURE" in raw_logs:
        return "BUILD_FAILURE"
    return "UNKNOWN"


def extract_app_error_summary(app_logs, max_lines=50):
    """앱 서버 로그에서 에러/예외 관련 라인만 추출하여 요약합니다."""
    if not app_logs:
        return ""
    lines = app_logs.splitlines()
    error_keywords = ["ERROR", "Exception", "WARN", "Caused by", "at ", "Stacktrace", "FATAL", "failed", "refused"]
    error_lines = []
    seen = set()
    for line in lines:
        stripped = line.strip()
        if any(kw in stripped for kw in error_keywords):
            if stripped not in seen:
                seen.add(stripped)
                error_lines.append(stripped)
    return "\n".join(error_lines[:max_lines])


def diagnose_by_rules(filtered_logs, app_error_summary=""):
    """Rule-based 진단: 에러 로그를 정규식 규칙으로 매칭하여 진단 힌트를 생성합니다."""
    combined = (filtered_logs or "") + "\n" + (app_error_summary or "")
    combined = "\n".join(ln for ln in combined.splitlines() if _CDS_WARNING not in ln)   # JVM CDS 경고 줄은 진단 대상이 아니다 (spec §4.2)
    matched = []
    seen_categories = set()

    for rule in DIAGNOSTIC_RULES:
        if re.search(rule["pattern"], combined, re.IGNORECASE):
            cat = rule["category"]
            if cat not in seen_categories:
                seen_categories.add(cat)
                item = {"category": cat, "hint": rule["hint"]}
                if rule.get("bucket"):
                    item["bucket"] = rule["bucket"]        # 4a 형태 규칙만 범주(SUT 결함/환경/시한 초과)를 함께 준다 — 기존 결과 모양 불변
                matched.append(item)

    return matched


_EXECUTION_CONCURRENT_RE = re.compile(
    r"@(?:org\.junit\.jupiter\.api\.parallel\.)?Execution\s*\(\s*(?:value\s*=\s*)?"
    r"(?:(?:org\.junit\.jupiter\.api\.parallel\.)?ExecutionMode\s*\.\s*)?CONCURRENT\s*\)"
)
# 키는 대소문자를 구분하지만 값은 Boolean.parseBoolean 으로 읽히므로 값만 대소문자 무시
_PARALLEL_ENABLED_RE = re.compile(
    r"^\s*junit\.jupiter\.execution\.parallel\.enabled\s*[=:]\s*(?i:true)\s*$", re.MULTILINE
)
_JAVA_COMMENT_RE = re.compile(r"/\*.*?\*/|//[^\n]*", re.DOTALL)


def strip_java_comments(java_code):
    """주석(// 와 /* */)을 공백으로 치환. 문자열 리터럴 속 기호는 이 스킬의 판정 대상(어노테이션)과
    무관하므로 단순 치환으로 충분하다."""
    return _JAVA_COMMENT_RE.sub(" ", java_code or "")


def _layout_junit_properties(java_file_path, layout):
    """레이아웃 모듈의 test_source_root 가 파일을 품으면 그 모듈의 test_resource_root/junit-platform.properties (없으면 None)."""
    target = Path(java_file_path).resolve()
    for module in layout.modules:
        base = module.root(layout.root)
        test_root = (base / module.test_source_root).resolve()
        if test_root == target or test_root in target.parents:
            return str(base / module.test_resource_root / "junit-platform.properties")
    return None


def locate_junit_properties(java_file_path, layout=None):
    """테스트 소스 경로에서 src/test/java 를 찾아 형제 디렉토리의 junit-platform.properties 경로를 반환.
    레이아웃(4d)이 있으면 모듈의 test_source_root·test_resource_root 를 먼저 쓴다.

    src/test/java 를 못 찾으면 None (호출자가 진단을 건너뛰지 않도록 '부재'와 구분하지 않는다 —
    경로를 못 찾아도 활성 증거가 없으므로 미활성으로 본다).
    """
    if not java_file_path:
        return None
    if layout is not None:
        found = _layout_junit_properties(java_file_path, layout)
        if found:
            return found
    parts = os.path.abspath(java_file_path).split(os.sep)
    for i in range(len(parts) - 2, 0, -1):
        if parts[i - 1:i + 2] == ["src", "test", "java"]:
            root = os.sep.join(parts[:i - 1]) or os.sep   # 프로젝트가 파일시스템 루트 바로 아래면 빈 문자열
            return os.path.join(root, "src", "test", "resources", "junit-platform.properties")
    return None


def diagnose_parallel_config(java_code, java_file_path, properties_path=None, layout=None):
    """소스 구성 검사: @Execution(CONCURRENT) 를 선언했는데 JUnit 병렬 실행이 활성화되지 않은 경우.

    로그에는 아무 에러도 남지 않고 테스트가 직렬로 돌아 격리 결함을 못 잡는 '무음 실패' 유형이라
    정규식 규칙 테이블(DIAGNOSTIC_RULES) 이 아니라 소스·설정 파일을 직접 검사한다.
    """
    if not java_code or not _EXECUTION_CONCURRENT_RE.search(strip_java_comments(java_code)):
        return []
    props_path = properties_path or locate_junit_properties(java_file_path, layout)
    props = read_file_safe(props_path) if props_path else ""
    if props and _PARALLEL_ENABLED_RE.search(props):
        return []
    shown = props_path or "src/test/resources/junit-platform.properties"
    if props_path and os.path.exists(props_path):
        state = "파일에 활성 설정이 없습니다" if props else "파일이 비어 있거나 읽을 수 없습니다"
    else:
        state = "파일이 없습니다"
    return [{
        "category": "PARALLEL_NOT_ENABLED",
        "hint": (
            f"@Execution(CONCURRENT) 를 선언했지만 JUnit 병렬 실행이 비활성 상태입니다 ({shown}: {state}). "
            "테스트가 직렬로 실행되어 병렬 격리 결함(공유 픽스처·시퀀스 경쟁)을 검출하지 못합니다. 다음을 확인하세요:\n"
            "1. src/test/resources/junit-platform.properties 에 junit.jupiter.execution.parallel.enabled=true 추가\n"
            "2. 같은 파일에 junit.jupiter.execution.parallel.mode.default=concurrent 지정\n"
            "3. Maven surefire / Gradle test 태스크가 해당 리소스 디렉토리를 테스트 classpath 에 포함하는지\n"
            "4. properties 파일 대신 surefire <configurationParameters> 나 -Djunit.jupiter.execution.parallel.enabled=true 로 "
            "켜는 프로젝트라면 이 진단은 오탐이다 — 그 경우 파일을 두거나 --junit-properties 로 실제 설정 파일을 지정"
        ),
    }]


def diagnostic_buckets(diagnostics):
    """bucket 이 있는 진단(4a 형태 규칙)만 category -> bucket 으로 모은다. 없으면 빈 dict."""
    return {d["category"]: d["bucket"] for d in diagnostics if d.get("bucket")}


def build_re_prompt(status, filtered_logs, app_error_summary, diagnostics,
                    java_code="", sql_code="", wiremock_files=None, sql_files=None):
    """진단 결과를 기반으로 재시도 프롬프트를 생성합니다."""
    parts = []
    parts.append(f"[테스트 실패 진단] 상태: {status}")
    parts.append("")
    parts.append("--- 에러 로그 ---")
    parts.append(filtered_logs)

    if app_error_summary:
        parts.append("")
        parts.append("--- 앱 서버 에러 로그 ---")
        parts.append(app_error_summary)

    if diagnostics:
        parts.append("")
        parts.append("--- 자동 진단 힌트 ---")
        for d in diagnostics:
            parts.append(f"\n[{d['category']}]" + (f" ({d['bucket']})" if d.get("bucket") else ""))
            parts.append(d["hint"])

    if java_code:
        parts.append("")
        parts.append("--- 현재 Java 테스트 코드 ---")
        parts.append(java_code)

    if sql_code:
        parts.append("")
        parts.append("--- 현재 SQL 데이터 ---")
        parts.append(sql_code)

    if wiremock_files:
        parts.append("")
        parts.append("--- WireMock 매핑 파일 ---")
        for fname, content in wiremock_files.items():
            parts.append(f"\n// {fname}")
            parts.append(content)

    parts.append("")
    parts.append("--- 수정 요청 ---")
    parts.append("위 에러를 분석하여 테스트 코드, SQL, WireMock 매핑을 수정하세요.")
    parts.append("비즈니스 로직(src/main)은 수정할 수 없습니다.")

    return "\n".join(parts)


def read_dir_files(dir_path):
    """디렉토리 내 파일을 {filename: content} dict로 읽습니다."""
    result = {}
    if not dir_path or not os.path.isdir(dir_path):
        return result
    for fname in sorted(os.listdir(dir_path)):
        fpath = os.path.join(dir_path, fname)
        if os.path.isfile(fpath):
            try:
                with open(fpath, 'r', encoding='utf-8') as f:
                    result[fname] = f.read()
            except Exception:
                pass
    return result


def read_file_safe(path):
    """파일을 안전하게 읽습니다."""
    if not path or not os.path.exists(path):
        return ""
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return f.read()
    except Exception:
        return ""


def _project_root_of(java_file):
    """`.bbtg` 가 있는 가장 가까운 조상 (--java-file 기준), 없으면 현재 디렉터리 — 해시 파일 등 이 도구의 상대 경로 기준과 같다."""
    if java_file:
        for parent in Path(java_file).resolve().parents:
            if (parent / ".bbtg").is_dir():
                return parent
    return Path.cwd()


def main():
    parser = argparse.ArgumentParser(
        description="Diagnose test failures and generate structured diagnostic output"
    )
    parser.add_argument("--maven-log", default=None,
                        help="Path to Maven test output log file (or use stdin)")
    parser.add_argument("--app-log", default=None,
                        help="Path to application server error log file")
    parser.add_argument("--java-file", default=None,
                        help="Path to the Java test file that failed")
    parser.add_argument("--sql-file", default=None,
                        help="Path to the SQL setup file")
    parser.add_argument("--wiremock-dir", default=None,
                        help="Directory containing WireMock JSON mapping files")
    parser.add_argument("--junit-properties", default=None,
                        help="Path to junit-platform.properties (default: inferred from --java-file "
                             "as src/test/resources/junit-platform.properties)")
    parser.add_argument("--save-artifact", default=None,
                        help="Save diagnostic output to file")
    build_cli.add_layout_arg(parser)
    args = parser.parse_args()
    try:
        layout = build_cli.layout_from_args(_project_root_of(args.java_file), args)
    except ValueError as exc:
        parser.error(str(exc))

    # Maven 로그 읽기
    if args.maven_log:
        raw_logs = read_file_safe(args.maven_log)
    elif not sys.stdin.isatty():
        raw_logs = sys.stdin.read()
    else:
        print("Error: --maven-log 경로를 지정하거나 stdin으로 Maven 출력을 전달하세요.", file=sys.stderr)
        sys.exit(1)

    if not raw_logs.strip():
        print("Error: Maven 로그가 비어있습니다.", file=sys.stderr)
        sys.exit(1)

    # 상태 감지
    status = detect_status(raw_logs)

    # 소스 구성 검사는 로그에 흔적이 없으므로 테스트가 통과한 실행에서도 수행한다
    java_code = read_file_safe(args.java_file)
    config_diagnostics = diagnose_parallel_config(java_code, args.java_file, args.junit_properties, layout)

    if status == "SUCCESS":
        if config_diagnostics:
            result = {
                "status": "SUCCESS",
                "message": "테스트는 통과했으나 소스 구성 결함이 있습니다. 수정 후 재실행하세요.",
                "diagnostics": config_diagnostics,
            }
            print(json.dumps(result, ensure_ascii=False, indent=2))
            sys.exit(3)
        result = {"status": "SUCCESS", "message": "테스트 통과. 진단 불필요.", "diagnostics": []}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        sys.exit(0)

    # 에러 로그 필터링
    filtered_logs = filter_error_logs(raw_logs, status)

    # 동일 에러 반복 감지
    current_hash = hashlib.md5(filtered_logs.encode('utf-8')).hexdigest()
    hash_file = ".bbtg/artifacts/.last_error_hash"
    prev_hash = read_file_safe(hash_file).strip()

    if prev_hash and prev_hash == current_hash:
        result = {
            "status": "BLOCKED",
            "message": "직전 회차와 동일한 에러가 반복됨. 수동 개입이 필요합니다.",
            "diagnostics": config_diagnostics,
            "filtered_logs": filtered_logs,
        }
        print(json.dumps(result, ensure_ascii=False, indent=2))
        print("\n🛑 [BLOCKED] 동일 에러 반복. 수동 개입 필요.", file=sys.stderr)
        sys.exit(4)

    # 에러 해시 저장
    os.makedirs(os.path.dirname(hash_file), exist_ok=True)
    with open(hash_file, 'w') as f:
        f.write(current_hash)

    # 앱 로그 분석
    app_logs = read_file_safe(args.app_log) if args.app_log else ""
    app_error_summary = extract_app_error_summary(app_logs)

    # Rule-based 진단 (로그 정규식)
    diagnostics = diagnose_by_rules(filtered_logs, app_error_summary)

    # 소스 구성 검사 결과 병합 (위에서 SUCCESS 판정 전에 수행)
    diagnostics.extend(config_diagnostics)
    sql_code = read_file_safe(args.sql_file)
    wiremock_files = read_dir_files(args.wiremock_dir)

    # 재시도 프롬프트 생성
    re_prompt = build_re_prompt(
        status, filtered_logs, app_error_summary, diagnostics,
        java_code, sql_code, wiremock_files
    )

    # 결과 출력
    result = {
        "status": status,
        "diagnostics": diagnostics,
        "diagnostic_categories": [d["category"] for d in diagnostics],
        "diagnostic_buckets": diagnostic_buckets(diagnostics),
        "filtered_logs": filtered_logs,
        "re_prompt": re_prompt,
    }

    output_json = json.dumps(result, ensure_ascii=False, indent=2)

    if args.save_artifact:
        os.makedirs(os.path.dirname(os.path.abspath(args.save_artifact)), exist_ok=True)
        with open(args.save_artifact, 'w', encoding='utf-8') as f:
            f.write(output_json)
        print(f"Artifact saved to {args.save_artifact}", file=sys.stderr)

    print(output_json)

    if diagnostics:
        cats = [d["category"] for d in diagnostics]
        print(f"\n📋 진단 매칭: {', '.join(cats)}", file=sys.stderr)

    sys.exit(3)


if __name__ == "__main__":
    main()
