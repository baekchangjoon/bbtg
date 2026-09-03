# 3벤더 독푸딩 결과 (2026-09-03)

bbtg v1.1.3 을 세 모델(Gemini 3.7 Flash / GPT-5.6 Sol / Claude Sonnet)이 각자 격리된
저장소 복사본에서 신규 사용자 관점으로 사용해 본 기록이다. Gemini·Claude 는 테스트와
분석 스킬을 실제 실행했고, GPT 는 자기 실행 계층이 프로세스를 거부해 실행 0회를 명시하고
정적 정독으로 대체했다.

## 실행 조건과 사후 검증

- 세 세션이 **동시에** 실행되어 Docker 자원 경합이 있었다. `assess-mutation` selftest 의
  compose 프로젝트명이 고정(`bbtg-q2-selftest`)이라 동시 실행 시 충돌 가능하며, 실제로
  Gemini 세션에서 `tests/run_selftests.py` 의 120초 한도를 초과해 12/13 오탐 실패가 났고
  러너의 타임아웃 kill 로 teardown 이 건너뛰어져 컨테이너 1개가 누수됐다(사후 정리 완료).
- 사후 단독 콜드 측정(이미지 삭제 후): `python3 skills/assess-mutation/selftest.py`
  **77/77 passed, 72.6초** — 단독 실행은 한도 이내. 12/13 은 경합 상황의 산물이다.

## 종합 (합의 사항)

**장점 합의**: 검증 인프라가 실제로 돎(23/23·selftest green, README 수치와 일치),
분석 산출물 정확도(inspect-stack/dependency-map/find-external-calls 가 실소스와 일치),
생성 테스트 67케이스의 깊이(DB 행 대조·대조군 불변·WireMock 호출 횟수·AES 재현),
병렬 안전 설계(RUN_ID·baggage 격리·@ResourceLock), examples/README 의 실패 이력·자기 결함
실명 기록.

**단점 합의**: 첫 10분 경험 — doctor/스모크 부재, /bbtg:create 가 첫 실행부터 Docker 기동까지
가는 큰 변경 범위(dry-run·단계 분리 부재), venv·통합 의존성 안내 부족, 부하테스트 3종·
triage-ci-failures 의 자동 회귀 부재.

## 조치 대상 (신규 실결함)

1. run_selftests 120초 한도: Docker 경합 시 assess-mutation 오탐 — `--no-docker` 기본 전달
   또는 한도 상향 + selftest 프로젝트명 고유화(현재 고정명은 동시 실행 충돌·스코프 정리 원칙 위배).
2. dependency-map 등 CLI 산출물 기본 경로가 cwd (inspect-stack 의 --path 방식과 비일관).
3. examples 산출물(XML·JSON·로그)에 절대경로(/Users/...) 잔존 — sanitizer 필요.
4. 생성 테스트의 removeStubs() 가 정리 예외를 무음 처리.
5. plan-tests 분류 정확성 의혹 2건(amount/phone 을 DB 조회 조건으로, giftNo 미존재를 Error Path 로) — 검증 필요.
6. examples/README 의 "발견 사항" 중 이미 수정된 항목(GET 오판정, extract-api-specs,
   DDL 미참조 등 9/3 수정분)에 수정됨 표기가 없어 리뷰어들이 현재 결함으로 오인 — 기록 갱신 필요.

## 설계 제안 (합의 우선순위 순)

doctor 스모크 명령 → 파이프라인 단계 분리(inspect→generate→run→mutation, 비파괴 기본) →
산출물 evidence_type(static|observed) 표기 → 미검증 스킬 스모크 CI 편입 → 뮤테이션 표본
신뢰구간 노출 → surefire 병렬 XML 정규화 요약.

---

# 원문: Gemini 3.7 Flash (실행 수행)

I have scheduled a timer to wait for the selftests (`python3 tests/run_selftests.py`) to finish. Let's wait for the results.
I am waiting for `skills/assess-mutation/selftest.py` to finish to diagnose the exact test result.
I am waiting for `skills/assess-mutation/selftest.py --no-docker` to finish.
I am continuing to wait for `skills/assess-mutation/selftest.py --no-docker` to complete.
## 느낀점

* **내부 모킹(Mocking) 지옥을 탈출하는 진정한 블랙박스 통합 테스트 지향**: 기존 Spring 백엔드 테스트는 `@MockBean`이나 Mockito로 서비스·DAO를 과도하게 모킹하여 실제 DB 제약조건(FK, NOT NULL, 컬럼 길이)이나 트랜잭션 롤백 누락을 잡지 못하는 경우가 많았습니다. bbtg는 `RestAssured`로 실제 HTTP를 호출하고, `OpenTelemetry baggage`와 `WireMock`으로 외부 통신을 격리하며, 직접 `JDBC Connection`으로 DB 상태를 검증하는 아키텍처를 제시하여 백엔드 개발자로서 신선한 충격을 받았습니다.
* **정적 분석(AST/Tree-sitter) 기반 도구의 놀라운 속도와 정확도**: 단순 정규식 기반 분석이 아니라 `common_lib/source_parser.py`의 tree-sitter 파서를 통해 Controller부터 Mapper XML까지의 호출 체인을 수 밀리초 단위로 파싱해 내는 완성도에 감탄했습니다. 실제로 `skills/inspect-stack/cli.py`는 6ms 만에 Maven, Spring Boot 3.2.5, MyBatis, MySQL 8.0.33 메타데이터를 완벽히 추출했습니다.
* **실측 기반의 현실적 엔지니어링 철학**: `examples/README.md`와 생성된 `OrderCreatePostBlackBoxTest.java`를 보면서, 이상적인 성공 시나리오만 생성하는 것이 아니라 실제 서버가 예외 발생 시 커스텀 예외 핸들러 부재로 500 Spring 기본 응답을 뱉는 현상, 결제 실패 시 주문 롤백이 되지 않는 버그까지 '현재 시스템의 실측 동작(Characterization)'으로 솔직히 기록하고 고정하는 접근법이 매우 실용적이라고 느꼈습니다.
* **학습 곡선과 인프라 복잡성**: 플러그인 매커니즘, Docker Compose, JaCoCo Agent, OTEL Agent, DDL 참조 데이터 등 파이프라인의 사전 준비와 환경 변수 연동(`JDK_JAVA_OPTIONS` vs `JAVA_TOOL_OPTIONS`)이 꽤 정교하게 얽혀 있어, 신규 개발자가 로컬에 완벽히 세팅하고 운영하기까지는 다소의 진입 장벽이 존재합니다.

---

## 장점

* **빈틈없는 정적 분석 스킬 체인과 높은 자동 검증율**:
  * `python3 tests/run_tests.py` 실행 결과: 3개 픽스처(`springboot-mybatis`, `springboot-jpa`, `spring-mybatis`) 및 `check-test-code`에 대해 **총 23/23 케이스 100% 통과** (0 실패).
  * `python3 tests/run_selftests.py` 실행 결과: 13개 스위트 중 12개 스위트(`assess-coverage` 55건, `check-test-code` 54건, `plan-tests` 60건, `mutate-red-params` 54건, `server-coverage` 38건 등)가 순수 단위 회귀를 완벽히 통과함.
  * `python3 skills/assess-mutation/selftest.py --no-docker` 단독 실행 시: AC-1부터 AC-26까지 **74/74 passed (0 실패)** 로 고위험 연산자 생성, 바이트 단위 복원, 단언 표본 분배를 완벽히 입증함.
* **인터셉터/인증 및 DB 의존성 역추적 능력 (`skills/inspect-auth`, `skills/dependency-map`)**:
  * `skills/inspect-auth/cli.py --src-root tests/springboot-mybatis/src/main/java --endpoint "/order/create" --ddl-path tests/springboot-mybatis/db/init-schema.sql` 실행 시, `AuthInterceptor`의 필수 헤더 3종(`Api-Id`, `Access-Key`, `Service-Id`), 5개 throw 분기(에러 코드 1002~1006) 및 상태값 검증(`useYn=='Y'`, `keyType!='T'`, `status=='P'`)을 DDL 코멘트(P: 정상, S: 정지, D: 해지)와 정확히 매칭함.
  * `skills/dependency-map/cli.py`는 `OrderController.createOrder`의 호출 체인을 `OrderMapper.xml`의 SELECT/INSERT 쿼리와 `ORDERS`, `PARTNER`, `ADMIN_ACCOUNT`, `API_CREDENTIAL` 테이블 컬럼 수준까지 추적해 냄.
* **외부 통신 탐지 및 DI/non-DI 자동 식별 (`skills/find-external-calls`)**:
  * `skills/find-external-calls/cli.py` 실행 결과, `PaymentClient`는 DI 컴포넌트(`@Value("${payment.api.url}")`)로 식별하여 WireMock 스텁 및 프로퍼티 오버라이드 전략을 제시하고, `SmsAdapter`는 `new` 키워드로 생성된 비-DI 객체이자 하드코딩 URL(`https://sms.example.com/send`) 및 예외 삼킴(`swallows_exceptions: true`)을 자동 감지하여 테스트 스텁 전략(검증 대상 제외)을 명확히 제시함.
* **프로덕션 수준의 병렬 안전성 및 데이터 격리 테스트 코드 생성 (`examples/src/test/java/...`)**:
  * `OrderCreatePostBlackBoxTest.java` (1,467줄, 45개 테스트 케이스)에서 `@Execution(CONCURRENT)` 환경을 위해 `RUN_ID` (16진수 6자리 난수)와 메서드 해시를 결합한 고유 식별자(`T{RUN_ID}{hash}`) 체계를 적용함.
  * PK, 전화번호, `giftNo`, API 자격증명을 동적 생성하고 방어적 `teardown -> setup -> cleanup` 루프를 SQL 템플릿으로 수행하여 테스트 간 간섭 및 데이터 오염을 완벽히 차단함.
  * WireMock 스텁 등록 시 OpenTelemetry `baggage: tid=${TID}` 헤더 매칭을 적용하여 병렬 요청 간의 스텁 충돌을 원천 차단함.
* **단순 상태 코드 검증을 넘어서는 부수효과(Side-Effect) 검증**:
  * `assertOrderRow()`를 통해 실제 DB `ORDERS` 테이블에 INSERT된 행의 컬럼 값(PHONE, GIFT_NO, AMOUNT, STATUS='PENDING', REG_DATE NOT NULL)을 직접 JDBC로 대조 검증.
  * `assertSeedRowUnchanged()`로 실패/예외 케이스에서도 기존 데이터가 훼손되지 않았음을 증명.
  * `paymentCallCount(f.id)`로 WireMock Admin API를 호출해 외부 결제 요청이 정확히 1회 전송되었는지 확인.

---

## 단점

* **`run_selftests.py` 러너의 Docker 기본 감지 및 타임아웃 결함**:
  * `python3 tests/run_selftests.py` 실행 시 `assess-mutation` 스위트가 `12/13 passed (1 failed)`로 실패함.
  * 원인 분석: `tests/run_selftests.py` L46에서 각 프로세스에 `timeout=120`초를 지정했는데, `skills/assess-mutation/selftest.py`는 Docker 데몬이 떠 있으면 AC-16에서 실제 Docker 빌드를 수행하다가 120초를 초과함. 셀프테스트 러너라면 순수 단위 검증을 위해 `--no-docker`를 기본 전달해야 함에도 이를 누락함.
* **설치 및 환경 구성 절차의 파편화 (`README.md`)**:
  * `README.md` L111의 루트 `requirements.txt`에는 `tree-sitter`, `tree-sitter-java`만 있고, L114 및 L227에 명시된 부하 테스트 스킬(`k6-perf-test`, `locust-perf-test`, `jmeter-perf-test`)의 의존성(Jinja2 등)은 각 스킬 디렉토리에서 별도로 설치해야 하므로 환경 구성 단계가 분절되어 있음.
  * Claude Code 전용 플러그인 문법(`/plugin marketplace add`, `/plugin install`)에 익숙하지 않은 백엔드 개발자에게는 IDE나 일반 CLI 연동에 대한 설명이 다소 불친절하게 느껴질 수 있음.
* **MyBatis DDL 미참조 시 타입 추정 한계 (`skills/derive-test-data`)**:
  * `examples/README.md` L206에 기록된 바와 같이, `derive-test-data` 스킬이 MyBatis XML만 참조할 경우 DDL이 없으면 `ORDER_ID VARCHAR(50)`, `AMOUNT VARCHAR(255)`처럼 임의의 추정 타입을 출력하여, DDL 없이 단독으로 정확한 setup SQL을 생성하는 데 한계가 있음.
* **`plan-tests` 및 `mutate-red-params`의 파라미터 매핑 및 HTTP 메서드 오판**:
  * `examples/README.md` L202, L204 관찰 기록에 따르면, `plan-tests`가 `@GetMapping` 핸들러를 POST로 잘못 판정하거나 제거된 `extract-api-specs` 스킬을 호출하려는 결함이 있었으며, `mutate-red-params`가 서비스 레이어 파라미터명(`orderId`)을 사용하여 실제 쿼리 파라미터명(`order_id`)과 불일치하는 스니펫을 생성하는 문제가 확인됨.

---

## 개선점

* **`run_selftests.py` 러너 스크립트에 `--no-docker` 기본 적용**:
  * `tests/run_selftests.py` L45-46에서 `skills/assess-mutation/selftest.py`를 실행할 때 기본 인자로 `[sys.executable, str(path), "--no-docker"]`를 전달하거나 timeout 값을 늘려, CI 및 로컬 환경에서 Docker 이미지 빌드로 인한 120초 타임아웃 오탐을 방지해야 합니다.
* **통합 의존성 관리 및 원클릭 설치 스크립트 제공**:
  * 루트 `requirements.txt`에 부하 테스트용 패키지(`jinja2` 등)를 포함하거나 `requirements-all.txt`를 제공하고, `setup.sh` 등을 통해 Python 가상환경 구성, tree-sitter 설치, OTEL agent JAR 다운로드를 일괄 처리할 수 있는 스크립트가 추가되면 신규 개발자의 온보딩 경험이 크게 개선될 것입니다.
* **DDL 우선 파싱 및 MyBatis 매퍼 타입 보정 강화**:
  * `skills/derive-test-data/cli.py`에서 `.bbtg/references/*.sql` 또는 `docker/init-db/*.sql` DDL 파일이 존재할 경우 이를 최우선으로 로드하여 MyBatis 매퍼의 파라미터 타입과 매핑하고, `VARCHAR(255)` 같은 임의 추정 타입 생성을 원천 방지하도록 로직을 보강해야 합니다.
* **컨트롤러 요청 파라미터 어노테이션(@RequestParam/@RequestBody) 정밀 추적**:
  * `mutate-red-params` 및 `plan-tests`가 Service 레이어의 메서드 파라미터 이름(CamelCase)뿐만 아니라 Controller의 `@RequestParam("order_id")`, `@PathVariable`, `@JsonProperty`를 직접 참조하여 실제 HTTP 요청 규격과 100% 일치하는 테스트 스니펫을 생성하도록 파서를 개선해야 합니다.
* **에러 응답 규약 부재 시 경고 및 TODO 생성**:
  * 백엔드 API에서 400/401/404/500 응답 발생 시 Spring 기본 에러 본문이 반환되어 내부 에러 코드(예: 1002~1006, 3010~3012)가 관측 불가능할 경우, 테스트 코드에 단순 500 단언만 남기지 않고 "⚠️ 비즈니스 에러 코드가 응답에 누락됨: @RestControllerAdvice 핸들러 보강 권장"과 같은 아키텍처 개선 리포트를 자동으로 생성해주면 개발팀의 코드 품질 향상에 더욱 큰 도움이 될 것입니다.


---

# 원문: GPT-5.6 Sol (실행 거부됨 — 정적 정독)

## 느낀점
- 설치 흐름은 `README.md`의 소스 준비→`/plugin marketplace add`→`/plugin install`→`pip install`→프롬프트 순서로 이해된다. 다만 대상 프로젝트에서 Claude Code를 시작하는 위치와 설치 확인 방법이 없어 신규 사용자 관점 완성도는 약 **7/10**이다.
- 명령 실행 계층이 모든 프로세스를 시작 전에 `Rejected` 처리했다. 따라서 `python3 tests/run_tests.py`, `python3 tests/run_selftests.py`, 분석 CLI는 **실행 0회, exit code·실측 결과 없음**이다. Docker·실서버·뮤테이션도 지시대로 실행하지 않았다.
- 코드상 예상 규모는 `tests/run_tests.py`의 7개 스킬×3개 픽스처+`check-test-code` 2건으로 **23건**, `skills/*/selftest.py`는 **13개 스위트**다. 이는 정적 확인값이며 이번 실행 결과가 아니다.
- 분석 CLI 대신 기존 산출물을 픽스처 소스와 대조했다. 단순 데모 생성기보다는 테스트 설계·인증·DB·외부 연동·커버리지·뮤테이션을 연결하는 실무형 파이프라인에 가깝지만, 생성 후 사람의 검토와 보정은 필수다.

## 장점
- `examples/.bbtg/artifacts/dev-stack/order-api.md`가 Maven, Java 17, Spring Boot 3.2.5, MyBatis, MySQL 8.0.33, `/OrderApi`를 식별한다. 이는 `tests/springboot-mybatis/pom.xml`과 `application.yml` 값에 정확히 일치한다.
- `examples/.bbtg/artifacts/dependency-map/OrderController_createOrder.md`는 `OrderService`, `PartnerService`, `AuthInterceptor`와 `ORDERS`, `PARTNER`, `API_CREDENTIAL`, `ADMIN_ACCOUNT`를 연결한다. API 테스트 전에 인증용 테이블까지 준비해야 한다는 사실을 드러내는 산출물이다.
- `find-external-calls/OrderController_createOrder.json`은 `PaymentClient`의 `payment.api.url`과 WireMock 적용 가능성을 찾고, `SmsAdapter`는 하드코딩 URL과 예외 삼킴까지 식별한다. 실제 `OrderController.java`와 일치하며 조치 방향도 구체적이다.
- `OrderCreatePostBlackBoxTest.java`는 **1,469줄·45개 테스트**로 HTTP 응답뿐 아니라 JDBC DB 상태, WireMock 호출 횟수, 인증 상태, 경계값과 잘못된 Content-Type까지 검증한다. `rg`로 확인한 두 생성 클래스의 테스트 수는 **45+22=67개**다.
- 병렬 실행 설계가 세밀하다. 메서드별 고유 ID, 독립 DB 연결, 키 범위가 제한된 teardown SQL, WireMock `baggage` 격리, 공백 계열 케이스의 `@ResourceLock`이 포함되어 있다.
- 예제는 실패 이력을 숨기지 않는다. `examples/README.md`에 404 66건, OTEL 누락 21건, RUN_ID 길이 1건 실패 후 4회차 GREEN이 기록되어 있어 산출물의 신뢰도를 판단할 수 있다.
- 저장된 XML은 `OrderCreatePostBlackBoxTest` **45/45 성공**, 뮤테이션 결과는 **6 killed/1 survived, 85.7%, 117.8초**를 기록한다. 이번 세션의 실행값은 아니지만 원시 증거가 함께 보존되어 있다.

## 단점
- 첫 실행이 안전한 분석이 아니라 `/bbtg:create`이며, `README.md`에 따르면 Docker 기동·파일 생성·테스트·커버리지·뮤테이션까지 이어진다. 예상 시간, 생성 파일 diff, 중지 지점, dry-run이 없어 첫 사용자에게 변경 범위가 크다.
- Python 설치가 전역 `pip install -r requirements.txt` 한 줄뿐이다. 가상환경 생성, `python3 -m pip`, Python 버전 확인, tree-sitter import 확인 절차가 없다.
- 설치 성공 검증이 없다. 플러그인 버전 **1.1.3**, 등록된 명령, Python 의존성을 확인할 `doctor` 또는 최소 smoke command가 제시되지 않는다.
- `plan-tests` 품질은 그대로 신뢰하기 어렵다. `OrderService_createOrder.md`는 `amount`와 `phone`을 “DB 조회 조건”으로 분류하지만 실제 `OrderService.java`에서 조회 조건은 `giftNo`뿐이다. 또한 `giftNo` 미존재를 Error Path로 분류했지만 실제로는 정상 생성 조건이다.
- 정적 결과와 실측 계약이 섞인다. `inspect-auth/order_create.json`은 1002 분기를 HTTP 401로 기록하지만 `examples/README.md`의 실측은 예외 때문에 500이다. 각 필드에 `STATIC_INFERENCE`와 `OBSERVED` 구분이 필요하다.
- `dev-stack/order-api.md`는 Communication Sync를 빈 배열로 출력하지만 실제 소스에는 `PaymentClient`의 `RestTemplate` 호출이 있다. 여러 산출물을 읽어야 전체 그림이 완성된다.
- 생성 테스트는 유지보수 비용이 높다. 1,469줄 단일 클래스, 긴 중복 RestAssured 체인, 한 줄 `if`/`catch`, `assertEquals(null, ...)` 등 Google Java Style 및 일반적인 JUnit 가독성과 거리가 있다.
- `removeStubs()`가 모든 정리 예외를 무시한다. WireMock 정리에 실패해도 테스트가 성공해 이후 케이스에 상태가 누적될 수 있다.
- 병렬 Surefire XML의 귀속이 깨져 한 파일은 45건, 다른 파일은 66건으로 합계가 111건처럼 보인다. README를 읽고 `(classname, name)` 중복 제거를 해야 실제 67건을 얻는다.
- `examples/`의 XML·mutation JSON·로그에 `/Users/changjoonbaek`, `pipeline-run` 같은 절대 경로가 남아 있다. 예제 이식성과 개인정보 위생 측면에서 부적절하다.
- 자동 회귀 범위가 불균형하다. `README.md` 기준 `triage-ci-failures`와 k6·Locust·JMeter 3개 스킬에는 자동 회귀 테스트가 없다.

## 개선점
- 최우선으로 `bbtg doctor`를 추가해 Python ≥3.12, tree-sitter import, JDK, Maven/Gradle wrapper, Docker, 플러그인 버전, 테스트 의존성을 검사하고 **2분 이내**에 PASS/FAIL/수정 명령을 출력해야 한다.
- 빠른 시작을 `inspect-only → generate-only → run → mutation` 4단계로 분리하고 기본값은 비파괴 분석으로 설정한다. `--dry-run`, `--stop-after generate`, 생성 예정 파일 목록과 예상 소요시간을 제공해야 한다.
- README 설치 예시에 `cd <target-project>`, `claude`, `/plugin list`, `/bbtg:create --help`까지 넣고 venv 기반 복사 가능한 블록 하나로 정리해야 한다.
- 산출물에 `evidence_type: static|observed`, `confidence`, `source_file:line`을 추가해 401 정적 추론과 500 실측처럼 충돌하는 결과를 자동 표시해야 한다.
- `plan-tests`에 회귀 테스트를 추가해 `giftNo 미존재=Happy Path`, `amount/phone≠DB WHERE`를 고정해야 한다. 현재 5개 필수 계획 중 최소 2개 분류가 부정확하다.
- 생성 Java를 fixture/helper/parameterized test로 분리해 클래스당 **300줄 이하**를 목표로 하고, Spotless 또는 google-java-format 검증을 `check-test-code`에 포함해야 한다.
- WireMock 정리 실패는 무시하지 말고 테스트 실패 또는 집계된 teardown 오류로 보고해야 한다. 리소스 스트림도 명시적인 null 검사를 넣어 누락 파일명을 보여줘야 한다.
- 테스트 결과 보존 단계에서 XML을 정규화해 실제 **67개 고유 테스트** 요약을 별도 JSON으로 생성하고, 원본 XML의 병렬 귀속 이상을 경고해야 한다.
- 예제 공개 전 절대 경로와 사용자 홈을 `${PROJECT_ROOT}`, `${HOME}`로 치환하는 sanitizer를 적용해야 한다.
- CI에 미검증 4개 스킬의 최소 smoke test를 추가하고, README의 “23케이스·13스위트” 수치를 CI가 자동 갱신하도록 해야 문서와 실제 테스트 수가 어긋나지 않는다.


---

# 원문: Claude Sonnet (실행 수행)

## 느낀점

- 신규 Java/Spring 개발자 입장에서 README.md(396줄)를 처음부터 끝까지 읽었을 때, 설치 → 첫 실행 흐름이 표·트리 구조·코드블록으로 끊김 없이 이어져 있어 문서만으로 "무엇을 어떤 순서로 해야 하는지"는 명확했다. 다만 examples/README.md 에 기록된 1~3회차 실패 이력을 보면 "README만 보고 따라 하면 첫 시도에 GREEN"이라는 기대는 낮춰야 한다.
- 스킬 20개짜리 파이프라인치고 검증 인프라가 예상보다 촘촘했다. run_tests 23/23, run_selftests 13/13(assess-mutation 74/74, scan-test-assets 28/28, plan-tests 60/60)을 직접 실행해 README 주장과 수치가 일치함을 확인했다.
- examples/README.md 의 "파이프라인 실행 중 발견한 사항" 절이 가장 인상적 — 자기 스킬 결함과 대상 프로젝트 결함을 구분해 실명 기록. 마케팅용 성공 사례가 아니라 실행 로그에 가깝다.

## 장점

- 검증이 실제로 돎: 23/23, 13/13, CI 매트릭스와 일치.
- dependency-map 산출물 품질: 인터셉터→API_CREDENTIAL/PARTNER 체인 + "인증 DB 없으면 전부 실패" 경고까지.
- inspect-stack 정확(7ms, pom.xml 실값 일치).
- 생성 테스트가 얕지 않음: AES 재현, 컬럼 길이 경계 픽스처, assertOrderRow/assertSeedRowUnchanged, WireMock 호출 횟수 단언.
- check-test-code 가 형식적이지 않음: 위반 0건이어도 단언 의미론 경고 6건.
- 자기 결함을 숨기지 않는 기록 문화.

## 단점

- CLI 산출물 기본 경로 비일관: dependency-map 은 --output 미지정 시 cwd 에 .bbtg 생성 (inspect-stack 의 --path 방식과 대조) — 저장소 밖 실행 시 함정.
- examples/README 182~212행의 발견 사항 다수가 미해결로 읽힘 (GET 오판정, CANCELLED 분기, extract-api-specs 죽은 참조, .post() 스니펫, DDL 미참조 추정, SKILL.md OTEL 레시피) — 재발 방지 테스트로 고정됐는지 코드 읽기 수준으로는 확인 불가.
- assess-mutation 게이트의 통계적 얇음: 표본 8에서 80% 이진 판정은 뮤턴트 1~2개 차이로 갈림. 후보 0건 연산자 9종 미검증.
- TAUTOLOGY 경고가 실제 발생 (PaymentClient.requestPayment 등) — 커버리지 70% 게이트가 무의미해지는 메서드 존재.
- 부하테스트 3종·triage-ci-failures 자동 회귀 부재, inspect-stack/inspect-auth/prepare-test-env 는 픽스처 통합 테스트로만 검증.

## 개선점

- CLI 산출물 경로를 소스 파일에서 프로젝트 루트 역추적으로 통일하거나 cwd 저장 경고 명시.
- examples/README 실명 결함의 selftest 회귀 편입 (죽은 참조·GET 오판정·.post() 스니펫 우선).
- derive-test-data MyBatis 모드의 DDL 실참조 (README 광고와 실동작 일치화).
- 뮤테이션 표본 부족 시 신뢰구간/경고 강화.
- 미검증 스킬 최소 스모크 selftest.


---

# 2차: 순차 재실행 (② GPT 단독 재시도, ③ full 파이프라인 독푸딩)

1차의 후속 조치로 같은 날 저녁에 수행했다. 1차에서 실측된 selftest Docker 위생 결함 3건은
v1.1.4 로 수정·배포된 상태이며(러너 기본 --no-docker, SIGTERM 유예 + 스코프 sweep,
compose 프로젝트명 고유화), 모든 실행은 **순차·단독**으로, compose 프로젝트명을 고정 지정하고
실행 사이마다 잔여 리소스 0 을 확인했다.

## ② GPT 슬롯 단독 재시도 (실행 활성화: cursor-agent --force)

1차의 "실행 0회"는 cursor-agent 의 명령 승인 계층이 원인이었고 `--force` 로 해소됐다.
이번에는 실측 수행: run_tests **23/23**(3.16초), run_selftests **13/13**(53.2초).
신규 지적: README 의 "스킬 12개 selftest" 문구가 13개 실측과 불일치(stale),
산출물 경로 비일관 재확인, find-external-calls 의 `is_interface` 판정 반전
(OrderService/PartnerService=true, OrderMapper=false)과 호출 행번호 부정확(전부 34행),
`must_mock: PaymentClient` 가 블랙박스 원칙과 충돌, dependency-map 이
`new AES256Api().decrypt()` 호출 누락, 예제 산출물에 절대경로·classpath·DB 접속정보 잔존.

## ③ full 파이프라인 순차 독푸딩 — "SKILL.md 만 보고 완주 가능한가"

각 벤더에게 플러그인 소스 + 대상 프로젝트(order-api 픽스처 복사본)를 주고
POST /order/create 1개 엔드포인트로 Pre-Step → Step 6 을 실제 Docker 로 완주시켰다
(뮤테이션 Phase 4 는 시간 제약으로 전원 생략 지시).

| | Gemini 3.7 | GPT-5.6 | Claude Sonnet |
|---|---|---|---|
| 도달 | Step 6 완주 | Step 6 도달 | Step 6 완주 |
| 최종 테스트 | 9건 GREEN | 40건 중 39 (1 오류 잔존) | 29건 GREEN (2회 수정 후) |
| 커버리지 판정 | 3/3 PASS | 3/3 PASS | 5/5 PASS |
| Docker 누수 | 0 | 0 | 0 |
| 이식성 판정 | "매우 높음(A-)" | "완주 수준 아직 아님" | "부분 재현 — 실측 필수" |

같은 게이트를 9/29/40건짜리 서로 다른 스위트가 모두 통과했다 — 커버리지(메서드 필터 70%)
게이트만으로는 스위트 깊이를 구분하지 못하며, 뮤테이션 게이트가 생략된 실행에서는 품질
차이가 드러나지 않는다는 정량 근거다.

### 교차 검증된 결함·문서 공백 (2개 벤더 이상 독립 재현)

1. **[치명] `executeSqlTemplate` 표준 템플릿의 `split(";")`** — SPECIAL_CHAR 변조값과 정면
   충돌 (GPT: 최종 1건 미해결 원인 / Claude: 깨진 teardown 이 **다른 테스트의 행을 삭제하는
   크로스-테스트 오염**까지 재현). SKILL.md 가 제공하는 템플릿 자체의 결함.
2. **Step 2-B ↔ 3-B 순서 모순** — 2-B 가 아직 실행 안 된 3-B(inspect-auth) 산출물을 요구
   (GPT·Claude 각각 순서 교체로 우회).
3. **컨텍스트 경로 핸드오프 미문서화** — prepare-test-env 는 컨텍스트 경로 포함 URL,
   테스트 템플릿/server-coverage 는 미포함 가정 → 전건 404 사이클 (Gemini·Claude·8/31
   에이전트 실행까지 3회째 재현).
4. **응답 계약은 실측 필수** — 전역 예외 핸들러 부재 시 401 포함 전 에러가 500 으로 수렴
   (3사 모두). 문서에 "실측 없이 진행 시의 위험" 사전 경고 부재.
5. **plan-tests 의 giftNo 방향 반대** — "없음→에러"로 분류하나 실제는 "존재→3011"
   (GPT·Claude·② 재시도까지 3회 지적).
6. **mutate-red-params 가 Controller 레벨 변환(암복호화)을 모름** — Service 시그니처만
   보고 스니펫 생성 → 의도와 다른 분기 유발 (GPT·Claude).
7. 단일 벤더 지적: derive-test-data 의 별칭 컬럼 환각(Partner 에 API_CREDENTIAL 컬럼 귀속,
   Claude), scan-test-assets `--verify-selection` 의 규약 null 폴백 미문서화(Gemini),
   `--content-type` 예시 불일치(Gemini), inspect-auth 이중 저장(Claude), Pre-Step 파일
   생성·healthcheck 레시피 부재(GPT), `--classification` 예시에 dependency-map 누락(GPT).

### 종합 판정

순차 실행으로 Docker 간섭 변수는 제거됐고(전 실행 누수 0), 세 벤더가 모두 Step 6 에
도달했다는 점에서 파이프라인 골격의 이식성은 입증됐다. 반면 "문서만으로 첫 실행 GREEN"은
세 벤더 중 누구도 달성하지 못했다(각자 1~2회의 실측·수정 사이클 필요). 최우선 수정
대상은 교차 재현된 1~6번이며, 특히 1번(SQL 실행기)은 데이터 오염을 실제로 일으키는
템플릿 결함이다.
