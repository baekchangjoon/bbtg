---
name: find-external-calls
description: >
  Java Controller 파일과 그 DI 의존성 체인(Service → SubService → ...)을 재귀 탐색하여
  non-DI 외부 연동 호출(new 인스턴스, static 호출, 직접 HTTP 클라이언트)과
  이벤트/메시지 발행(Kafka, ApplicationEventPublisher, RabbitMQ, JMS)을 전부 수집합니다.
  각 외부 호출에 대해 deep inspection으로 HTTP 사용 여부, URL 프로퍼티, bypass 패턴까지 추적합니다.
  --include-di-analysis 옵션으로 DI 기반 의존성 분석(analyze-mock-targets 기능)도 통합 수행합니다.
---

# Detect External Calls (Recursive + DI Analysis)

Controller 파일을 입력하면 DI 의존성 체인을 재귀적으로 따라가면서
각 파일의 non-DI 외부 연동 호출을 전부 수집합니다.

- depth 0: Controller 자체의 static/new 외부 호출 + DI 주입 외부 컴포넌트(`di_component`)
- depth 1+: Service → SubService → ... 재귀 탐색 (MAX_DEPTH=10)
- DI 컴포넌트 탐지: `@Component` + RestTemplate/WebClient/HttpClient를 감싼 DI 주입
  클라이언트(예: PaymentClient)도 외부 연동으로 수집 (`pattern: "di_component"`)
- Deep Inspection: 각 외부 타입의 소스를 추적하여 HTTP 사용 여부, URL 출처(`url_source`:
  `@Value` 프로퍼티 키 또는 하드코딩 URL 리터럴), bypass 패턴 확인
- DI Analysis: `--include-di-analysis`로 DI 기반 의존성 분류 포함 — `test_strategy: "stub_via_wiremock"`(외부 HTTP 연동: WireMock 스텁 + URL 프로퍼티 오버라이드) | `"use_real_bean"`(내부 bean: 실제 구현으로 동작, mock 금지) | `"verify_via_broker_or_consumer"`(이벤트/메시지 퍼블리셔: 실제/임베디드 브로커 + 테스트 컨슈머 페이로드 단언)

## Usage

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/find-external-calls/cli.py --file <Java 파일 경로> [--src-root <소스 루트>] [--method <핸들러 메서드>]
python3 "$CLAUDE_PLUGIN_ROOT"/skills/find-external-calls/cli.py --file <Java 파일 경로> --method createOrder --include-di-analysis
```

## Arguments

- `--file`: 분석할 Java 파일 경로 (필수)
- `--method`: 특정 핸들러 메서드(API 엔드포인트) 하나로 외부 호출을 필터링 (선택, 미지정 시 전체 메서드).
  지정 시 산출물 파일명에 `_{method}` 접미사가 붙습니다 (예: `OrderController_createOrder.json`)
- `--src-root`: 소스 루트 디렉토리 (선택, 미지정 시 자동 탐지)
- `--include-di-analysis`: DI 기반 의존성 분석 포함 (absorbed from analyze-mock-targets)

## Output

```json
{
  "class": "CouponEnablerAPICallController",
  "package": "com.example.demo.api.controller",
  "files_analyzed": [
    {"class": "CouponEnablerAPICallController", "depth": 0, "external_calls_found": 1},
    {"class": "B2CService", "depth": 1, "external_calls_found": 2}
  ],
  "max_depth_traversed": 1,
  "external_calls": [
    {
      "type": "CouponEnablerUnionAdaptor",
      "pattern": "new_instance",
      "location": {"method": "pinSellComplete", "discovered_in": "CouponEnablerAPICallController", "discovered_depth": 0},
      "wiremock_applicable": true,
      "wiremock_strategy": "CONFIRMED HTTP via call chain: CouponEnablerUnionAdaptor. Override URL properties [POSA_SERVER_URL] to point to WireMock server."
    },
    {
      "type": "CASAdapter",
      "pattern": "static_call",
      "location": {"method": "regCouponConfirmationProcess", "discovered_in": "B2CService", "discovered_depth": 1},
      "url_source": "property",
      "wiremock_applicable": true,
      "wiremock_strategy": "CONFIRMED HTTP via call chain: CASAdapter. url_source: property — override URL properties [CASURL] to point to WireMock server."
    },
    {
      "type": "PaymentClient",
      "pattern": "di_component",
      "variable_name": "paymentClient",
      "methods_called": ["requestPayment"],
      "location": {"method": "createOrder", "discovered_in": "OrderController", "discovered_depth": 0},
      "url_source": "property",
      "mockable_with_di": true,
      "wiremock_applicable": true,
      "wiremock_strategy": "CONFIRMED HTTP via call chain: PaymentClient. url_source: property — override URL properties [payment.api.url] to point to WireMock server."
    }
  ]
}
```

### DI 분석 출력 (`--include-di-analysis`)

메인 출력 뒤에 `--- DI Dependencies ---` 구분선과 함께 DI 의존성 분류가 출력됩니다.

```json
{
  "class": "OrderController",
  "dependencies": [
    {"type": "OrderService", "is_interface": false, "depth": 0,
     "test_strategy": "use_real_bean",
     "strategy_note": "OrderService 은(는) 내부 컴포넌트 — 실제 bean 으로 동작시킨다 (mock 금지)."},
    {"type": "PaymentClient", "is_interface": false, "depth": 0,
     "test_strategy": "stub_via_wiremock",
     "strategy_note": "PaymentClient 은(는) 외부 연동 후보 — bean 을 mock 하지 말 것. 이 타입이 호출하는 외부 HTTP 를 WireMock 으로 스텁하고, URL 프로퍼티(@Value 키)를 WireMock 서버 주소로 오버라이드한다. ..."}
  ],
  "strategy_summary": {
    "stub_via_wiremock": ["PaymentClient"],
    "use_real_bean": ["OrderService", "PartnerService", "OrderMapper"],
    "verify_via_broker_or_consumer": ["KafkaTemplate"]
  },
  "mock_summary": {
    "must_mock": ["PaymentClient"],
    "real": ["OrderService", "PartnerService", "OrderMapper", "KafkaTemplate"]
  }
}
```

- `is_interface`: 타입의 **실제 선언**(class/interface)을 소스에서 읽어 판정
- `test_strategy` 값은 블랙박스 원칙과 1:1 대응한다:
  - `stub_via_wiremock`: 외부 HTTP 연동 후보 DI 컴포넌트(`*Client`/`*Adapter`/`RestTemplate` 등).
    **bean 자체를 mock 하라는 뜻이 아니다** — 해당 컴포넌트가 호출하는 외부 HTTP 를
    WireMock 으로 스텁하고 URL 프로퍼티를 오버라이드한다. 실제 HTTP 사용 여부·프로퍼티 키는
    메인 출력 `external_calls`의 `deep_inspection`으로 확인한다.
  - `use_real_bean`: 내부 컴포넌트(Service/Mapper/Repository 등) — 실제 bean 으로 동작시킨다.
  - `verify_via_broker_or_consumer`: 이벤트/메시지 퍼블리셔 DI 타입
    (`KafkaTemplate`/`RabbitTemplate`/`JmsTemplate`/`SqsTemplate`/`StreamBridge`/
    `ApplicationEventPublisher` 등). **WireMock 대상이 아니다** — event_publish 계약대로
    실제(또는 임베디드/Testcontainers) 브로커를 띄우고 **테스트 컨슈머로 발행 페이로드를
    단언**한다 (generate-tests 테스트 유의미성 규칙 (8)). 토픽/목적지는 메인 출력
    `external_calls`의 event_publish 항목(`event_channel`)으로 확인한다.
- **[deprecated] 하위 호환 별칭**: 이미 배포된 소비자를 위해 구 스키마 필드를 새 값에서
  유도해 병기한다 — 의존성 항목의 `mock_recommendation`(`stub_via_wiremock`→`MOCK`,
  `use_real_bean`/`verify_via_broker_or_consumer`→`REAL`)과
  `mock_summary.{must_mock, real}`(`must_mock` = `strategy_summary.stub_via_wiremock`,
  `real` = 나머지 전부). `MOCK` 은 "이 연동의 외부 HTTP 를 WireMock 으로 대체"라는
  뜻으로만 읽어야 하며 **bean mocking 지시가 아니다.** 신규 소비자는
  `test_strategy`/`strategy_summary` 를 사용한다.

### 탐지 패턴 (`pattern`)

- `new_instance`: 메서드 본문에서 `new SomeAdapter()`로 직접 생성하는 외부 어댑터
- `static_call`: `SomeClient.method(...)` 형태의 static 외부 호출
- `http_client`: HTTP 클라이언트 클래스 직접 생성 (`HttpURLConnection`, `OkHttpClient` 등)
- `di_component`: DI로 주입받은 외부 컴포넌트 (`*Client`/`*Adapter`/`RestTemplate` 등) —
  내부에서 RestTemplate/WebClient/HttpClient 호출 여부를 deep inspection으로 확인
- `event_publish`: 이벤트/메시지 **발행** (Kafka·AMQP·JMS·Spring ApplicationEvent) — HTTP가
  아니므로 WireMock 대상이 아니다. 아래 "이벤트 발행" 절 참조

### 이벤트 발행 (`event_publish`) — HTTP가 아닌 최대 부수효과

`KafkaTemplate`, `ApplicationEventPublisher`, `RabbitTemplate`, `JmsTemplate`, `StreamBridge`,
`SqsTemplate`, 그리고 `*EventPublisher`/`*Producer`/`*Emitter` 계열 래퍼에 대한 발행 호출
(`send`, `publish`, `publishEvent`, `convertAndSend`, `emit` …)을 수집한다.

POST 요청의 **가장 큰 관측 가능한 부수효과**가 이벤트 발행인 API가 흔하다. 이 연동을 놓치면
"이벤트 패키지 LINE 커버리지 100% / 단언 0건"인 무의미한 테스트가 만들어진다.

출력 필드:

| 필드 | 의미 |
|------|------|
| `integration_kind` | `event` (HTTP 연동은 `http`) |
| `event_channel` | 토픽/목적지 또는 이벤트 클래스명 (예: `diary.created`, `DiaryIndexedEvent`) |
| `event_channel_source` | `literal` \| `constant` \| `property`(=`@Value` 키) \| `event_class` \| `unknown` |
| `event_payload_type` | 발행 페이로드 타입 (제네릭 인자 또는 `new Xxx(...)`에서 추출) |
| `event_verification` | 블랙박스 테스트에서 검증하는 방법 |
| `wiremock_applicable` | 항상 `false` (HTTP 아님) |

최상위 출력에 함께 나오는 항목:

- `event_publishes`: `event_publish` 호출만 모은 목록
- `event_listeners`: 프로젝트 전역에서 찾은 컨슈머(`@KafkaListener`, `@TransactionalEventListener`,
  `@EventListener`, `@RabbitListener`, `@JmsListener` …) — **페이로드를 단언할 지점**
- `event_verification_required: true` + `event_note` — 발행이 하나라도 있으면 설정됨

**검증 규칙 (generate-tests와 동일)**: 브로커 발행은 테스트 전용 컨슈머로 구독하여 **페이로드
필드를 단언**한다. in-process `ApplicationEvent`는 out-of-process에서 직접 관측할 수 없으므로,
리스너가 만들어내는 관측 가능한 결과(DB row, 외부 호출, 하위 메시지)를 단언한다.
"발행됐다"만 확인하고 페이로드를 단언하지 않으면 회귀를 잡지 못한다.

### URL 출처 판정 (`url_source`)

- `property`: URL이 `@Value("${...}")` 또는 `getProperty(...)` 프로퍼티에서 옴 →
  `deep_inspection.url_properties`의 키를 WireMock URL로 재정의
- `hardcoded`: URL이 소스에 하드코딩된 리터럴 (`deep_inspection.hardcoded_urls`) →
  **프로퍼티 재정의 불가**. 스텁 전략: ① 호출부가 예외를 무시하는지
  (`deep_inspection.swallows_exceptions`) 확인 — 무시하면 스텁 없이도 테스트 가능,
  ② DNS/hosts 또는 HTTP 프록시로 WireMock 리다이렉트, ③ `@Value` 프로퍼티로 리팩터링
- `property+hardcoded`: 둘 다 발견됨 (프로퍼티 키 우선 재정의, 하드코딩 부분은 별도 처리)
- `unknown`: HTTP 사용은 확인됐으나 URL 출처를 찾지 못함 → 구현을 수동 추적

### WireMock 전략 판단 기준

- `wiremock_applicable: true` + `deep_inspection.uses_http: true` → HTTP 호출 확인됨, WireMock으로 대체 가능
- `deep_inspection.url_properties` → WireMock으로 리다이렉트할 URL 프로퍼티 키 목록
- `deep_inspection.hardcoded_urls` → 하드코딩 URL 리터럴 목록 (프로퍼티 재정의 불가)
- `deep_inspection.swallows_exceptions` → 외부 호출 실패를 삼키는 catch 블록 존재 여부
- `deep_inspection.bypass_patterns` → 서버 측 bypass 메커니즘 (ROAD_RUNNER 등)
- `deep_inspection.call_chain` → 외부 호출까지의 클래스 체인 (예: ErpAdaptor → ApimService → Apim)

**Important**: Black-Box 테스트에서는 `mockStatic()`, `MockedConstruction<T>`, `@MockBean` 등 내부 모킹을 사용하지 않는다.

### 응답 스키마 추출 (Response Schema Extraction)

WireMock stub의 `jsonBody`를 정확하게 구성하기 위해, 외부 호출의 **응답 파싱 코드**를 역추적하여
서버가 기대하는 응답 필드명과 타입을 추출합니다.

**추출 방법**: deep inspection에서 call chain 마지막 클래스의 HTTP 응답 처리 코드를 분석합니다.
- `resp.getString("FIELD")`, `resp.get("FIELD")`, `resp.optString("FIELD")` 패턴 탐색
- `resp.has("FIELD")` 존재 체크 → 필수 필드로 분류
- `.endsWith("0000")`, `.substring(length-4)` 등 값 형식 힌트 → 예시 값 제안

**Output에 추가되는 필드**:
```json
{
  "response_schema": {
    "required_fields": [
      {"name": "RESPCODE", "type": "String", "format_hint": "ends_with_0000", "example": "00000000"},
      {"name": "RESPMSG", "type": "String", "example": "SUCCESS"},
      {"name": "ACCESS_TOKEN", "type": "String"}
    ],
    "conditional_fields": [
      {"name": "USIM_ICCID_NO", "condition": "RESPCODE.endsWith('0000')", "type": "String"},
      {"name": "IMEI", "condition": "RESPCODE.endsWith('0000')", "type": "String"}
    ],
    "source_file": "ExtAuthHttpConnection.java",
    "parse_method": "urlConn"
  }
}
```

**WireMock stub 작성 시 이 필드를 참조하여**:
- `required_fields`의 모든 필드를 stub `jsonBody`에 포함합니다.
- `format_hint`가 있으면 해당 형식을 충족하는 값을 사용합니다.
- `conditional_fields`는 성공 시나리오 stub에 포함하고, 에러 시나리오에서는 제외합니다.
