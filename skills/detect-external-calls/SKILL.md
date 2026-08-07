---
name: detect-external-calls
description: >
  Java Controller 파일과 그 DI 의존성 체인(Service → SubService → ...)을 재귀 탐색하여
  non-DI 외부 연동 호출(new 인스턴스, static 호출, 직접 HTTP 클라이언트)을 전부 수집합니다.
  각 외부 호출에 대해 deep inspection으로 HTTP 사용 여부, URL 프로퍼티, bypass 패턴까지 추적합니다.
  --include-di-analysis 옵션으로 DI 기반 의존성 분석(analyze-mock-targets 기능)도 통합 수행합니다.
---

# Detect External Calls (Recursive + DI Analysis)

Controller 파일을 입력하면 DI 의존성 체인을 재귀적으로 따라가면서
각 파일의 non-DI 외부 연동 호출을 전부 수집합니다.

- depth 0: Controller 자체의 static/new 외부 호출
- depth 1+: Service → SubService → ... 재귀 탐색 (MAX_DEPTH=10)
- Deep Inspection: 각 외부 타입의 소스를 추적하여 HTTP 사용 여부, URL 프로퍼티, bypass 패턴 확인
- DI Analysis: `--include-di-analysis`로 DI 기반 의존성 분류 (MOCK/REAL 추천) 포함

## Usage

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/detect-external-calls/main.py --file <Java 파일 경로> [--src-root <소스 루트>]
python3 "$CLAUDE_PLUGIN_ROOT"/skills/detect-external-calls/main.py --file <Java 파일 경로> --include-di-analysis
```

## Arguments

- `file`: 분석할 Java 파일 경로 (필수)
- `src-root`: 소스 루트 디렉토리 (선택, 미지정 시 자동 탐지)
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
      "wiremock_applicable": true,
      "wiremock_strategy": "CONFIRMED HTTP via call chain: CASAdapter. Override URL properties [CASURL] to point to WireMock server."
    }
  ]
}
```

### WireMock 전략 판단 기준

- `wiremock_applicable: true` + `deep_inspection.uses_http: true` → HTTP 호출 확인됨, WireMock으로 대체 가능
- `deep_inspection.url_properties` → WireMock으로 리다이렉트할 URL 프로퍼티 키 목록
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
