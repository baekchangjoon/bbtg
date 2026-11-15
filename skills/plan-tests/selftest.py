#!/usr/bin/env python3
"""plan-tests 단위 셀프테스트 (S5 / C3 / C4 / C8).

실행: python3 skills/plan-tests/selftest.py
"""
from __future__ import annotations

import importlib.util
import sys
import tempfile
from pathlib import Path

_SKILL_DIR = Path(__file__).resolve().parent


def _load():
    spec = importlib.util.spec_from_file_location("pt_cli", _SKILL_DIR / "cli.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["pt_cli"] = mod
    spec.loader.exec_module(mod)
    return mod


pt = _load()
_results = []


def check(name, actual, expected):
    _results.append((name, actual == expected, actual, expected))


def _java(tmp: Path, rel: str, body: str) -> Path:
    f = tmp / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(body, encoding="utf-8")
    return f


tmp = Path(tempfile.mkdtemp())
(tmp / "pom.xml").write_text("<project/>", encoding="utf-8")  # 프로젝트 루트 마커
src = tmp / "src" / "main" / "java" / "com" / "example"

# ---------------------------------------------------------------------------
# C4: 중첩 static 클래스 필드를 바깥 DTO 필드로 오수집하면 안 된다
# ---------------------------------------------------------------------------
dto = _java(src, "model/SignupRequest.java", '''
package com.example.model;

public class SignupRequest {

    @NotBlank
    @Size(min = 4, max = 20)
    private String userId;

    @NotNull
    private Integer age;

    public static class Inner {
        @NotBlank
        private String innerOnly;
    }

    public String getUserId() { return userId; }
}
''')
constraints = pt._parse_validation_constraints(dto)
fields = sorted({c["field"] for c in constraints})
check("C4 중첩 클래스 필드 제외", fields, ["age", "userId"])
check("C4 제약 건수(userId 2 + age 1)", len(constraints), 3)

# ---------------------------------------------------------------------------
# S5: 제약 → 케이스 매핑 (위반 1건당 1케이스)
# ---------------------------------------------------------------------------
size_cases = pt._constraint_cases(
    {"annotation": "Size", "args": "min = 4, max = 20", "field": "userId"})
check("S5 @Size는 tooLong/tooShort 2건", sorted(c[3] for c in size_cases),
      ["tooLong", "tooShort"])
check("S5 @NotNull은 1건",
      len(pt._constraint_cases({"annotation": "NotNull", "args": "", "field": "x"})), 1)
check("S5 @Min 경계 밖 1건",
      [c[3] for c in pt._constraint_cases(
          {"annotation": "Min", "args": "19", "field": "age"})], ["belowMin"])
check("S5 @Pattern 1건",
      [c[3] for c in pt._constraint_cases(
          {"annotation": "Pattern", "args": 'regexp = "^01."', "field": "p"})],
      ["badPattern"])

# ---------------------------------------------------------------------------
# C8: @Valid 적용 여부는 **이 엔드포인트의 핸들러** 기준으로 판정해야 한다
# ---------------------------------------------------------------------------
_java(src, "controller/SignupController.java", '''
package com.example.controller;

@RestController
public class SignupController {

    @PostMapping("/legacy")
    public String legacy(@RequestBody SignupRequest request) {
        return legacyService.legacySignup(request);
    }

    @PostMapping("/v2")
    public String v2(@Valid @RequestBody SignupRequest request) {
        return signupService.signupV2(request);
    }
}
''')
check("C8 @Valid 있는 핸들러 → enforced",
      pt._validation_enforced(src, {"SignupRequest"}, "signupV2"), "enforced")
check("C8 다른 엔드포인트에만 @Valid → 이 API는 not_enforced",
      pt._validation_enforced(src, {"SignupRequest"}, "legacySignup"), "not_enforced")
check("C8 핸들러를 못 찾으면 unknown",
      pt._validation_enforced(src, {"SignupRequest"}, "noSuchMethod"), "unknown")

# ---------------------------------------------------------------------------
# C3: DTO 후보 선정에서 `or True` 죽은 코드 제거 — dto_vars 매칭이 우선한다
# ---------------------------------------------------------------------------
svc = _java(src, "service/SignupService.java", '''
package com.example.service;

@Service
public class SignupService {
    public String signupV2(SignupRequest request, AuditContext ctx) {
        return "ok";
    }
}
''')
sig = pt._method_parameter_types(str(svc), "signupV2")
check("C3 시그니처 파라미터 타입 추출",
      {k: v for k, v in sig.items()}, {"request": "SignupRequest", "ctx": "AuditContext"})

cases, warns = pt.collect_bean_validation_cases(
    str(svc), "signupV2", [{"name": "userId", "dto": "request"}])
owners = {c["source"].split("(")[1].split(".")[0] for c in cases}
check("C3 collect-key-params가 지목한 DTO만 사용", owners, {"SignupRequest"})
check("C3 AuditContext(무관 DTO)는 제외", any("AuditContext" in c["source"] for c in cases),
      False)
check("S5 케이스가 생성됨", len(cases) > 0, True)
check("경고는 정확히 1건", len(warns), 1)


# ---------------------------------------------------------------------------
# D1: find-external-calls의 event_publish 항목은 deep_inspection이 **null**이다.
#     ec.get("deep_inspection", {})는 키가 있고 값이 None이면 None을 돌려주므로
#     뒤이은 .get()이 AttributeError로 죽었다 (Kafka/이벤트 프로젝트 전부 Step 2 차단).
# ---------------------------------------------------------------------------
event_call = {
    "type": "ApplicationEventPublisher",
    "pattern": "event_publish",
    "methods_called": ["publishEvent"],
    "wiremock_applicable": False,
    "deep_inspection": None,               # ← 실물 아티팩트와 동일
    "integration_kind": "event",
    "event_channel": "DiaryCreatedEvent",
    "event_payload_type": "DiaryCreatedEvent",
    "event_verification": "리스너의 관측 가능한 결과를 단언하라",
}
d1_warnings = pt._external_call_warnings(event_call)   # 예전에는 여기서 AttributeError
check("D1 deep_inspection=null이어도 크래시하지 않음", len(d1_warnings), 1)
check("D1 이벤트 발행은 '이벤트 발행 검증' 카테고리",
      d1_warnings[0]["category"], "이벤트 발행 검증")
check("D1 채널명이 메시지에 포함", "DiaryCreatedEvent" in d1_warnings[0]["message"], True)

check("D1 deep_inspection 키 자체가 없어도 안전",
      len(pt._external_call_warnings(
          {"type": "Apim", "pattern": "new_instance", "methods_called": ["send"]})), 1)

http_call = {
    "type": "Apim", "pattern": "new_instance", "methods_called": ["send"],
    "wiremock_applicable": True,
    "deep_inspection": {"bypass_patterns": ["ROAD_RUNNER=Y"],
                        "url_properties": ["APIM.HOST"]},
}
d1_http = pt._external_call_warnings(http_call)
check("D1 HTTP 연동은 '외부 연동 전략' 카테고리", d1_http[0]["category"], "외부 연동 전략")
check("D1 bypass/URL 프로퍼티가 메시지에 보존",
      ("ROAD_RUNNER=Y" in d1_http[0]["message"]
       and "APIM.HOST" in d1_http[0]["message"]), True)

check("D1 deep_inspection이 리스트 등 비-dict여도 방어",
      len(pt._external_call_warnings(
          {"type": "X", "pattern": "static_call", "methods_called": ["f"],
           "deep_inspection": []})), 1)

# ---------------------------------------------------------------------------
# D2: Java record DTO 컴포넌트의 Bean Validation 제약
# ---------------------------------------------------------------------------
rec = _java(src, "dto/CreateDiaryRequest.java", '''
package com.example.dto;

import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;

public record CreateDiaryRequest(
        @NotBlank String userId,
        @NotBlank String title,
        @NotNull @Min(1) @Max(10) Integer energyScore
) {}
''')
rec_constraints = pt._parse_validation_constraints(rec)
check("D2 record 컴포넌트 필드 수집",
      sorted({c["field"] for c in rec_constraints}),
      ["energyScore", "title", "userId"])
check("D2 record 제약 건수(NotBlank x2 + NotNull/Min/Max)", len(rec_constraints), 5)
check("D2 energyScore 어노테이션",
      sorted(c["annotation"] for c in rec_constraints if c["field"] == "energyScore"),
      ["Max", "Min", "NotNull"])
check("D2 @Min(1) 인자 보존",
      [c["args"] for c in rec_constraints
       if c["field"] == "energyScore" and c["annotation"] == "Min"], ["1"])

rec_cases = []
for c in rec_constraints:
    rec_cases.extend(pt._constraint_cases(c))
check("D2 record에서 invalidInput 케이스가 생성됨(0건이 아님)", len(rec_cases) >= 5, True)

# 한 줄 record + 제네릭/중첩 @Valid
rec2 = _java(src, "dto/BulkRequest.java", '''
package com.example.dto;
public record BulkRequest(@NotBlank String batchId, @Valid List<CreateDiaryRequest> items) {}
''')
rec2_constraints = pt._parse_validation_constraints(rec2)
check("D2 한 줄 record + 제네릭 컴포넌트 파싱",
      sorted((c["field"], c["annotation"]) for c in rec2_constraints),
      [("batchId", "NotBlank"), ("items", "Valid")])
check("D2 @Valid 중첩 타입은 제네릭 인자에서 추출",
      [c.get("nested_type") for c in rec2_constraints if c["annotation"] == "Valid"],
      ["CreateDiaryRequest"])

# 클래스형 DTO는 회귀 없이 그대로 동작해야 한다 (record 파싱이 오염시키지 않는다)
check("D2 클래스형 DTO 회귀 없음",
      sorted({c["field"] for c in pt._parse_validation_constraints(dto)}),
      ["age", "userId"])

# ---------------------------------------------------------------------------
# D8: collect-key-params 원본 JSON을 key-params/ 에 저장한다
#     (generate-tests Step 2-B의 --params-json 경로를 만드는 주체가 없었다)
# ---------------------------------------------------------------------------
d8_out = tmp / "artifacts" / "test-plan"
check("D8 기본 key-params 디렉토리는 output의 형제",
      pt._key_params_dir(str(d8_out)).name, "key-params")
check("D8 기본 key-params 디렉토리 부모 일치",
      pt._key_params_dir(str(d8_out)).parent, d8_out.parent)
saved = pt._save_key_params({"class": "DiaryService", "parameters": []},
                            str(d8_out), None, "DiaryService", "create")
check("D8 파일이 실제로 생성됨", saved.exists(), True)
check("D8 파일명 규칙", saved.name, "DiaryService_create.json")
check("D8 내용이 collect-key-params 원본 그대로",
      __import__("json").loads(saved.read_text(encoding="utf-8"))["class"], "DiaryService")


# ---------------------------------------------------------------------------
# B1: HTTP 메서드 감지 — 파일 전체 첫 매핑 어노테이션이 아니라 **대상 핸들러**의
#     어노테이션을 봐야 한다. Service 파일에서 출발하면 그 서비스 메서드를 호출하는
#     컨트롤러 핸들러를 찾아 그 핸들러의 @GetMapping/@PostMapping을 읽는다.
#     (예전에는 컨트롤러 파일의 첫 @PostMapping을 집어 @GetMapping 핸들러를 POST로 판정)
# ---------------------------------------------------------------------------
b1 = Path(tempfile.mkdtemp())
(b1 / "pom.xml").write_text("<project/>", encoding="utf-8")
b1_src = b1 / "src" / "main" / "java" / "com" / "example"


def _b1_java(rel: str, body: str) -> Path:
    f = b1_src / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(body, encoding="utf-8")
    return f


b1_svc = _b1_java("service/OrderService.java", '''
package com.example.service;

@Service
public class OrderService {
    public OrderModel createOrder(String phone, OrderRequest request) { return null; }
    public OrderModel getOrderDetail(String orderId) { return null; }
    public OrderModel updateOrder(String orderId) { return null; }
}
''')
b1_ctrl = _b1_java("controller/OrderController.java", '''
package com.example.controller;

@RestController
@RequestMapping("/order")
public class OrderController {

    private final OrderService orderService;

    @PostMapping("/create")
    public ResponseEntity<Map<String, Object>> createOrder(@RequestBody OrderRequest orderRequest) {
        var order = orderService.createOrder("p", orderRequest);
        return ResponseEntity.ok(Map.of());
    }

    @GetMapping("/detail")
    public ResponseEntity<Map<String, Object>> getOrderDetail(HttpServletRequest request) {
        String orderId = request.getParameter("order_id");
        var order = orderService.getOrderDetail(orderId);
        if (order == null) {
            return ResponseEntity.ok(Map.of());
        }
        return ResponseEntity.ok(Map.of());
    }

    @RequestMapping(value = "/update",
            method = RequestMethod.PUT)
    public ResponseEntity<Map<String, Object>> updateOrder(HttpServletRequest request) {
        var order = orderService.updateOrder(request.getParameter("order_id"));
        return ResponseEntity.ok(Map.of());
    }
}
''')

check("B1 Service 파일 → @GetMapping 핸들러는 GET",
      pt._detect_http_method(str(b1_svc), "getOrderDetail"), "GET")
check("B1 Service 파일 → @PostMapping 핸들러는 POST (회귀 없음)",
      pt._detect_http_method(str(b1_svc), "createOrder"), "POST")
check("B1 Service 파일 → @RequestMapping(method=PUT) 멀티라인도 PUT",
      pt._detect_http_method(str(b1_svc), "updateOrder"), "PUT")
check("B1 Controller 파일 직접 지정 → 파일 앞의 @PostMapping에 오염되지 않고 GET",
      pt._detect_http_method(str(b1_ctrl), "getOrderDetail"), "GET")
check("B1 아무 매핑도 못 찾으면 기본 POST",
      pt._detect_http_method(str(b1_svc), "noSuchMethod"), "POST")


# ---------------------------------------------------------------------------
# B2: 상태값 동등 비교 + 조기 return 분기를 테스트 케이스로 도출해야 한다.
#     예: OrderService.getOrderDetail의
#         `if (order != null && "CANCELLED".equals(order.get("STATUS"))) return null;`
#     collect-test-scenarios가 throw 있는 분기만 시나리오로 만들어 이 분기가 계획에서
#     통째로 빠졌다. (과잉 일반화 금지: 상태값 동등 비교 + 조기 return일 때만 낸다)
# ---------------------------------------------------------------------------
def _load_scenarios_module():
    sys.path.insert(0, str(_SKILL_DIR.parent))   # skills/ (common_lib import용)
    spec = importlib.util.spec_from_file_location(
        "cts_scenarios",
        _SKILL_DIR / "lib" / "collect-test-scenarios" / "scripts" / "collect_scenarios.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["cts_scenarios"] = mod
    spec.loader.exec_module(mod)
    return mod


cts = _load_scenarios_module()

_b2_early_return = {
    "condition_text": 'order != null && "CANCELLED".equals(order.get("STATUS"))',
    "has_throw": False,
    "throw_info": None,
    "consequence_text": "{\n    return null;\n}",
    "source_method": "getOrderDetail",
}
b2_scenarios = cts._build_scenarios_from_if_conditions([_b2_early_return], "getOrderDetail")
check("B2 상태값 동등 비교 + 조기 return → 시나리오 1건", len(b2_scenarios), 1)
if b2_scenarios:
    check("B2 분기 진입 케이스 타입은 happyPath", b2_scenarios[0]["type"], "happyPath")
    check("B2 분기값(CANCELLED)이 description에 보존",
          "CANCELLED" in b2_scenarios[0]["description"], True)
    check("B2 source는 early_return", b2_scenarios[0]["source"], "early_return")
    check("B2 조건식 보존", b2_scenarios[0].get("condition"),
          _b2_early_return["condition_text"])

# 과잉 일반화 방지: 아래 형태는 여전히 시나리오를 만들지 않는다
check("B2 조기 return 없는 상태값 비교는 제외",
      len(cts._build_scenarios_from_if_conditions([{
          "condition_text": '"CANCELLED".equals(order.get("STATUS"))',
          "has_throw": False, "throw_info": None,
          "consequence_text": '{\n    log.info("cancelled");\n}',
      }], "m")), 0)
check("B2 상태값 비교 없는 조기 return(null 체크)은 제외",
      len(cts._build_scenarios_from_if_conditions([{
          "condition_text": "order == null",
          "has_throw": False, "throw_info": None,
          "consequence_text": "{\n    return null;\n}",
      }], "m")), 0)

# throw 분기 처리는 회귀 없이 그대로 동작
b2_throw = cts._build_scenarios_from_if_conditions([{
    "condition_text": "orderId == null",
    "has_throw": True,
    "throw_info": {"exception_type": "IllegalArgumentException",
                   "arguments": ['"2010"']},
    "consequence_text": '{\n    throw new IllegalArgumentException("2010");\n}',
}], "getOrderDetail")
check("B2 throw 분기 회귀 없음(1건)", len(b2_throw), 1)
check("B2 throw 분기 에러코드 보존", b2_throw[0].get("error_code"), "2010")


# ---------------------------------------------------------------------------
# B4: key-params 계약 확장 — 서비스 파라미터명 → 컨트롤러 HTTP 파라미터명 매핑.
#     mutate-red-params가 서비스 시그니처 이름(orderId)으로 스니펫을 만들면 실제
#     쿼리 파라미터명(order_id)과 불일치한다. plan-tests가 컨트롤러 핸들러에서
#     request.getParameter/@RequestParam/@PathVariable 이름을 해석해 넘겨준다.
# ---------------------------------------------------------------------------
check("B4 getParameter 이름 매핑 (orderId → order_id)",
      pt._resolve_http_param_names(str(b1_svc), "getOrderDetail", ["orderId"]),
      {"orderId": "order_id"})

b4_svc = _b1_java("service/SearchService.java", '''
package com.example.service;

@Service
public class SearchService {
    public String search(String keyword, String page) { return "ok"; }
}
''')
_b1_java("controller/SearchController.java", '''
package com.example.controller;

@RestController
public class SearchController {

    private final SearchService searchService;

    @GetMapping("/search")
    public String searchHandler(@RequestParam("q_text") String query,
                                @RequestParam String page) {
        return searchService.search(query, page);
    }
}
''')
check("B4 @RequestParam(명시/생략) 이름 매핑",
      pt._resolve_http_param_names(str(b4_svc), "search", ["keyword", "page"]),
      {"keyword": "q_text", "page": "page"})
check("B4 핸들러를 못 찾으면 빈 매핑",
      pt._resolve_http_param_names(str(b1_svc), "noSuchMethod", ["x"]), {})


# ---------------------------------------------------------------------------
# R1: _caller_handler_http_method — @RequestParam("q_text")처럼 괄호 든 파라미터
#     어노테이션이 있으면 로컬 시그니처 정규식([^)]*)이 매치 실패해 POST로
#     폴백했다. _METHOD_SIG_RE(1단계 중첩 괄호 허용)를 재사용해야 한다.
# ---------------------------------------------------------------------------
check("R1 괄호 든 @RequestParam 핸들러에서도 GET 감지",
      pt._detect_http_method(str(b4_svc), "search"), "GET")

# ---------------------------------------------------------------------------
# R2: _resolve_http_param_names — 서비스 파일 자신에 this.xxx() 위임 메서드가
#     있으면 자기 파일 후보만 채택하고 컨트롤러 탐색을 건너뛰어 {}를 반환했다.
#     매핑이 실제로 나온 후보를 채택해야 한다.
# ---------------------------------------------------------------------------
b4_delegate_svc = _b1_java("service/LegacySearchService.java", '''
package com.example.service;

@Service
public class LegacySearchService {

    public String searchLegacy(String keyword, String page) {
        return this.search(keyword, page);
    }

    public String search(String keyword, String page) { return "ok"; }
}
''')
check("R2 자기 파일 위임(this.search) 후보가 있어도 컨트롤러 매핑 해석",
      pt._resolve_http_param_names(str(b4_delegate_svc), "search",
                                   ["keyword", "page"]),
      {"keyword": "q_text", "page": "page"})

# ---------------------------------------------------------------------------
# R5/R6: depth=2 병합 dedup — early_return 시나리오의 키 (None, 200, None)가
#     generic happyPath와 충돌해 탈락했고, source 마커도 service: 태그로
#     덮어써졌다. happyPath는 조건식 기준으로 별도 dedup하고 early_return
#     마커는 보존해야 한다.
# ---------------------------------------------------------------------------
b5 = Path(tempfile.mkdtemp())
(b5 / "pom.xml").write_text("<project/>", encoding="utf-8")
b5_src = b5 / "src" / "main" / "java" / "com" / "example"


def _b5_java(rel: str, body: str) -> Path:
    f = b5_src / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(body, encoding="utf-8")
    return f


b5_ctrl = _b5_java("controller/OrderController.java", '''
package com.example.controller;

@RestController
@RequestMapping("/order")
public class OrderController {

    private final OrderService orderService;

    @GetMapping("/detail")
    public ResponseEntity<Map<String, Object>> getOrderDetail(HttpServletRequest request) {
        String orderId = request.getParameter("order_id");
        var order = orderService.getOrderDetail(orderId);
        if (order == null) {
            return ResponseEntity.ok(Map.of());
        }
        return ResponseEntity.ok(Map.of());
    }
}
''')
_b5_java("service/OrderService.java", '''
package com.example.service;

@Service
public class OrderService {

    private final OrderMapper orderMapper;

    public OrderModel getOrderDetail(String orderId) {
        if (orderId == null) {
            throw new IllegalArgumentException("2010");
        }
        var order = orderMapper.findByOrderId(orderId);
        if (order != null && "CANCELLED".equals(order.get("STATUS"))) {
            return null;
        }
        return OrderModel.fromRow(order);
    }
}
''')

b5_scen = cts.collect_scenarios(str(b5_ctrl), "getOrderDetail", "GET",
                                project_root=str(b5), depth=2)
b5_early = [s for s in b5_scen if s.get("source") == "early_return"]
check("R5 depth=2에서 CANCELLED 조기 return 분기 생존", len(b5_early), 1)
if b5_early:
    check("R6 early_return 마커 보존(service 태그로 덮어쓰지 않음)",
          b5_early[0]["source"], "early_return")
    check("R5 CANCELLED 조건식 보존",
          "CANCELLED" in b5_early[0].get("condition", ""), True)
check("R5 throw 분기(2010)는 회귀 없이 생존",
      any(s.get("error_code") == "2010" for s in b5_scen), True)

# R6: 최종 산출물(test_scenarios) 레벨에서도 early_return 마커가 보여야 한다
_norm = pt._normalize_scenarios_output({"scenarios": [
    {"type": "happyPath", "description": "조기 return 분기",
     "source": "early_return",
     "condition": '"CANCELLED".equals(order.get("STATUS"))'},
    {"type": "errorPath", "description": "err", "exception_type": "E",
     "expected_status": 500},
]}, "getOrderDetail")
check("R6 business_branches에 source(early_return) 전파",
      _norm["test_scenarios"]["business_branches"][0].get("source"),
      "early_return")
check("R6 exception_paths 회귀 없음",
      len(_norm["test_scenarios"]["exception_paths"]), 1)

# ---------------------------------------------------------------------------
# R13: _extract_validation_hints 패턴 4 — ([^)]+)가 중첩 괄호에서 잘려
#     order.get("STATUS" 같은 깨진 field를 만들었다. 1단계 중첩을 허용해야 한다.
# ---------------------------------------------------------------------------
_r13_hints = cts._extract_validation_hints(
    'order != null && "CANCELLED".equals(order.get("STATUS"))')
_r13_sv = [h for h in _r13_hints if h.get("hint") == "state_value"]
check("R13 패턴4 중첩 괄호 field 완전 추출",
      _r13_sv[0]["field"] if _r13_sv else None, 'order.get("STATUS")')


# ---------------------------------------------------------------------------
# E1: DB 조회 결과 null 검사의 "방향" — `조회결과 != null → throw`는 "중복 존재 시
#     에러"(happy = 미존재), `== null → throw`는 "미존재 시 에러"(happy = 존재)다.
#     예전에는 방향과 무관하게 errorPath_{param}_noData("데이터 없음 → 예외")만 내서
#     OrderService.createOrder(existing != null → 3011)의 케이스 방향이 정반대였다.
#     (GPT 독푸딩 2회 + Claude 파이프라인 독푸딩 동일 지적)
# ---------------------------------------------------------------------------
import json as _json
import os as _os
import subprocess as _subprocess


def _e1_params(result_check):
    reason = {"type": "DB_WHERE", "location": "createOrder", "depth": 1,
              "detail": "orderMapper.findByGiftNo(...)"}
    if result_check:
        reason["result_check"] = result_check
    return [{"name": "giftNo", "impact": "RED", "reasons": [reason]}]


_e1_dup = pt.build_required_test_cases(_e1_params("throw_if_present"), {})
check("E1 존재 검사(!= null → throw) → duplicate 케이스",
      [tc["id"] for tc in _e1_dup], ["errorPath_giftNo_duplicate"])
_e1_dup_tc = _e1_dup[0] if _e1_dup else {}
check("E1 duplicate 조건은 '이미 존재' 방향",
      "이미 존재" in _e1_dup_tc.get("condition", ""), True)
check("E1 duplicate 기대 결과는 존재(중복) 시 예외",
      "존재(중복) 시 예외" in _e1_dup_tc.get("expected", ""), True)

_e1_absent = pt.build_required_test_cases(_e1_params("throw_if_absent"), {})
check("E1 미존재 검사(== null → throw) → noData 케이스",
      [tc["id"] for tc in _e1_absent], ["errorPath_giftNo_noData"])
check("E1 noData 기대 결과에 happy=존재 방향 명시",
      "Happy Path는 존재" in (_e1_absent[0].get("expected", "") if _e1_absent else ""),
      True)

_e1_unknown = pt.build_required_test_cases(_e1_params(""), {})
check("E1 방향 정보 없으면 기존 폴백(noData) 유지",
      [tc["id"] for tc in _e1_unknown], ["errorPath_giftNo_noData"])

# collect-key-params가 result_check를 실제로 산출하는지 (end-to-end)
_e1_dir = Path(tempfile.mkdtemp())
_e1_svc = _e1_dir / "OrderService.java"
_e1_svc.write_text('''
package com.example.service;

@Service
public class OrderService {

    private final OrderMapper orderMapper;

    public OrderModel createOrder(String phone, OrderRequest request) {
        if (phone == null || phone.isEmpty()) {
            throw new IllegalArgumentException("3010");
        }
        var existing = orderMapper.findByGiftNo(request.getGiftNo());
        if (existing != null) {
            throw new RuntimeException("3011");
        }
        orderMapper.insertOrder(phone, request.getGiftNo(), request.getAmount());
        var created = orderMapper.findByGiftNo(request.getGiftNo());
        return OrderModel.fromRow(created);
    }

    public OrderModel getOrderDetail(String orderId) {
        var order = orderMapper.findByOrderId(orderId);
        if (order == null) {
            throw new RuntimeException("2011");
        }
        return OrderModel.fromRow(order);
    }
}
''', encoding="utf-8")


def _run_ckp(method):
    env = dict(_os.environ)
    env["PYTHONPATH"] = str(_SKILL_DIR.parent) + ":" + env.get("PYTHONPATH", "")
    proc = _subprocess.run(
        [sys.executable, str(_SKILL_DIR / "lib" / "collect-key-params" / "cli.py"),
         "--file", str(_e1_svc), "--method", method],
        capture_output=True, text=True, env=env)
    try:
        return _json.loads(proc.stdout)
    except _json.JSONDecodeError:
        return {}


def _ckp_param(data, name):
    for p in data.get("parameters", []):
        if p.get("name") == name:
            return p
    return {}


_e1_ckp = _run_ckp("createOrder")
_e1_gift_reads = [r for r in _ckp_param(_e1_ckp, "giftNo").get("reasons", [])
                  if r.get("type") == "DB_WHERE" and "findByGiftNo" in r.get("detail", "")]
check("E1 collect-key-params: findByGiftNo 결과 != null → throw 를 감지",
      [r.get("result_check") for r in _e1_gift_reads], ["throw_if_present"])

_e1_ckp2 = _run_ckp("getOrderDetail")
_e1_oid_reads = [r for r in _ckp_param(_e1_ckp2, "orderId").get("reasons", [])
                 if r.get("type") == "DB_WHERE" and "findByOrderId" in r.get("detail", "")]
check("E1 collect-key-params: 결과 == null → throw 는 throw_if_absent",
      [r.get("result_check") for r in _e1_oid_reads], ["throw_if_absent"])


# ---------------------------------------------------------------------------
# E2: 파라미터를 "DB 조회 조건"으로 오분류 — insertOrder(쓰기) 호출 인자였던
#     amount/phone까지 DB_WHERE로 잡혀 test_suggestion에 "DB 조회 조건 →
#     존재/미존재 데이터 케이스"가 붙었다 (GPT 독푸딩 실측). 조회(read)형 호출
#     인자만 DB_WHERE, 쓰기(insert/update/delete/save 등)형 호출 인자는
#     DB_WRITE로 분류해야 한다. (영향도는 그대로 RED — 저장 결과 검증 대상)
# ---------------------------------------------------------------------------
_e2_amount = _ckp_param(_e1_ckp, "amount")
check("E2 amount(insertOrder 쓰기 인자)는 DB_WHERE가 아니다",
      [r for r in _e2_amount.get("reasons", []) if r["type"] == "DB_WHERE"], [])
check("E2 amount는 DB_WRITE로 분류",
      any(r["type"] == "DB_WRITE" and "insertOrder" in r.get("detail", "")
          for r in _e2_amount.get("reasons", [])), True)
check("E2 amount 제안에 'DB 조회 조건' 없음",
      "DB 조회 조건" in _e2_amount.get("test_suggestion", ""), False)
check("E2 amount는 여전히 RED (저장 결과 검증 대상)", _e2_amount.get("impact"), "RED")

_e2_phone = _ckp_param(_e1_ckp, "phone")
check("E2 phone(쓰기 인자)도 DB_WHERE 아님",
      [r for r in _e2_phone.get("reasons", []) if r["type"] == "DB_WHERE"], [])

_e2_gift = _ckp_param(_e1_ckp, "giftNo")
check("E2 giftNo(findByGiftNo 조회 인자)는 DB_WHERE 유지",
      any(r["type"] == "DB_WHERE" and "findByGiftNo" in r.get("detail", "")
          for r in _e2_gift.get("reasons", [])), True)
check("E2 giftNo 제안에 'DB 조회 조건' 유지",
      "DB 조회 조건" in _e2_gift.get("test_suggestion", ""), True)


# ---------------------------------------------------------------------------
# E3: Map 역전파에 DB_WRITE·result_check 누락 (GPT 독푸딩 실측) —
#     `paramMap.put("amount", request.getAmount()); mapper.insertOrder(paramMap)`
#     경로에서 Map 의 DB_WRITE 사용이 원본 파라미터로 역전파되지 않아 amount 가
#     YELLOW 로 남았고, Map 기반 조회의 result_check(throw_if_present)도 유실됐다.
# ---------------------------------------------------------------------------
_e3_svc = _e1_dir / "MapOrderService.java"
_e3_svc.write_text('''
package com.example.service;

@Service
public class MapOrderService {

    private final OrderMapper orderMapper;

    public void createOrder(String phone, OrderRequest request) {
        Map<String, Object> paramMap = new HashMap<>();
        paramMap.put("amount", request.getAmount());
        paramMap.put("gift_no", request.getGiftNo());
        var existing = orderMapper.selectOrder(paramMap);
        if (existing != null) {
            throw new RuntimeException("3011");
        }
        orderMapper.insertOrder(paramMap);
    }
}
''', encoding="utf-8")


def _run_ckp_file(java_file, method):
    env = dict(_os.environ)
    env["PYTHONPATH"] = str(_SKILL_DIR.parent) + ":" + env.get("PYTHONPATH", "")
    proc = _subprocess.run(
        [sys.executable, str(_SKILL_DIR / "lib" / "collect-key-params" / "cli.py"),
         "--file", str(java_file), "--method", method],
        capture_output=True, text=True, env=env)
    try:
        return _json.loads(proc.stdout)
    except _json.JSONDecodeError:
        return {}


_e3_ckp = _run_ckp_file(_e3_svc, "createOrder")
_e3_amount = _ckp_param(_e3_ckp, "amount")
check("E3 Map put → insertOrder(paramMap): amount 에 DB_WRITE 역전파",
      any(r["type"] == "DB_WRITE" and "insertOrder" in r.get("detail", "")
          for r in _e3_amount.get("reasons", [])), True)
check("E3 amount 는 RED (Map 경유 저장 인자)", _e3_amount.get("impact"), "RED")

_e3_gift = _ckp_param(_e3_ckp, "giftNo")
_e3_gift_reads = [r for r in _e3_gift.get("reasons", [])
                  if r.get("type") == "DB_WHERE" and "selectOrder" in r.get("detail", "")]
check("E3 Map 기반 조회의 DB_WHERE 역전파", len(_e3_gift_reads) >= 1, True)
check("E3 Map 기반 조회의 result_check(throw_if_present) 역전파",
      "throw_if_present" in [r.get("result_check") for r in _e3_gift_reads], True)


# ---------------------------------------------------------------------------
# E4: DB 동사 복합 관용구 — findAndModify/getOrCreate 처럼 write 동사가 이름
#     중간에 오는 호출이 read 로 오분류됐다 (Claude 독푸딩 실측). 단
#     findByModifiedDate 같은 파생 쿼리 필드명은 write 로 과잉 일반화하면 안 된다.
# ---------------------------------------------------------------------------
import importlib.util as _ilu

_ckp_spec = _ilu.spec_from_file_location(
    "ckp_cli", _SKILL_DIR / "lib" / "collect-key-params" / "cli.py")
_ckp_mod = _ilu.module_from_spec(_ckp_spec)
_ckp_spec.loader.exec_module(_ckp_mod)

check("E4 findAndModify → write", _ckp_mod._classify_db_call_kind("findAndModify"), "write")
check("E4 getOrCreateUser → write", _ckp_mod._classify_db_call_kind("getOrCreateUser"), "write")
check("E4 checkAndUpdateStatus → write",
      _ckp_mod._classify_db_call_kind("checkAndUpdateStatus"), "write")
check("E4 findAndDeleteExpired → write",
      _ckp_mod._classify_db_call_kind("findAndDeleteExpired"), "write")
check("E4 findByModifiedDate 는 read (필드명 오탐 방지)",
      _ckp_mod._classify_db_call_kind("findByModifiedDate"), "read")
check("E4 findByStatusAndCreateDate 는 read (파생 쿼리 And 절 오탐 방지)",
      _ckp_mod._classify_db_call_kind("findByStatusAndCreateDate"), "read")
check("E4 findByGiftNo 는 read 유지", _ckp_mod._classify_db_call_kind("findByGiftNo"), "read")
check("E4 insertOrder 는 write 유지", _ckp_mod._classify_db_call_kind("insertOrder"), "write")

check("E4 plan-tests _classify_db_call: findAndModify → write",
      pt._classify_db_call("mapper.findAndModifyOrder(...)"), "write")
check("E4 plan-tests _classify_db_call: getOrCreate → write",
      pt._classify_db_call("repo.getOrCreateUser(...)"), "write")
check("E4 plan-tests _classify_db_call: findByModifiedDate → read",
      pt._classify_db_call("repo.findByModifiedDate(...)"), "read")
check("E4 plan-tests _classify_db_call: findByStatusAndCreateDate → read",
      pt._classify_db_call("repo.findByStatusAndCreateDate(...)"), "read")


# ---------------------------------------------------------------------------
# REQ-013: 배치 taint 소스 (collect-key-params --entry-kind batch)
# ---------------------------------------------------------------------------
import tempfile as _tempfile


def run_key_params_source(src, method, extra_args=()):
    tmp = Path(_tempfile.mkdtemp(prefix="bbtg-kp-"))
    java_file = tmp / "a" / "X.java"
    java_file.parent.mkdir(parents=True)
    java_file.write_text(src, encoding="utf-8")
    env = dict(_os.environ)
    env["PYTHONPATH"] = str(_SKILL_DIR.parent) + ":" + env.get("PYTHONPATH", "")
    proc = _subprocess.run(
        [sys.executable, str(_SKILL_DIR / "lib" / "collect-key-params" / "cli.py"),
         "--file", str(java_file), "--method", method, *extra_args],
        capture_output=True, text=True, env=env)
    try:
        return _json.loads(proc.stdout)
    except _json.JSONDecodeError:
        return {"parameters": [], "_stderr": proc.stderr}


# REQ-013: 배치 taint 소스
_PROC = '''package a;
public class Proc implements org.springframework.batch.item.ItemProcessor<Order, Order> {
  @org.springframework.beans.factory.annotation.Value("#{jobParameters['partnerId']}") private String partnerId;
  private final PartnerMapper partnerMapper;
  public Proc(PartnerMapper m) { partnerMapper = m; }
  public Order process(Order item) {
    if (!partnerId.equals(item.getPartnerId())) { return null; }
    java.math.BigDecimal fee = partnerMapper.findFeeRate(partnerId);
    if (item.getAmount() >= 100000) { item.setFee(fee); }
    return item;
  }
}'''
_kp = run_key_params_source(_PROC, "process", extra_args=["--entry-kind", "batch"])
_names = {p["name"]: p for p in _kp["parameters"]}
check("REQ-013: @Value jobParameters 필드 → RED", _names.get("partnerId", {}).get("impact"), "RED")
sys.path.insert(0, str(_SKILL_DIR.parent))
from common_lib.source_parser import TREE_SITTER_AVAILABLE  # noqa: E402
_partner_reasons = {r["type"] for r in _names.get("partnerId", {}).get("reasons", [])}
if TREE_SITTER_AVAILABLE:
    check("REQ-013: partnerId reasons 에 EQUALITY_CHECK/DB_WHERE", _partner_reasons >= {"EQUALITY_CHECK", "DB_WHERE"}, True)
else:
    check("REQ-013: partnerId reasons 에 EQUALITY_CHECK (폴백)", "EQUALITY_CHECK" in _partner_reasons, True)
    print("  SKIP REQ-013: DB_WHERE (tree-sitter 없음 — 정규식 폴백은 mapper 호출 taint 미지원)")
check("REQ-013: item.getAmount 분기 BRANCH_CONDITION", any(r["type"] == "BRANCH_CONDITION" for r in _names.get("amount", {}).get("reasons", [])), True)
_TASKLET = '''package a;
public class T implements org.springframework.batch.core.step.tasklet.Tasklet {
  public org.springframework.batch.repeat.RepeatStatus execute(org.springframework.batch.core.StepContribution c, org.springframework.batch.core.scope.context.ChunkContext ctx) {
    Long days = ctx.getStepContext().getStepExecution().getJobParameters().getLong("retentionDays");
    if (days > 30) { throw new IllegalArgumentException(); }
    return org.springframework.batch.repeat.RepeatStatus.FINISHED; } }'''
_kt = run_key_params_source(_TASKLET, "execute", extra_args=["--entry-kind", "batch"])
check("REQ-013: jobParameters.getLong → 파라미터", {p["name"] for p in _kt["parameters"]} >= {"retentionDays"}, True)
_RUNNER = '''package a;
public class R implements org.springframework.boot.ApplicationRunner {
  public void run(org.springframework.boot.ApplicationArguments args) {
    String mode = args.getOptionValues("mode").get(0);
    if (args.containsOption("dry")) { return; }
    if ("purge".equals(mode)) { System.out.println("x"); } } }'''
_kr = run_key_params_source(_RUNNER, "run", extra_args=["--entry-kind", "batch"])
check("REQ-013: getOptionValues/containsOption → --mode/--dry", {p["name"] for p in _kr["parameters"]} >= {"--mode", "--dry"}, True)
_CLR = '''package a;
public class C implements org.springframework.boot.CommandLineRunner {
  public void run(String... args) { String first = args[0]; if ("x".equals(first)) { return; } } }'''
_kc = run_key_params_source(_CLR, "run", extra_args=["--entry-kind", "batch"])
check("REQ-013: args[0] → 파라미터", {p["name"] for p in _kc["parameters"]} >= {"args[0]"}, True)
_kh = run_key_params_source(_PROC, "process")   # http 기본 — 필드 소스는 등록되지 않는다
check("REQ-013: http 기본 경로에서 필드 소스 미등록", "partnerId" in {p["accessor"] for p in _kh["parameters"]}, False)   # name 은 item.getPartnerId() 와 충돌하므로 accessor 로 판별


# REQ-012: 배치 누락 입력 expected / flag 제외 / focal 선택 순서
_bm = {"kind": "batch_job", "launch": {"parameters_contract": {"required": ["partnerId"]}}, "steps": []}
_bp = [
    {"name": "partnerId", "impact": "RED", "batch_source": "job_parameter", "reasons": [{"type": "EQUALITY_CHECK", "detail": "x"}]},
    {"name": "region", "impact": "RED", "batch_source": "job_parameter", "reasons": [{"type": "EQUALITY_CHECK", "detail": "x"}]},
    {"name": "--dry", "impact": "RED", "batch_source": "program_arg", "reasons": [{"type": "BRANCH_CONDITION", "detail": 'containsOption("dry")'}]},
]
_bcases = []
pt._add_batch_cases(_bcases, _bm, _bp)
_bby = {tc["id"]: tc for tc in _bcases}
check("REQ-012: required 누락 → NOT_LAUNCHED", _bby["invalidInput_partnerId_missing"]["expected"]["job_status"], "NOT_LAUNCHED")
check("REQ-012: NOT_LAUNCHED 는 exit_code 없음", "exit_code" in _bby["invalidInput_partnerId_missing"]["expected"], False)
check("REQ-012: 비필수 누락 → FAILED + 실측 note", (_bby["invalidInput_region_missing"]["expected"]["job_status"], _bby["invalidInput_region_missing"]["expected"]["note"]), ("FAILED", "실측 후 확정"))
check("REQ-012: containsOption 플래그는 missing 케이스 없음", "invalidInput_dry_missing" in _bby, False)
_bmr = {"kind": "runner", "exit_code": {"generator": "x"}, "launch": {"parameters_contract": {"required": ["partnerId"]}}, "steps": []}
_rc = []
pt._add_batch_cases(_rc, _bmr, _bp)
check("REQ-012: runner NOT_LAUNCHED 에도 exit_code 미설정", "exit_code" in {tc["id"]: tc for tc in _rc}["invalidInput_partnerId_missing"]["expected"], False)
# C8: 같은 skip 예외가 두 Step 에 있으면 케이스 ID 가 Step 별로 고유
_bm8 = {"kind": "batch_job", "launch": {}, "steps": [
    {"name": "settleStep", "fault_tolerance": {"skip": ["a.RateEx"], "skip_limit": 10}},
    {"name": "retryStep", "fault_tolerance": {"skip": ["a.RateEx"], "skip_limit": 3}},
    {"name": "retryStep", "fault_tolerance": {"skip": ["a.RateEx"], "skip_limit": None}}]}
_c8 = []
pt._add_batch_cases(_c8, _bm8, [])
_ids8 = [tc["id"] for tc in _c8]
check("REQ-012: C8 skip 케이스 ID 중복 없음", len(_ids8) == len(set(_ids8)), True)
check("REQ-012: C8 첫 Step 은 기존 ID, 이후 Step 은 _<stepName>/_2 접미사", _ids8,
      ["skipPath_RateEx_withinLimit", "skipPath_RateEx_overLimit",
       "skipPath_RateEx_withinLimit_retryStep", "skipPath_RateEx_overLimit_retryStep",
       "skipPath_RateEx_withinLimit_retryStep_2"])
_ftmp = Path(tempfile.mkdtemp()) / "src" / "main" / "java" / "p"
_ftmp.mkdir(parents=True)
(_ftmp / "Rd.java").write_text("package p; class Rd {}")
(_ftmp / "Pr.java").write_text("package p; class Pr {}")
_fbm = {"source_file": str(_ftmp / "Rd.java"), "steps": [
    {"reader": {"class": "p.Rd", "start_method": "read"}},
    {"processor": {"class": "p.Pr", "start_method": "process"}}]}
check("REQ-012: processor(step2) 가 reader(step1) 보다 우선", pt._batch_focal(_fbm)[1], "process")


# REQ-011 (E3): --entry-kind batch 인데 --batch-map 없음 → argparse 오류 rc=2
_e3 = _subprocess.run([sys.executable, str(_SKILL_DIR / "cli.py"), "--entry-kind", "batch"], capture_output=True, text=True)
check("REQ-011: --entry-kind batch without --batch-map → rc 2", (_e3.returncode, "--batch-map" in _e3.stderr), (2, True))

# REQ-013 (E4): batch-map reader where_bound_to → 해당 JobParameter 의 DB_WHERE (detail: reader WHERE <col> = :<param>)
_e4map = Path(_tempfile.mkdtemp()) / "bm.json"
_e4map.write_text(_json.dumps({"steps": [{"name": "s", "reader": {"where_bound_to": {"PARTNER_ID": "jobParameters['partnerId']", "REGION": "jobParameters['region']"}}}]}), encoding="utf-8")
_k4 = run_key_params_source(_PROC, "process", extra_args=["--entry-kind", "batch", "--batch-map", str(_e4map)])
_jp = [p for p in _k4["parameters"] if p.get("batch_source") == "job_parameter"]
_jpn = {p["name"]: p for p in _jp}
check("REQ-013: E4 where_bound_to → partnerId DB_WHERE reason",
      any(r["type"] == "DB_WHERE" and r["detail"] == "reader WHERE PARTNER_ID = :partnerId" for r in _jpn.get("partnerId", {}).get("reasons", [])), True)
check("REQ-013: E4 코드가 참조하지 않는 JobParameter 도 RED 로 등록", (_jpn.get("region", {}).get("impact"), [r["detail"] for r in _jpn.get("region", {}).get("reasons", [])]),
      ("RED", ["reader WHERE REGION = :region"]))
# C9: DB_WHERE 근거 문구는 reader SQL 의 실제 연산자를 쓴다 (항상 '=' 가 아님)
_c9map = Path(_tempfile.mkdtemp()) / "bm.json"
_c9map.write_text(_json.dumps({"steps": [{"name": "s", "reader": {
    "sql": "SELECT * FROM ORDERS o WHERE o.PARTNER_ID <> ? AND CREATED >= ? AND REGION IN (?) AND NOTE = 'A >= B'",
    "where_bound_to": {"PARTNER_ID": "jobParameters['partnerId']", "CREATED": "jobParameters['from']", "REGION": "jobParameters['region']"}}}]}), encoding="utf-8")
_k9 = run_key_params_source(_PROC, "process", extra_args=["--entry-kind", "batch", "--batch-map", str(_c9map)])
_d9 = sorted(r["detail"] for p in _k9["parameters"] if p.get("batch_source") == "job_parameter" for r in p["reasons"] if r["type"] == "DB_WHERE" and str(r.get("detail", "")).startswith("reader WHERE"))
check("REQ-013: C9 DB_WHERE detail 이 실제 연산자(<>, >=, IN)를 반영", _d9,
      ["reader WHERE CREATED >= :from", "reader WHERE PARTNER_ID <> :partnerId", "reader WHERE REGION IN (:region)"])
_k4h = run_key_params_source(_PROC, "process", extra_args=["--entry-kind", "batch"])
check("REQ-013: E4 --batch-map 없으면 reader DB_WHERE 없음",
      any("reader WHERE" in str(r.get("detail")) for p in _k4h["parameters"] for r in p["reasons"]), False)

# REQ-012 (E5): 사용자 코드 시작 메서드가 없는 Job → rc 1 대신 batch-map 만으로 happyPath + required 누락 케이스 + note
_e5root = Path(_tempfile.mkdtemp()) / "src" / "main" / "java" / "p"
_e5root.mkdir(parents=True)
(_e5root / "Cfg.java").write_text("package p; class Cfg {}")
_e5map = _e5root.parent.parent.parent.parent / "fw.json"
_e5map.write_text(_json.dumps({
    "kind": "batch_job", "name": "fwJob", "file_stem": "fwJob", "source_file": str(_e5root / "Cfg.java"),
    "launch": {"parameters_contract": {"validator": "DefaultJobParametersValidator", "required": ["asOf"], "optional": ["bbtg.tid"]}},
    "steps": [{"name": "s", "type": "chunk",
               "reader": {"class": "org.springframework.batch.item.database.JdbcCursorItemReader", "start_method": None, "input_tables": [{"name": "LEDGER", "where_columns": []}]},
               "writer": {"class": "org.springframework.batch.item.database.JdbcBatchItemWriter", "start_method": None},
               "fault_tolerance": {"skip": [], "skip_limit": None, "retry": []}}],
    "exit_code": {"generator": "none"}}), encoding="utf-8")
_e5out = Path(_tempfile.mkdtemp())
_e5 = _subprocess.run([sys.executable, str(_SKILL_DIR / "cli.py"), "--entry-kind", "batch", "--batch-map", str(_e5map), "--output", str(_e5out / "test-plan")],
                      capture_output=True, text=True)
try:
    _e5j = _json.loads(_e5.stdout)
except _json.JSONDecodeError:
    _e5j = {"test_cases": [], "_stderr": _e5.stderr}
_e5ids = {tc["id"]: tc for tc in _e5j.get("test_cases", [])}
check("REQ-012: E5 프레임워크 전용 Job → rc 0 + note", (_e5.returncode, _e5j.get("note")), (0, "프레임워크 reader/writer — 사용자 코드 없음"))
check("REQ-012: E5 happyPath + required 누락(NOT_LAUNCHED)",
      (sorted(_e5ids), _e5ids.get("invalidInput_asOf_missing", {}).get("expected", {}).get("job_status"), _e5ids.get("happyPath_fwJob_completes", {}).get("expected", {}).get("job_status")),
      (["happyPath_fwJob_completes", "invalidInput_asOf_missing"], "NOT_LAUNCHED", "COMPLETED"))
check("REQ-012: E5 산출물 저장", (_e5out / "test-plan" / "fwJob.md").exists(), True)


# ---------------------------------------------------------------------------
# 2차: --entry-kind scheduled (REQ-111b, 134a, 143a..e, 168a)
# ---------------------------------------------------------------------------
FIXTURE_SCHED = _SKILL_DIR.parent.parent / "tests" / "springboot-scheduled"
json = _json


def _plan_scheduled(bm: dict) -> dict:
    """plan-tests --entry-kind scheduled 를 실행해 JSON 을 반환 (+ test_cases_by_id)."""
    d = Path(_tempfile.mkdtemp())
    mp = d / "bm.json"
    mp.write_text(_json.dumps(bm), encoding="utf-8")
    r = _subprocess.run([sys.executable, str(_SKILL_DIR / "cli.py"), "--entry-kind", "scheduled", "--batch-map", str(mp),
                         "--output", str(d / "test-plan")], capture_output=True, text=True)
    try:
        out = _json.loads(r.stdout)
    except _json.JSONDecodeError:
        out = {"test_cases": [], "note": "", "_stderr": r.stderr}
    out["test_cases_by_id"] = {tc["id"]: tc for tc in out.get("test_cases", [])}
    out["_rc"] = r.returncode
    return out


_BM_S = {"kind": "scheduled_method", "name": "com.example.settle.schedule.SettleScheduler#settleDaily", "source_file": str(FIXTURE_SCHED / "src/main/java/com/example/settle/schedule/SettleScheduler.java"),
         "file_stem": "settle-scheduler-settle-daily", "pascal_name": "SettleSchedulerSettleDaily",
         "trigger": {"kind": "scheduled.externalized", "attribute": "cron", "property": "app.settle.cron", "prefer": "inject", "paths": ["inject", "property"], "property_path": "supported", "overrides": ["--app.settle.cron=${FIRE_CRON}"]},
         "start_method": {"class": "com.example.settle.schedule.SettleScheduler", "method": "settleDaily", "async": False, "transactional": True},
         "shedlock": {"name": "settleDaily", "using_db_time": False}, "isolation": {"mode": "db_per_test"},
         "parallel_safety": {"verdict": "shared_scan", "tables": [{"name": "ORDERS", "access": "read_write"}, {"name": "SETTLEMENT", "access": "insert"}]},
         "external_isolation": {"mode": "pending", "url_properties": []}, "coexisting": [], "input_axes": []}
plan = _plan_scheduled(_BM_S)                         # plan-tests --entry-kind scheduled --batch-map <tmp> 를 실행해 JSON 반환하는 헬퍼
ids = {tc["id"]: tc for tc in plan["test_cases"]}
check("REQ-143a: 기본 케이스 4종", {"happyPath_settleDaily_invoke", "happyPath_settleDaily_property", "noTarget_settleDaily", "lockHeld_settleDaily"} <= set(ids), True)
check("REQ-143a: lockHeld 는 inject 전용", ids["lockHeld_settleDaily"]["path"], "inject")
check("REQ-168a: lockHeld 선점 행 SQL (usingDbTime=false → UTC_TIMESTAMP)", "UTC_TIMESTAMP(3) + INTERVAL 10 MINUTE" in ids["lockHeld_settleDaily"]["condition"], True)
check("REQ-168a: usingDbTime=true → NOW(3)", "NOW(3) + INTERVAL 10 MINUTE" in _plan_scheduled({**_BM_S, "shedlock": {"name": "settleDaily", "using_db_time": True}})["test_cases_by_id"]["lockHeld_settleDaily"]["condition"], True)
_pp = _plan_scheduled({**_BM_S, "trigger": {**_BM_S["trigger"], "prefer": "property"}})["test_cases_by_id"]
check("REQ-111b: prefer=property → *_invoke 없음", any(i.endswith("_invoke") for i in _pp), False)
check("REQ-111b: prefer=property → inject 경로 케이스 0건 (lockHeld 포함)", [i for i, tc in _pp.items() if tc["path"] == "inject"], [])
check("REQ-143e: paths=[] → 케이스 0 + unsupported note", (len(_plan_scheduled({**_BM_S, "trigger": {**_BM_S["trigger"], "paths": [], "unsupported_reason": "하드코딩 + 주입 불가"}})["test_cases"]), "unsupported" in _plan_scheduled({**_BM_S, "trigger": {**_BM_S["trigger"], "paths": [], "unsupported_reason": "x"}})["note"]), (0, True))
_BM_A = {**_BM_S, "name": "com.example.settle.schedule.ReportMailer#sendAsync", "file_stem": "report-mailer-send-async", "pascal_name": "ReportMailerSendAsync",
         "start_method": {"class": "com.example.settle.schedule.ReportMailer", "method": "sendAsync", "async": True, "transactional": False}, "shedlock": None,
         "parallel_safety": {"verdict": "shared_scan", "tables": [{"name": "REPORT", "access": "insert"}]}}
pa = _plan_scheduled(_BM_A)["test_cases_by_id"]
check("REQ-111b: prefer=property + async → asyncPath 없음", "asyncPath_sendAsync" in _plan_scheduled({**_BM_A, "trigger": {**_BM_S["trigger"], "prefer": "property"}})["test_cases_by_id"], False)
check("REQ-143b: asyncPath + awaitDb note", ("asyncPath_sendAsync" in pa, "awaitDb" in pa.get("asyncPath_sendAsync", {}).get("expected", {}).get("note", "")), (True, True))
_BM_R = {**_BM_S, "name": "com.example.settle.schedule.RateRefresher#refresh", "file_stem": "rate-refresher-refresh", "pascal_name": "RateRefresherRefresh",
         "start_method": {"class": "com.example.settle.schedule.RateRefresher", "method": "refresh", "async": False, "transactional": False}, "shedlock": None,
         "external_isolation": {"mode": "url_prefix", "url_properties": ["settlement.rate-url"]}}
pr = _plan_scheduled(_BM_R)["test_cases_by_id"]
check("REQ-143c: errorPath_<method>_<external> (url_prefix → url_properties 파생)", ("errorPath_refresh_rate" in pr, pr.get("errorPath_refresh_rate", {}).get("path")), (True, "inject"))
_pr_lock = _plan_scheduled({**_BM_R, "external_isolation": {"mode": "lock", "url_properties": [], "externals": ["RateClient"]}})["test_cases_by_id"]
check("REQ-143c: lock 모드 externals=[RateClient] → errorPath_refresh_rate", "errorPath_refresh_rate" in _pr_lock, True)
check("REQ-143c: _external_names 변환·중복 제거",
      (pt._external_names({"url_properties": ["a.b.fx-base-url", "x.rate.url", "settlement.rate-url", "p.someApiUrl"]}), pt._external_names({"externals": ["RateClient", "com.x.RateGateway", "Plain"]})),
      (["fx", "rate", "some"], ["rate", "plain"]))
for _prop, _want in (("rate.base-url", "rate"), ("payment-gateway.url", "payment"), ("settlement.rate-url", "rate")):
    check("REQ-143c: url_properties %s → %s" % (_prop, _want), pt._external_names({"url_properties": [_prop]}), [_want])
for _cls, _want in (("RateApiClient", "rate"), ("Client", "client")):
    check("REQ-143c: externals %s → %s" % (_cls, _want), pt._external_names({"externals": [_cls]}), [_want])
# E2E: 실제 inspect-batch(--external-calls 최소 입력, 1차 find-external-calls 산출물 형식 중 사용하는 키만 수작업 구성) → plan-tests
import shutil as _shutil
_e2e_dir = Path(_tempfile.mkdtemp())
try:
    _fec = _e2e_dir / "fec.json"
    _fec.write_text(_json.dumps({"di_dependencies": [{"class": "RateClient", "test_strategy": "stub_via_wiremock", "url_properties": ["settlement.rate-url"]}]}), encoding="utf-8")
    _ibd = _e2e_dir / "bm"
    _ibd.mkdir()
    _ibr = _subprocess.run([sys.executable, str(_SKILL_DIR.parent / "inspect-batch" / "cli.py"), "--scheduled", "com.example.settle.schedule.RateRefresher#refresh",
                            "--path", str(FIXTURE_SCHED), "--external-calls", str(_fec), "--output", str(_ibd)], capture_output=True, text=True)
    _ibm = sorted(_ibd.rglob("*.json"))
    _e2e = _plan_scheduled(_json.loads(_ibm[0].read_text(encoding="utf-8"))) if _ibm else {"test_cases_by_id": {}}
finally:
    _shutil.rmtree(_e2e_dir, ignore_errors=True)
check("REQ-143c: 실 inspect-batch batch-map → plan-tests errorPath_refresh_rate", (_ibr.returncode, "errorPath_refresh_rate" in _e2e["test_cases_by_id"]), (0, True))
_BM_Q = {"kind": "quartz_job", "name": "settle.nightly", "source_file": str(FIXTURE_SCHED / "src/main/java/com/example/settle/quartz/NightlyReportJob.java"), "file_stem": "settle-nightly", "pascal_name": "SettleNightly",
         "trigger": {"kind": "quartz.jdbc", "prefer": "inject", "paths": ["inject", "property", "jdbc_nudge"], "property_path": "supported", "overrides": ["--app.quartz.cron=${FIRE_CRON_QUARTZ}"]},
         "quartz": {"job_key": "settle.nightly", "trigger_key": "settle.nightlyTrigger", "cron_property": "app.quartz.cron", "table_prefix": "QRTZ_"},
         "start_method": {"class": "com.example.settle.quartz.NightlyReportJob", "method": "executeInternal", "async": False, "transactional": False}, "isolation": {"mode": "db_per_test"},
         "parallel_safety": {"verdict": "shared_scan", "tables": [{"name": "REPORT", "access": "insert"}]}, "external_isolation": {"mode": "pending"}, "coexisting": [], "input_axes": []}
pq = _plan_scheduled(_BM_Q)["test_cases_by_id"]
check("REQ-143d: quartz 3 케이스", {"quartzHappyPath_nightly_invoke", "quartzHappyPath_nightly_property", "quartzJdbcNudge_nightly"} <= set(pq), True)
check("REQ-124f: quartz 주입 경로 → triggerStateRestored_nightly (inject)", pq.get("triggerStateRestored_nightly", {}).get("path"), "inject")
check("REQ-143a: insert 전용 대상(sendAsync) → noTarget 없음, 읽는 대상(settleDaily) → noTarget 있음", ("noTarget_sendAsync" in pa, "noTarget_settleDaily" in ids), (False, True))
_nt = _plan_scheduled({**_BM_S, "parallel_safety": {"verdict": "shared_scan"}})
check("REQ-143a: parallel_safety.tables 없음 → noTarget 미생성 + note 경고", ("noTarget_settleDaily" in _nt["test_cases_by_id"], "parallel_safety.tables" in _nt["note"]), (False, True))
_ni = _plan_scheduled({**_BM_S, "coexisting": [{"kind": "scheduled_method", "name": "com.x.RateRefresher#refresh", "trigger": "scheduled.externalized", "cron": None},
                                               {"kind": "scheduled_method", "name": "com.x.Cleanup#purge", "trigger": "scheduled.hardcoded", "cron": "0 0 3 * * *"}]})["test_cases_by_id"]
check("REQ-158: coexisting 외부화 작업 → noInterference_settleDaily(inject, 외부화 작업만)",
      (_ni.get("noInterference_settleDaily", {}).get("path"), _ni.get("noInterference_settleDaily", {}).get("expected", {}).get("coexisting_unchanged")), ("inject", ["com.x.RateRefresher#refresh"]))
check("REQ-158: coexisting 비었거나 하드코딩만 → noInterference 없음", "noInterference_settleDaily" in ids, False)
check("REQ-158: Quartz 진입점도 coexisting 외부화 → noInterference_nightly", "noInterference_nightly" in _plan_scheduled({**_BM_Q, "coexisting": [{"name": "a#b", "trigger": "scheduled.externalized", "cron": None}]})["test_cases_by_id"], True)
check("REQ-134a: lock 모드 → TestSchema 미사용 note + 테이블 락 지시", "TestSchema" not in json.dumps(_plan_scheduled({**_BM_S, "isolation": {"mode": "lock"}})["test_cases"]) and "table:ORDERS READ_WRITE" in _plan_scheduled({**_BM_S, "isolation": {"mode": "lock"}})["note"], True)

# ---------------------------------------------------------------------------
# 3a차: --entry-kind listener / scheduledPublish (REQ-248~249, 252a/d, 212a, 213b)
# ---------------------------------------------------------------------------
FIXTURE_LIS = _SKILL_DIR.parent.parent / "tests" / "springboot-listener"
_LPKG = "com.example.order.listener."


def _lis_bm(fqn_method: str) -> dict:
    """실 inspect-batch --listener 로 batch-map 을 만든다 (Task 4 CLI)."""
    r = _subprocess.run([sys.executable, str(_SKILL_DIR.parent / "inspect-batch" / "cli.py"), "--path", str(FIXTURE_LIS),
                         "--listener", _LPKG + fqn_method, "--no-save"], capture_output=True, text=True)
    return _json.loads(r.stdout)


def _plan_listener(bm: dict) -> dict:
    d = Path(_tempfile.mkdtemp())
    mp = d / "bm.json"
    mp.write_text(_json.dumps(bm), encoding="utf-8")
    r = _subprocess.run([sys.executable, str(_SKILL_DIR / "cli.py"), "--entry-kind", "listener", "--batch-map", str(mp),
                         "--output", str(d / "test-plan")], capture_output=True, text=True)
    try:
        out = _json.loads(r.stdout)
    except _json.JSONDecodeError:
        out = {"test_cases": [], "notes": [], "_stderr": r.stderr}
    out["by_name"] = {tc["name"]: tc for tc in out.get("test_cases", [])}
    out["_rc"] = r.returncode
    return out


_lo = _plan_listener(_lis_bm("OrderEventListener#onOrderCreated"))
check("REQ-248a: Order → happyPath/invalidPayload/poisonMessage/duplicateDelivery",
      (_lo["_rc"], sorted(_lo["by_name"])), (0, ["duplicateDelivery_onOrderCreated", "happyPath_onOrderCreated", "invalidPayload_onOrderCreated", "poisonMessage_onOrderCreated"]))
check("REQ-248a: 케이스 필드 (kind·expect·observe·barrier·isolation·generation)",
      sorted(_lo["by_name"]["happyPath_onOrderCreated"]), sorted(["name", "id", "kind", "expect", "observe", "barrier", "isolation", "generation"]))
check("REQ-248a: invalidPayload 는 DLT(orders.DLT) → dlt_tid + observe dlt",
      (_lo["by_name"]["invalidPayload_onOrderCreated"]["expect"], "dlt" in _lo["by_name"]["invalidPayload_onOrderCreated"]["observe"]), (["db_unchanged", "dlt_tid"], True))
_lp = _plan_listener(_lis_bm("PaymentListener#onPayment"))
check("REQ-248b: Payment → happyPath/retryThenDlt_onPayment_partner/retryRecovers/reply_onPayment",
      {"happyPath_onPayment", "retryThenDlt_onPayment_partner", "retryRecovers_onPayment_partner", "reply_onPayment"} <= set(_lp["by_name"]), True)
check("REQ-248b: retryThenDlt 관측 dlt+wiremock, retryRecovers wiremock_count=2",
      (_lp["by_name"]["retryThenDlt_onPayment_partner"]["observe"], "wiremock_count=2" in _lp["by_name"]["retryRecovers_onPayment_partner"]["expect"]), (["dlt", "wiremock"], True))
_ls = _plan_listener(_lis_bm("StatsListener#onPageView"))
check("REQ-248c: Stats(isolated_instance) → isolatedHappyPath, happyPath 없음",
      ("isolatedHappyPath_onPageView" in _ls["by_name"], "happyPath_onPageView" in _ls["by_name"], _ls["by_name"]["isolatedHappyPath_onPageView"]["isolation"]), (True, False, "isolated_instance"))
_la = _plan_listener(_lis_bm("AuditListener#onAudit"))
check("REQ-248c: Audit(실 batch-map, serialized) → serializedDelta + poisonMessage (db_delta)",
      (sorted(_la["by_name"]), _la["by_name"]["serializedDelta_onAudit"]["expect"]), (["poisonMessage_onAudit", "serializedDelta_onAudit"], ["db_delta"]))
_BM_C = _lis_bm("CouponListener#onCoupon")   # 이하 변형(poll_only/EHD 없음/fanout/JMS)은 실 map 의 파생 오버라이드
_lc = _plan_listener(_BM_C)
check("REQ-248d: Coupon(실 batch-map) → happyPath/invalidPayload/poisonMessage, 모두 barrier terminal_topic",
      (sorted(_lc["by_name"]), {c["barrier"] for c in _lc["test_cases"]}), (["happyPath_onCoupon", "invalidPayload_onCoupon", "poisonMessage_onCoupon"], {"terminal_topic"}))
check("REQ-248d: invalidPayload observe 에 dlt", "dlt" in _lc["by_name"]["invalidPayload_onCoupon"]["observe"], True)
_lcp = _plan_listener({**_BM_C, "completion": {"mode": "poll_only"}})
check("REQ-248: poll_only → invalidPayload/poisonMessage/duplicateDelivery 미생성", sorted(_lcp["by_name"]), ["happyPath_onCoupon"])
_lnp = _plan_listener({**_BM_C, "serialization": {"format": "json", "error_handling_deserializer": False}})
check("REQ-249a: ErrorHandlingDeserializer 없는 JSON Kafka → poisonMessage 미생성 + note 사유",
      ("poisonMessage_onCoupon" in _lnp["by_name"], any("ErrorHandlingDeserializer" in n for n in _lnp["notes"])), (False, True))
check("REQ-248: 문자열 포맷 Kafka → poisonMessage 생성", "poisonMessage_onCoupon" in _plan_listener({**_BM_C, "serialization": {"format": "string"}})["by_name"], True)
_lf = _plan_listener({**_BM_C, "fanout_peers": ["com.x.Peer#on"]})
check("REQ-212a: fanout_peers → fanout_onCoupon (peer_effect)", ("fanout_onCoupon" in _lf["by_name"], "peer_effect" in _lf["by_name"].get("fanout_onCoupon", {}).get("expect", [])), (True, True))
_lpn = _lis_bm("PaymentListener#onPayment")
_lpn = {**_lpn, "error_handling": {**(_lpn.get("error_handling") or {}), "backoff": {"max_attempts": None}}}
_lpn_out = _plan_listener(_lpn)
check("D78: backoff.max_attempts = null → TypeError 없이 계획 생성 (retryRecovers 미생성)",
      (_lpn_out["_rc"], "retryRecovers_onPayment_partner" in _lpn_out["by_name"], "happyPath_onPayment" in _lpn_out["by_name"]), (0, False, True))
_lj = _plan_listener({**_BM_C, "broker": "jms", "generation": "unsupported", "generation_reasons": ["jms"], "runtime_verified": False})
check("REQ-213b: JMS batch-map → 케이스 출력 + 전부 generation == unsupported",
      (len(_lj["test_cases"]) > 0, {c["generation"] for c in _lj["test_cases"]}), (True, {"unsupported"}))
check("REQ-213b: JMS 는 제안만 한다는 note", any("unsupported" in n for n in _lj["notes"]), True)

# REQ-252a/d: scheduledPublish (--external-calls)
_BM_OUT = {**_BM_S, "name": "com.example.settle.schedule.OutboxPublisher#publishPending", "file_stem": "outbox-publisher-publish-pending",
           "start_method": {"class": "com.example.settle.schedule.OutboxPublisher", "method": "publishPending", "async": False, "transactional": False},
           "parallel_safety": {"verdict": "shared_scan", "tables": [{"name": "OUTBOX", "access": "read_write"}]}}


def _plan_sched_ext(bm: dict, ext) -> dict:
    d = Path(_tempfile.mkdtemp())
    (d / "bm.json").write_text(_json.dumps(bm), encoding="utf-8")
    (d / "ext.json").write_text(_json.dumps(ext), encoding="utf-8")
    r = _subprocess.run([sys.executable, str(_SKILL_DIR / "cli.py"), "--entry-kind", "scheduled", "--batch-map", str(d / "bm.json"),
                         "--external-calls", str(d / "ext.json"), "--output", str(d / "test-plan")], capture_output=True, text=True)
    out = _json.loads(r.stdout)
    out["by_id"] = {tc["id"]: tc for tc in out["test_cases"]}
    return out


_EV_K = {"external_calls": [{"pattern": "event_publish", "callee": "KafkaTemplate.send", "event_channel": "outbox.events"}]}
_sp = _plan_sched_ext(_BM_OUT, _EV_K)
check("REQ-252a: KafkaTemplate event_publish → scheduledPublish_publishPending (inject, published_to)",
      (_sp["by_id"].get("scheduledPublish_publishPending", {}).get("path"), _sp["by_id"].get("scheduledPublish_publishPending", {}).get("expected", {}).get("published_to")), ("inject", "outbox.events"))
check("REQ-252a: --external-calls 없으면 scheduledPublish 없음", "scheduledPublish_publishPending" in _plan_scheduled(_BM_OUT)["test_cases_by_id"], False)
check("REQ-252a: event_publishes 최상위 키 형식도 인식", "scheduledPublish_publishPending" in _plan_sched_ext(_BM_OUT, {"event_publishes": _EV_K["external_calls"]})["by_id"], True)
_sr = _plan_sched_ext(_BM_OUT, {"external_calls": [{"pattern": "event_publish", "callee": "RabbitTemplate.convertAndSend", "event_channel": "q"}]})
check("REQ-252d: RabbitTemplate → 케이스 없음 + note '관측 미지원 — DB 단언만'",
      ("scheduledPublish_publishPending" in _sr["by_id"], "관측 미지원 — DB 단언만" in _sr["note"]), (False, True))
check("REQ-252a: Quartz 진입점도 scheduledPublish_<job>", "scheduledPublish_nightly" in _plan_sched_ext(_BM_Q, _EV_K)["by_id"], True)
# 실제 find-external-calls 산출 형식: callee 키가 없고 type + methods_called 로 나온다 (Task 11 실측 — OutboxPublisher)
_EV_REAL = {"event_publishes": [{"type": "KafkaTemplate", "fqn": "org.springframework.kafka.core.KafkaTemplate", "pattern": "event_publish",
                                 "methods_called": ["send"], "integration_kind": "event", "event_channel": "outbox-events"}],
            "external_calls": [{"type": "KafkaTemplate", "pattern": "event_publish", "methods_called": ["send"], "event_channel": "outbox-events"}]}
_spr = _plan_sched_ext(_BM_OUT, _EV_REAL)
check("REQ-252a: 실제 find-external-calls 형식(type+methods_called) → scheduledPublish_publishPending 1건 (outbox-events)",
      ([c["id"] for c in _spr["test_cases"]].count("scheduledPublish_publishPending"),
       _spr["by_id"].get("scheduledPublish_publishPending", {}).get("expected", {}).get("published_to")), (1, "outbox-events"))
_srr = _plan_sched_ext(_BM_OUT, {"event_publishes": [{"type": "RabbitTemplate", "pattern": "event_publish", "methods_called": ["convertAndSend"],
                                                      "event_channel": "q"}]})
check("REQ-252d: 실제 형식 RabbitTemplate → 케이스 없음 + note", ("scheduledPublish_publishPending" in _srr["by_id"], "관측 미지원 — DB 단언만" in _srr["note"]),
      (False, True))



# ---------------------------------------------------------------------------
# 3b차: --entry-kind dbjob (REQ-364a~h, C18) — Task 0 이 커밋한 batch-map 사본을 쓴다 (gitignore 산출물 비의존)
# ---------------------------------------------------------------------------
_DBJ_DIR = _SKILL_DIR / "selftest_support" / "dbjob"
_DBJ_SRC = _SKILL_DIR.parent.parent / "tests" / "springboot-dbjob" / "src" / "main" / "java"
_REPO = _SKILL_DIR.parent.parent


def _dbj_bm(stem: str) -> dict:
    return _json.loads((_DBJ_DIR / (stem + ".json")).read_text(encoding="utf-8"))


def _plan_rc(argv: list) -> int:
    r = _subprocess.run([sys.executable, str(_SKILL_DIR / "cli.py")] + argv + ["--output", str(Path(_tempfile.mkdtemp()) / "tp")],
                        capture_output=True, text=True)
    return r.returncode


def _plan_dbjob(bm: dict, ext_calls=None, with_src: bool = True) -> dict:
    d = Path(_tempfile.mkdtemp())
    (d / "bm.json").write_text(_json.dumps(bm), encoding="utf-8")
    argv = [sys.executable, str(_SKILL_DIR / "cli.py"), "--entry-kind", "dbjob", "--batch-map", str(d / "bm.json"), "--output", str(d / "test-plan")]
    if with_src:
        argv += ["--src-root", str(_DBJ_SRC)]
    if ext_calls is not None:
        (d / "ext.json").write_text(_json.dumps(ext_calls), encoding="utf-8")
        argv += ["--external-calls", str(d / "ext.json")]
    r = _subprocess.run(argv, capture_output=True, text=True)
    try:
        out = _json.loads(r.stdout)
    except _json.JSONDecodeError:
        out = {"test_cases": [], "notes": [], "_stderr": r.stderr}
    out["ids"] = [tc["id"] for tc in out.get("test_cases", [])]
    out["_rc"] = r.returncode
    out["_dir"] = str(d / "test-plan")
    return out


_dn = _plan_dbjob(_dbj_bm("dbscheduler-notify-user"))
check("REQ-364a: notify-user success_ 항상", "success_dbschedulerNotifyUser" in _dn["ids"], True)
check("REQ-364b: notify-user — 본문 throw 분기 → failure_", "failure_dbschedulerNotifyUser" in _dn["ids"], True)
check("REQ-364b: 소스 없으면(--src-root 없고 batch-map 위치 추론 불가) failure_ 미생성 + note",
      ("failure_dbschedulerNotifyUser" in _plan_dbjob(_dbj_bm("dbscheduler-notify-user"), with_src=False)["ids"],
       any("failure_" in n for n in _plan_dbjob(_dbj_bm("dbscheduler-notify-user"), with_src=False)["notes"])), (False, True))
check("REQ-364c: insert 전용 테이블이면 noTarget_ 없음", "noTarget_dbschedulerNotifyUser" in _dn["ids"], False)
_dv = [i for i in _dn["ids"] if i.startswith("dataVariant_dbschedulerNotifyUser_")]
check("REQ-364e: one-time + java_builtin → dataVariant_ 1~2개", 1 <= len(_dv) <= 2, True)
check("REQ-364f/g: notify-user 는 inject/serialized 케이스 없음",
      [i for i in _dn["ids"] if i.startswith(("injectSuccess_", "injectFailure_", "serializedDelta_"))], [])
_ds = _plan_dbjob(_dbj_bm("jobrunr-settle-daily"))
check("REQ-364c: settle-daily read_write 테이블 → noTarget_", "noTarget_jobrunrSettleDaily" in _ds["ids"], True)
check("REQ-364e: recurring 은 dataVariant_ 없음", any(i.startswith("dataVariant_") for i in _ds["ids"]), False)
check("REQ-364b: throw 없는 settle-daily 는 failure_ 없음", "failure_jobrunrSettleDaily" in _ds["ids"], False)
_dm = _plan_dbjob(_dbj_bm("dbscheduler-send-mail"))
check("REQ-364f: trigger.path=inject → injectSuccess_/injectFailure_", ("injectSuccess_dbschedulerSendMail" in _dm["ids"], "injectFailure_dbschedulerSendMail" in _dm["ids"]), (True, True))
check("REQ-364e: java_custom 은 dataVariant_ 없음", any(i.startswith("dataVariant_") for i in _dm["ids"]), False)
_bm_ser = _dbj_bm("dbscheduler-purge-expired")
_bm_ser["isolation"] = dict(_bm_ser["isolation"], mode="serialized")
check("REQ-364g: serialized → serializedDelta_", "serializedDelta_dbschedulerPurgeExpired" in _plan_dbjob(_bm_ser)["ids"], True)
_bm_ext = _dbj_bm("dbscheduler-notify-user")
_bm_ext["external_isolation"] = {"mode": "lock", "externals": ["com.example.dbjob.service.PartnerClient"], "url_properties": [], "source": "x"}
check("REQ-364d: 외부 호출 → externalDependencyError_<x>_<ext>", "externalDependencyError_dbschedulerNotifyUser_partner" in _plan_dbjob(_bm_ext)["ids"], True)
check("REQ-364d: 외부 호출 없으면 externalDependencyError_ 없음", any(i.startswith("externalDependencyError_") for i in _dn["ids"]), False)
_bm_uns = _dbj_bm("dbscheduler-notify-user")
_bm_uns["generation"] = "unsupported"
_bm_uns["generation_reasons"] = ["unsupported_version: db-scheduler 15"]
_du = _plan_dbjob(_bm_uns)
check("REQ-364h: unsupported → 케이스 0개 + 사유 note", (_du["ids"], any("unsupported_version" in n for n in _du["notes"])), ([], True))
check("REQ-364: 산출 md 파일 저장 (file_stem)", (Path(_dn["_dir"]) / "dbscheduler-notify-user.md").is_file(), True)
# 최종 리뷰 #3: one-time 판정은 kind 이름 접미가 아니라 어댑터 capabilities(kind).schedule
sys.path.insert(0, str(_REPO / "skills"))
sys.path.insert(0, str(_REPO / "skills/common_lib/selftest_support/fake_dbjob"))
from common_lib.dbjob_adapters import registry as _dreg  # noqa: E402
import fake_v1 as _fake_v1  # noqa: E402


class _OddKindFake(_fake_v1.FakeV1):
    """one-time kind 이름이 'onetime' 으로 끝나지 않고, recurring kind 가 'onetime' 으로 끝나는 가짜 어댑터."""
    id, lib = "fake_oddkind", "fakeodd"
    trigger_kinds = ("fakeodd.not_onetime", "fakeodd.single")
    _CAPS = {"fakeodd.not_onetime": _fake_v1.FakeV1._CAPS["fakesched.recurring"], "fakeodd.single": _fake_v1.FakeV1._CAPS["fakesched.onetime"]}


def _odd_bm(kind, enc="java_builtin", adapter="fake_oddkind"):
    return {"adapter": adapter, "lib": "fakeodd", "trigger": {"kind": kind}, "data": {"encoding": enc}}


_dreg.register(_OddKindFake)
try:
    _odd_notes = []
    check("#3: 접미가 'onetime' 이 아닌 one-time kind 도 dataVariant_ (capabilities.schedule)",
          pt._dbjob_data_variants(_odd_bm("fakeodd.single"), _odd_notes), ["empty", "maxLength"])
    check("#3: 'onetime' 으로 끝나는 recurring kind 는 dataVariant_ 없음", pt._dbjob_data_variants(_odd_bm("fakeodd.not_onetime"), _odd_notes), [])
    check("#3: 정상 경로는 note 없음", _odd_notes, [])
finally:
    _dreg.unregister(_OddKindFake.id)
_odd_notes = []
check("#3: 어댑터를 못 찾으면 dataVariant_ 없음 + note", (pt._dbjob_data_variants(_odd_bm("fakeodd.single", adapter="nope_v1"), _odd_notes),
      any("nope_v1" in n for n in _odd_notes)), ([], True))
_LISTENER_BM = _REPO / "skills/common_lib/selftest_support/entry_point_inputs/message_listener.json"   # #25: Task 0 이 커밋한 사본(gitignore 산출물 비의존)
check("C18: plan-tests 잘못된 kind", _plan_rc(["--entry-kind", "dbjob", "--batch-map", str(_LISTENER_BM)]), 2)
check("C18: plan-tests dbjob 은 --batch-map 필수", _plan_rc(["--entry-kind", "dbjob"]), 2)


# ─── 4a resident_loop 계획 (REQ-505b, 532b) + 미지원 건너뜀 (REQ-503c) ───
_rbm = {"kind": "resident_loop", "name": "a.HeartbeatRunner#run", "start_method": {"class": "a.HeartbeatRunner", "method": "run"},
        "observe": {"target": {"kind": "db_write", "table": "heartbeat", "access": "insert", "predicate": None}, "window_s": 60, "min_effects": 1},
        "loop": {"period": {"source": {"key": "app.heartbeat.period-ms", "default": "120000"}, "literal_ms": None}},
        "cohabitants": [{"name": "a.Cleanup#purge", "controllable": True}], "cohabitants_uncontrolled": ["a.Outbox#start"]}
_rc, _rn = pt.build_scheduled_plan(_rbm)
check("REQ-505b: resident_loop → happyPath_<m>_observed + periodShrink_<m>_twice", [c["id"] for c in _rc], ["happyPath_run_observed", "periodShrink_run_twice"])
check("REQ-532b: 관측 대상·주기 축소 값·동거 무력화 사후 단언", (_rc[0]["expected"]["await_effect"]["table"], _rc[1]["expected"]["period_override"],
      _rc[1]["expected"]["min_effects"], _rc[0]["expected"]["coexisting_effect_zero"]), ("heartbeat", "--app.heartbeat.period-ms=15000", 2, ["a.Cleanup#purge"]))
_short = pt.build_scheduled_plan(dict(_rbm, loop={"period": {"source": {"key": "app.heartbeat.period-ms", "default": "5000"}, "literal_ms": None}}))
check("REQ-532b: 기본 주기 ≤ 관측 창이면 주기 축소 케이스를 만들지 않는다 — 재정의 없이도 2회라 실패할 수 없음 (S-I3)",
      ([c["id"] for c in _short[0]], "periodShrink 생략" in _short[1]), (["happyPath_run_observed"], True))
_unit = pt.build_scheduled_plan(dict(_rbm, loop={"period": {"source": {"key": "app.heartbeat.period", "default": "120", "unit": "SECONDS"}, "literal_ms": None}}))
check("REQ-532b: 주기 단위가 ms 가 아니면 주기 축소 케이스를 만들지 않는다 (Task 9 note)",
      ([c["id"] for c in _unit[0]], "periodShrink 생략" in _unit[1]), (["happyPath_run_observed"], True))
_unit2 = pt.build_scheduled_plan(dict(_rbm, loop={"period": {"source": {"key": "app.heartbeat.period", "default": "300", "unit": "SECONDS"}, "literal_ms": None}}))
check("REQ-532b: unit=SECONDS, default 300 → periodShrink 없음 + note 에 단위 명시",
      ([c["id"] for c in _unit2[0]], "SECONDS" in _unit2[1]), (["happyPath_run_observed"], True))
_unk = pt.build_scheduled_plan(dict(_rbm, loop={"period": {"source": {"key": "app.heartbeat.period-ms", "default": None}, "literal_ms": None}}))
check("REQ-532b: 기본 주기를 모르면 note 가 None ms 대신 '기본 주기를 알 수 없음'",
      ("기본 주기를 알 수 없음" in _unk[1], "None" in _unk[1]), (True, False))
check("REQ-532b: 축소 값 < 기본 주기", int(_rc[1]["expected"]["period_override"].split("=")[1]) < 120000, True)
_xml_bm = {"kind": "batch_job", "name": "archiveJob",
           "source_file": str(_SKILL_DIR.parent.parent / "tests/spring-batch-plain/src/main/resources/jobs/archive-job.xml"),
           "steps": [{"name": "archiveStep", "type": "tasklet", "tasklet": {"class": "com.example.plain.tasklet.ArchiveTasklet", "start_method": "execute"}}]}
check("REQ-510b: XML Job(F2) source_file → 형제 src/main/java 의 tasklet 을 focal 로 (sys.exit 없음 — S-I1)", pt._batch_focal(_xml_bm),
      (str(_SKILL_DIR.parent.parent / "tests/spring-batch-plain/src/main/java/com/example/plain/tasklet/ArchiveTasklet.java"), "execute"))
check("REQ-505b: 주기 하드코딩 → 주기 축소 케이스 없음", [c["id"] for c in pt.build_scheduled_plan(dict(_rbm, loop={"period": {"source": None, "literal_ms": 2000}}))[0]],
      ["happyPath_run_observed"])
import json as _pj, subprocess as _psp  # noqa: E402
_ud = Path(tempfile.mkdtemp())
(_ud / "fixed.json").write_text(_pj.dumps({"kind": "batch_job", "name": "fixedMain", "generation": "unsupported", "generation_reasons": ["trigger_unavailable: x"]}), encoding="utf-8")
_up = _psp.run([sys.executable, str(_SKILL_DIR / "cli.py"), "--entry-kind", "batch", "--batch-map", str(_ud / "fixed.json"), "--output", str(_ud / "plan")], capture_output=True, text=True)
_uj = _pj.loads(_up.stdout) if _up.stdout.strip().startswith("{") else {}
check("REQ-503c: unsupported 진입점 → 케이스 없이 건너뜀 목록·사유 출력 (exit 0)", (_up.returncode, _uj.get("test_cases"), _uj.get("skipped")),
      (0, [], [{"name": "fixedMain", "reasons": ["trigger_unavailable: x"]}]))
# S-I1: 실제 F2 archiveJob batch-map 으로 CLI 경로 (sys.exit 없이 focal 해석)
_ab = Path(tempfile.mkdtemp())
_ibp = _psp.run([sys.executable, str(_SKILL_DIR.parent / "inspect-batch" / "cli.py"), "--path", str(_SKILL_DIR.parent.parent / "tests/spring-batch-plain"),
                 "--job", "archiveJob", "--output", str(_ab / "bm")], capture_output=True, text=True)
_abm = sorted((_ab / "bm").glob("*.json"))
_ap = _psp.run([sys.executable, str(_SKILL_DIR / "cli.py"), "--entry-kind", "batch", "--batch-map", str(_abm[0]), "--output", str(_ab / "plan")],
               capture_output=True, text=True) if _abm else None
check("REQ-510b: plan-tests --entry-kind batch 가 F2 archiveJob batch-map 에서 종료하지 않는다 (S-I1)",
      (_ibp.returncode, _ap.returncode if _ap else None, "src/main/java 를 찾을 수 없습니다" in (_ap.stderr if _ap else "")), (0, 0, False))



# ─── 4b executor_task(F7·F8)·비 Boot quartz_job(F3·F5) 계획 (spec §8.4·§8.6·§11.1) ───
import re  # noqa: E402
_JXSRC = Path(tempfile.mkdtemp()) / "src/main/java/com/example/jx/Main.java"
_JXSRC.parent.mkdir(parents=True)
_JXSRC.write_text("\n".join(["package com.example.jx;", "public class Main {", "    public static void main(String[] a) {",
                             "        new Timer(\"cleanup\", true).scheduleAtFixedRate(new CleanupTask(), 1800000L, 1800000L);",   # 4
                             "        Timer timer = new Timer(\"pair\");",                                                         # 5
                             "        timer.scheduleAtFixedRate(new PairTaskA(), 1800000L, 1800000L);",                            # 6
                             "        timer",                                                                                      # 7
                             "            .scheduleAtFixedRate(new PairTaskB(), 1800000L, 1800000L);",                             # 8 (체인 둘째 줄)
                             "    }", "}"]) + "\n", encoding="utf-8")
_OBS = lambda table: {"target": {"kind": "db_write", "table": table, "access": "insert", "predicate": None}, "others": [], "window_s": 30, "min_effects": 1}


def _xbm(k, tkind, table, *, api="executor", runnable=("com.example.jx.Main", "tick"), reads=(), period=None, overrides=(), period_override=None,
         cohabitants=(), sites=(), line=None):
    site = {"class": "com.example.jx.Main", "method": "main", "line": line or 20 + k, "ordinal": k}
    return {"kind": "executor_task", "name": "com.example.jx.Main#main@%d" % k, "file_stem": "main-main-%d" % k, "pascal_name": "MainMain%d" % k,
            "source_file": str(_JXSRC), "runtime": "plain", "form": "F8", "generation": "supported",
            "task": {"api": api, "site": site, "runnable": {"class": runnable[0], "method": runnable[1]},
                     "initial_delay": {"literal_ms": 600000}, "period": period or {"literal_ms": 600000}},
            "site": site, "start_method": {"class": runnable[0], "method": runnable[1]},
            "trigger": {"kind": tkind, "paths": ["agent"] if tkind.endswith("hardcoded") else ["property"], "overrides": list(overrides),
                        "period_override": period_override},
            "effects": {"tables": [{"name": table, "access": "insert"}] + [{"name": r, "access": "read"} for r in reads], "url_properties": []},
            "observe": _OBS(table), "cohabitants": list(cohabitants), "cohabitants_uncontrolled": [],
            "agent": {"sites": [{"id": "%s:Main#main:%d" % (api, site["line"]), "class": site["class"], "method": "main", "line": site["line"],
                                 "action": "fire", "role": "target"}] + list(sites), "quartz": []} if tkind.endswith("hardcoded") else {"sites": list(sites), "quartz": []}}


_ids = lambda plan: [c["id"] for c in plan[0]]
_byid = lambda plan: {c["id"]: c for c in plan[0]}
_x1 = pt.build_scheduled_plan(_xbm(1, "executor.externalized", "tick_log",
                                   period={"source": {"kind": "sysprop"}, "key": "tick.period.ms", "default_ms": 600000, "format": "ms", "unit_ms": 1},
                                   overrides=["--tick.initial.ms=0", "--SYNC_INITIAL_MS=2147483647"], period_override="--tick.period.ms=${PERIOD_MS}",
                                   cohabitants=[{"name": "com.example.jx.Main#main@2", "controllable": True, "via": "override"}]))
_x1c = _byid(_x1)
check("REQ-505b: executor_task externalized → executorProperty_<runnable method> + periodShrink_<m> (기본 주기 > 창)",
      _ids(_x1), ["executorProperty_tick", "periodShrink_tick"])
check("REQ-533a: executorProperty expected — trigger_path·override_args(첫 지연 0 + 동거 무력화)·min_effects·window_s·동거 효과 0",
      {k: _x1c.get("executorProperty_tick", {}).get("expected", {}).get(k) for k in ("trigger_path", "override_args", "min_effects", "window_s", "coexisting_effect_zero")},
      {"trigger_path": "property", "override_args": ["--tick.initial.ms=0", "--SYNC_INITIAL_MS=2147483647"], "min_effects": 1, "window_s": 30,
       "coexisting_effect_zero": ["com.example.jx.Main#main@2"]})
check("REQ-533a: periodShrink — 주기 재정의 창/4 ms, min_effects 2 (4a E-3)",
      {k: _x1c.get("periodShrink_tick", {}).get("expected", {}).get(k) for k in ("trigger_path", "override_args", "min_effects")},
      {"trigger_path": "property", "override_args": ["--tick.initial.ms=0", "--SYNC_INITIAL_MS=2147483647", "--tick.period.ms=7500"], "min_effects": 2})
_x3 = pt.build_scheduled_plan(_xbm(3, "executor.externalized", "export_log",
                                   period={"source": {"kind": "classpath_file", "file": "app.properties"}, "key": "export.period.ms", "default_ms": None,
                                           "format": "ms", "unit_ms": 1}, overrides=["--export.initial.ms=0"], period_override="--export.period.ms=${PERIOD_MS}"))
check("REQ-533a: 기본 주기를 모르면 periodShrink 없음 + note (4a E-3)", (_ids(_x3), "periodShrink 생략" in _x3[1]), (["executorProperty_tick"], True))
_x1s = pt.build_scheduled_plan(_xbm(1, "executor.externalized", "tick_log", overrides=["--tick.initial.ms=0"], period_override="--tick.period.ms=${PERIOD_MS}",
                                    period={"source": {"kind": "sysprop"}, "key": "tick.period.ms", "default_ms": 20000, "format": "ms", "unit_ms": 1}))
check("REQ-533a: 기본 주기 ≤ 창이면 periodShrink 없음 (실패할 수 없는 케이스 금지)", _ids(_x1s), ["executorProperty_tick"])
_x4 = pt.build_scheduled_plan(_xbm(4, "timer.hardcoded", "cleanup_log", api="timer", runnable=("com.example.jx.CleanupTask", "run"), line=4,
                                   overrides=["--tick.initial.ms=2147483647"]))
_x4c = _x4[0][0] if _x4[0] else {}
check("REQ-505b: executor_task hardcoded → executorAgent_<m> (agent_period_ms None, 기준선 증가분 단언)",
      (_ids(_x4), {k: _x4c.get("expected", {}).get(k) for k in ("trigger_path", "agent_period_ms", "override_args", "baseline_delta")}),
      (["executorAgent_run"], {"trigger_path": "agent", "agent_period_ms": None, "override_args": ["--tick.initial.ms=2147483647"], "baseline_delta": True}))
_x5 = pt.build_scheduled_plan(_xbm(5, "executor.hardcoded", "fail_attempt", runnable=("com.example.jx.Main", "runFailTask"), reads=("fail_marker",)))
_x5c = _byid(_x5)
check("REQ-536b: failure + control cases when attempt/marker tables present",
      _ids(_x5), ["executorAgent_runFailTask", "failureStops_runFailTask", "failureControl_runFailTask"])
check("REQ-536b: 실패 — 표식 setup·시도 기록 관측 뒤 3×2초 추가 0, agent period 2000 토큰",
      {k: _x5c.get("failureStops_runFailTask", {}).get("expected", {}).get(k)
       for k in ("trigger_path", "agent_period_ms", "override_args", "marker_table", "attempt_table", "marker_present", "quiet_s", "additional_attempts")},
      {"trigger_path": "agent", "agent_period_ms": 2000, "override_args": ["--bbtg.agent.period-ms=2000"], "marker_table": "fail_marker",
       "attempt_table": "fail_attempt", "marker_present": True, "quiet_s": 6, "additional_attempts": 0})
check("REQ-536b: 대조군 — 표식 없음, 창 안 시도 기록 ≥ 2",
      {k: _x5c.get("failureControl_runFailTask", {}).get("expected", {}).get(k) for k in ("marker_present", "min_effects", "window_s", "agent_period_ms", "override_args")},
      {"marker_present": False, "min_effects": 2, "window_s": 30, "agent_period_ms": 2000, "override_args": ["--bbtg.agent.period-ms=2000"]})
check("REQ-536b: 표식 테이블이 없으면 실패·대조군 케이스 없음",
      _ids(pt.build_scheduled_plan(_xbm(5, "executor.hardcoded", "fail_attempt", runnable=("com.example.jx.Main", "runFailTask"), reads=("settle_input",)))),
      ["executorAgent_runFailTask"])
check("REQ-536b: TaskScheduler 작업은 예외 뒤에도 계속되므로(Spring ErrorHandler) 실패 케이스 없음",
      _ids(pt.build_scheduled_plan(_xbm(5, "task_scheduler.hardcoded", "fail_attempt", api="task_scheduler", runnable=("a.R", "go"), reads=("fail_marker",)))),
      ["executorAgent_go"])
_x5e = pt.build_scheduled_plan(_xbm(5, "executor.externalized", "fail_attempt", runnable=("com.example.jx.Main", "runFailTask"), reads=("fail_marker",),
                                    overrides=["--fail.initial.ms=0"], period_override="--fail.period.ms=${PERIOD_MS}",
                                    period={"source": {"kind": "sysprop"}, "key": "fail.period.ms", "default_ms": 1000, "format": "ms", "unit_ms": 1}))
check("REQ-536b: 외부화 대상의 실패 케이스는 주기 재정의 2000 (agent 토큰 없음)",
      {k: _byid(_x5e).get("failureStops_runFailTask", {}).get("expected", {}).get(k) for k in ("trigger_path", "override_args", "agent_period_ms")},
      {"trigger_path": "property", "override_args": ["--fail.initial.ms=0", "--fail.period.ms=2000"], "agent_period_ms": None})
_PAIR_B = {"name": "com.example.jx.Main#main@7", "form": "F8", "controllable": True, "via": "agent", "trigger_kind": "timer.hardcoded",
           "effects": {"tables": [{"name": "timer_b_log", "access": "insert"}]}, "site": {"class": "com.example.jx.Main", "method": "main", "line": 8, "ordinal": 7}}
_CLEAN = {"name": "com.example.jx.Main#main@4", "form": "F8", "controllable": True, "via": "agent", "trigger_kind": "timer.hardcoded",
          "effects": {"tables": [{"name": "cleanup_log", "access": "insert"}]}, "site": {"class": "com.example.jx.Main", "method": "main", "line": 4, "ordinal": 4}}
_AG = [{"id": "timer:Main#main:4", "class": "com.example.jx.Main", "method": "main", "line": 4, "action": "suppress", "role": "cohabitant", "of": _CLEAN["name"]},
       {"id": "timer:Main#main:8", "class": "com.example.jx.Main", "method": "main", "line": 8, "action": "suppress", "role": "cohabitant", "of": _PAIR_B["name"]}]
_x6 = pt.build_scheduled_plan(_xbm(6, "timer.hardcoded", "pair_attempt", api="timer", runnable=("com.example.jx.PairTaskA", "run"), reads=("pair_marker",),
                                   line=6, cohabitants=[_CLEAN, _PAIR_B], sites=_AG))
_x6c = _byid(_x6)
check("REQ-536c: timer sibling cases (같은 Timer 수신자 변수의 형제만 — 인라인 new Timer 는 제외)",
      _ids(_x6), ["executorAgent_run", "timerSiblingStopsOnFailure_run", "timerSiblingControl_run"])
check("REQ-536c: 형제 실패 — 형제 사이트 fire 토큰 + period 2000, 형제 효과 증가 0",
      {k: _x6c.get("timerSiblingStopsOnFailure_run", {}).get("expected", {}).get(k)
       for k in ("trigger_path", "agent_period_ms", "override_args", "marker_table", "attempt_table", "sibling", "sibling_effect", "sibling_increase", "quiet_s")},
      {"trigger_path": "agent", "agent_period_ms": 2000, "override_args": ["--bbtg.agent.period-ms=2000", "--bbtg.agent.fire=timer:Main#main:8"],
       "marker_table": "pair_marker", "attempt_table": "pair_attempt", "sibling": "com.example.jx.Main#main@7", "sibling_effect": "timer_b_log",
       "sibling_increase": 0, "quiet_s": 6})
check("REQ-536c: 형제 대조군 — 표식 없음, 형제 효과 창 안 ≥ 2, 무력화 대상에서 형제 제외",
      {k: _x6c.get("timerSiblingControl_run", {}).get("expected", {}).get(k) for k in ("marker_present", "sibling_effect", "min_effects", "coexisting_effect_zero")},
      {"marker_present": False, "sibling_effect": "timer_b_log", "min_effects": 2, "coexisting_effect_zero": ["com.example.jx.Main#main@4"]})
check("REQ-536c: 실패·대조군 케이스 id 가 E2E 이름 규칙((?i)error|fail · (?i)control|baseline)에 맞는다",
      [bool(re.search(r"(?i)error|fail", i)) for i in _ids(_x6)[1:2] + _ids(_x5)[1:2]] + [bool(re.search(r"(?i)control|baseline", i)) for i in _ids(_x6)[2:] + _ids(_x5)[2:]],
      [True] * 4)
_x6n = pt.build_scheduled_plan(_xbm(6, "timer.hardcoded", "pair_attempt", api="timer", runnable=("com.example.jx.PairTaskA", "run"), reads=("pair_marker",),
                                    line=6, cohabitants=[_CLEAN], sites=_AG[:1]))
check("REQ-536c: 같은 Timer 형제가 없으면 자기 작업의 실패·대조군(536b 형태)", _ids(_x6n), ["executorAgent_run", "failureStops_run", "failureControl_run"])


def _qbm(name, tkind, paths, table, *, runtime="spring", form="F3", overrides=(), others=(), reads=(), urls=(), cohabitants=()):
    sched, key = name.split("/", 1)
    return {"kind": "quartz_job", "name": name, "runtime": runtime, "form": form, "generation": "supported",
            "file_stem": "x-%s" % sched.lower(), "pascal_name": "X%s" % sched,
            "start_method": {"class": "com.example.sq.J", "method": "execute"},
            "trigger": {"kind": tkind, "paths": list(paths), "overrides": list(overrides), "prefer": "property"},
            "quartz": {"sched_name": sched, "job_key": key, "trigger_key": key + "Trigger", "table_prefix": "QRTZ_",
                       "job_store_type": tkind.split(".")[1]},
            "effects": {"tables": [{"name": r, "access": "read"} for r in reads] + [{"name": table, "access": "insert"}]
                        + [{"name": o, "access": "insert"} for o in others], "url_properties": list(urls)},
            "observe": dict(_OBS(table), others=list(others)), "cohabitants": list(cohabitants), "cohabitants_uncontrolled": [],
            "isolation": {"mode": "db_per_test"}, "parallel_safety": {"tables": [{"name": table.upper(), "access": "insert"}]}}


_qs = pt.build_scheduled_plan(_qbm("settleScheduler/settle.settleJob", "quartz.ram", ["property"], "settle_result", reads=("settle_input",),
                                   others=("settle_error",), urls=("partner.base-url",), overrides=["--quartz.settle.cron=${FIRE_CRON_QUARTZ}"]))
_qsc = _byid(_qs)
check("REQ-505b: non-Boot quartz_job RAM 설정값 크론 → quartzProperty_<job> + 실패 시나리오 jobFailure_<job> (536a)",
      _ids(_qs), ["quartzProperty_settleJob", "jobFailure_settleJob"])
check("REQ-531e: quartzProperty expected — ${FIRE_CRON_QUARTZ} 재정의 + assertFiredWithin",
      {k: _qsc.get("quartzProperty_settleJob", {}).get("expected", {}).get(k) for k in ("trigger_path", "override_args", "min_effects", "window_s", "assert_fired_within")},
      {"trigger_path": "property", "override_args": ["--quartz.settle.cron=${FIRE_CRON_QUARTZ}"], "min_effects": 1, "window_s": 30, "assert_fired_within": True})
check("REQ-536a: jobFailure — 입력 오류 표식 행, 대상 롤백, 오류 행 1, 외부 호출 0",
      {k: _qsc.get("jobFailure_settleJob", {}).get("expected", {}).get(k)
       for k in ("trigger_path", "input_table", "error_table", "error_rows", "target_unchanged", "external_calls")},
      {"trigger_path": "property", "input_table": "settle_input", "error_table": "settle_error", "error_rows": 1, "target_unchanged": "settle_result",
       "external_calls": {"partner.base-url": 0}})
_qa = pt.build_scheduled_plan(_qbm("archiveSched/archive.archiveJob", "quartz.jdbc", ["jdbc_nudge"], "archive_log"))
check("REQ-531a: non-Boot quartz_job JDBC → quartzNudge_<job> (SCHED_NAME·트리거 키·접두로 한정)",
      (_ids(_qa), {k: (_qa[0][0] if _qa[0] else {}).get("expected", {}).get(k) for k in ("trigger_path", "sched_name", "trigger_key", "table_prefix")}),
      (["quartzNudge_archiveJob"], {"trigger_path": "jdbc_nudge", "sched_name": "archiveSched", "trigger_key": "archive.archiveJobTrigger",
                                    "table_prefix": "QRTZ_"}))
_qp = pt.build_scheduled_plan(_qbm("purgeScheduler/purge.purgeJob", "quartz.ram", ["agent"], "purge_log", runtime="plain", form="F5"))
_qpe = (_qp[0][0] if _qp[0] else {}).get("expected", {})
check("REQ-531d: non-Boot quartz_job RAM 하드코딩 → quartzAgent_<job> (agent_period_ms None)",
      (_ids(_qp), _qpe.get("trigger_path"), "agent_period_ms" in _qpe, _qpe.get("agent_period_ms")), (["quartzAgent_purgeJob"], "agent", True, None))
check("REQ-594a: Boot quartz_job(runtime boot) 은 2차 케이스 그대로",
      _ids(pt.build_scheduled_plan(dict(_qbm("s/settle.settleJob", "quartz.ram", ["property"], "settle_result"), runtime="boot", form="F4"))),
      ["quartzHappyPath_settleJob_property"])
_PEER_B = {"name": "schedB/report.dailyReport", "form": "F3", "controllable": True, "via": "agent",
           "quartz": {"sched_name": "schedB", "job_key": "report.dailyReport", "job_store_type": "jdbc", "table_prefix": "QRTZ_"},
           "effects": {"tables": [{"name": "report_b", "access": "insert"}]}}
_qA = pt.build_scheduled_plan(_qbm("schedA/report.dailyReport", "quartz.jdbc", ["jdbc_nudge"], "report_a", cohabitants=[_PEER_B]), peers=["schedB"])
check("REQ-531c: sharedStoreIsolation when another SCHED_NAME shares prefix",
      (_ids(_qA), {k: _byid(_qA).get("sharedStoreIsolation_dailyReport", {}).get("expected", {}).get(k) for k in ("trigger_path", "peer_schedulers", "peer_effect_zero")}),
      (["quartzNudge_dailyReport", "sharedStoreIsolation_dailyReport"],
       {"trigger_path": "jdbc_nudge", "peer_schedulers": ["schedB"], "peer_effect_zero": ["report_b"]}))
check("REQ-531c: 공유 접두 스케줄러가 없으면 sharedStoreIsolation 없음",
      _ids(pt.build_scheduled_plan(_qbm("schedA/report.dailyReport", "quartz.jdbc", ["jdbc_nudge"], "report_a", cohabitants=[_PEER_B]), peers=[])),
      ["quartzNudge_dailyReport"])
# peer 는 batch-map 동거 항목의 quartz{sched_name, job_store_type, table_prefix} 만으로 정한다 — RAM·같은 SCHED·다른 접두·저장 정보 없음은 제외
_mkco = lambda sched, store, prefix, table: {"name": "%s/report.x" % sched, "controllable": True, "via": "agent",
                                             "quartz": dict({"sched_name": sched, "job_key": "report.x"}, **({"job_store_type": store, "table_prefix": prefix} if store else {})),
                                             "effects": {"tables": [{"name": table, "access": "insert"}]}}
_qcoh = [_PEER_B, _mkco("ram", "ram", "QRTZ_", "ram_log"), _mkco("schedA", "jdbc", "QRTZ_", "same_log"), _mkco("schedP", "jdbc", "T_", "p_log"),
         _mkco("legacy", None, None, "legacy_log")]
_qmap = _qbm("schedA/report.dailyReport", "quartz.jdbc", ["jdbc_nudge"], "report_a", cohabitants=_qcoh)
check("REQ-531c: quartz_shared_store_peers — 같은 접두 JDBC 이고 SCHED_NAME 이 다른 동거만 (RAM·같은 SCHED·다른 접두·저장 정보 없음 제외)",
      (pt.quartz_shared_store_peers(_qmap), _byid(pt.build_scheduled_plan(_qmap)).get("sharedStoreIsolation_dailyReport", {}).get("expected", {}).get("peer_effect_zero")),
      (["schedB"], ["report_b"]))
# CLI: index.json 없음(--list --no-save 경로)과 서로 다른 index.json 이 있는 경우 같은 계획 — batch-map 밖 산출물에 기대지 않는다
_qruns = []
for _with_index in (False, True):
    _qd = Path(tempfile.mkdtemp())
    (_qd / "x-scheda.json").write_text(_pj.dumps(_qmap), encoding="utf-8")
    if _with_index:
        (_qd / "index.json").write_text(_pj.dumps({"entry_points": [
            {"kind": "quartz_job", "name": "schedZ/report.z", "file_stem": "x-z", "trigger_kind": "quartz.jdbc", "sched_name": "schedZ"},
            {"kind": "quartz_job", "name": "ram/r.r", "file_stem": "x-ram", "trigger_kind": "quartz.jdbc", "sched_name": "ram"}]}), encoding="utf-8")
    _qcli = _psp.run([sys.executable, str(_SKILL_DIR / "cli.py"), "--entry-kind", "scheduled", "--batch-map", str(_qd / "x-scheda.json"), "--output", str(_qd / "plan")],
                     capture_output=True, text=True)
    _qj = _pj.loads(_qcli.stdout) if _qcli.stdout.strip().startswith("{") else {}
    _qruns.append((_qcli.returncode, [c["id"] for c in _qj.get("test_cases", [])],
                   [c["expected"].get("peer_schedulers") for c in _qj.get("test_cases", []) if c["id"].startswith("sharedStoreIsolation_")],
                   (_qd / "plan" / "x-scheda.md").is_file(), _qj.get("class")))
check("REQ-531c: same plan with and without index.json (--no-save path) — peer 는 batch-map 만으로",
      _qruns, [(0, ["quartzNudge_dailyReport", "sharedStoreIsolation_dailyReport"], [["schedB"]], True, "XschedA")] * 2)
# F-5: this.timer.<등록>( 형태도 같은 Timer 형제로 판정하고, 판정 근거를 note 에 남긴다
_JXSRC2 = Path(tempfile.mkdtemp()) / "Main.java"
_JXSRC2.write_text("\n".join(["class Main {", "  void start() {", "    this.timer.scheduleAtFixedRate(new PairTaskA(), 1L, 1L);",
                               "    this.timer.scheduleAtFixedRate(new PairTaskB(), 1L, 1L);", "  }", "}"]) + "\n", encoding="utf-8")
_x6t_bm = _xbm(6, "timer.hardcoded", "pair_attempt", api="timer", runnable=("com.example.jx.PairTaskA", "run"), reads=("pair_marker",), line=3,
               cohabitants=[dict(_PAIR_B, site=dict(_PAIR_B["site"], line=4))],
               sites=[dict(_AG[1], id="timer:Main#main:4", line=4)])
_x6t_bm["source_file"] = str(_JXSRC2)
_x6t = pt.build_scheduled_plan(_x6t_bm)
check("REQ-536c: this.timer 수신자도 같은 Timer 형제 + note 에 판정 근거",
      (_ids(_x6t), "같은 Timer 형제: 수신자 변수 timer" in _x6t[1]), (["executorAgent_run", "timerSiblingStopsOnFailure_run", "timerSiblingControl_run"], True))
check("REQ-536c: 형제 없음 판정 근거도 note 에 (인라인 new Timer / 형제 없는 변수)",
      ("같은 Timer 형제 없음" in _x6n[1], "같은 Timer 형제 없음" in pt.build_scheduled_plan(_xbm(4, "timer.hardcoded", "cleanup_log", api="timer",
                                                                                               runnable=("com.example.jx.CleanupTask", "run"), reads=("pair_marker",), line=4))[1]),
      (True, True))
_xd = Path(tempfile.mkdtemp())
(_xd / "main-main-5.json").write_text(_pj.dumps(_xbm(5, "executor.hardcoded", "fail_attempt", runnable=("com.example.jx.Main", "runFailTask"),
                                                      reads=("fail_marker",))), encoding="utf-8")
_xcli = _psp.run([sys.executable, str(_SKILL_DIR / "cli.py"), "--entry-kind", "scheduled", "--batch-map", str(_xd / "main-main-5.json"), "--output", str(_xd / "plan")],
                 capture_output=True, text=True)
_xj = _pj.loads(_xcli.stdout) if _xcli.stdout.strip().startswith("{") else {}
check("REQ-505b: CLI --entry-kind scheduled 가 executor_task 를 받고 저장 file_stem·pascal_name 으로 산출",
      (_xcli.returncode, _xj.get("class"), (_xd / "plan" / "main-main-5.md").is_file(), [c["id"] for c in _xj.get("test_cases", [])]),
      (0, "MainMain5", True, ["executorAgent_runFailTask", "failureStops_runFailTask", "failureControl_runFailTask"]))


# ─── 4b Task 19: 무력화한 동거 작업의 효과 테이블을 무력화 불가 동거 작업도 쓰면 효과 0 단언 불가 (E2E-F10 forms-mixed StatsPoller 실측) ───
_mx = _xbm(1, "executor.hardcoded", "mix_stats", runnable=("com.example.mix.StatsPoller", "collect"),
           cohabitants=[{"name": "com.example.mix.LedgerLoop#init", "form": "F6a", "controllable": False, "via": "none",
                         "effects": {"tables": [{"name": "mix_ledger", "access": "insert"}], "url_properties": []}},
                        {"name": "com.example.mix.CleanupJob#purge", "form": "F6c", "controllable": False, "via": "none",
                         "effects": {"tables": [{"name": "MIX_CLEANUP", "access": "read_write"}], "url_properties": []}},
                        {"name": "com.example.mix.LedgerPoller#start@1", "form": "F7", "controllable": True, "via": "agent",
                         "effects": {"tables": [{"name": "MIX_LEDGER", "access": "insert"}], "url_properties": []}},
                        {"name": "com.example.mix.OtherPoller#start@1", "form": "F7", "controllable": True, "via": "agent",
                         "effects": {"tables": [{"name": "mix_other", "access": "insert"}], "url_properties": []}}])
_mx["cohabitants_uncontrolled"] = ["com.example.mix.CleanupJob#purge", "com.example.mix.LedgerLoop#init"]
_mxc = _byid(pt.build_scheduled_plan(_mx)).get("executorAgent_collect", {}).get("expected", {})
check("REQ-542a: 무력화 불가 동거(LedgerLoop)와 효과 테이블이 겹치는 무력화 동거(LedgerPoller)는 coexisting_effect_zero 에서 뺀다 (대소문자 무시)",
      (_mxc.get("coexisting_effect_zero"), _mxc.get("uncontrolled")),
      (["com.example.mix.OtherPoller#start@1"], ["com.example.mix.CleanupJob#purge", "com.example.mix.LedgerLoop#init"]))

# ─── fix wave B·C: F6c 주입 경로(injection.mode=agent)도 무력화한 F7 동거의 효과 0 을 계획한다 — 손으로 넣고 빼던 단언을 plan 으로 (task-19 #3) ───
_mix_cl = {**_BM_S, "name": "com.example.mix.CleanupJob#purge", "file_stem": "cleanup-job-purge", "pascal_name": "CleanupJobPurge", "shedlock": None,
           "trigger": {**_BM_S["trigger"], "kind": "scheduled.hardcoded", "property": None, "paths": ["inject"], "prefer": "inject", "overrides": []},
           "start_method": {"class": "com.example.mix.CleanupJob", "method": "purge", "async": False, "transactional": False},
           "parallel_safety": {"verdict": "shared_scan", "tables": [{"name": "MIX_CLEANUP", "access": "delete"}]},
           "injection": {"supported": True, "mode": "agent"},
           "cohabitants": [{"name": "com.example.mix.AuditPoller#start@1", "form": "F7", "controllable": True, "via": "agent",
                            "effects": {"tables": [{"name": "mix_audit", "access": "insert"}], "url_properties": []}},
                           {"name": "com.example.mix.LedgerPoller#start@1", "form": "F7", "controllable": True, "via": "agent",
                            "effects": {"tables": [{"name": "mix_ledger", "access": "insert"}], "url_properties": []}},
                           {"name": "com.example.mix.StatsPoller#start@1", "form": "F7", "controllable": True, "via": "agent",
                            "effects": {"tables": [{"name": "mix_stats", "access": "insert"}], "url_properties": []}},
                           {"name": "com.example.mix.LedgerLoop#init", "form": "F6a", "controllable": False, "via": "none",
                            "effects": {"tables": [{"name": "mix_ledger", "access": "insert"}], "url_properties": []}}],
           "cohabitants_uncontrolled": ["com.example.mix.LedgerLoop#init"]}
_mcl = _plan_scheduled(_mix_cl)["test_cases_by_id"]
check("REQ-542a(fix wave B·C): F6c inject cases with injection.mode=agent plan coexisting_effect_zero (minus tables an uncontrolled F6a loop also writes)",
      [(i, (_mcl.get(i) or {}).get("expected", {}).get("coexisting_effect_zero")) for i in ("happyPath_purge_invoke", "noTarget_purge")],
      [(i, ["com.example.mix.AuditPoller#start@1", "com.example.mix.StatsPoller#start@1"]) for i in ("happyPath_purge_invoke", "noTarget_purge")])
check("REQ-594(fix wave B): 2차 inject cases without injection.mode=agent carry no coexisting_effect_zero key (plan unchanged)",
      sorted(i for i, tc in _plan_scheduled(_BM_S)["test_cases_by_id"].items() if "coexisting_effect_zero" in tc.get("expected", {})), [])


# ---------------------------------------------------------------------------
# 4c: cron_main(F9) — 상주형은 scheduled 모드, 1회 실행형은 batch 모드 (spec §9·§11, plan Task 14)
# 입력 batch-map 은 여기서 만든다(inspect-batch·tree-sitter 비의존)
# ---------------------------------------------------------------------------
import copy as _cm_copy  # noqa: E402
import json as _cm_json  # noqa: E402
import subprocess as _cm_sp  # noqa: E402

_CM_ROOT = Path(tempfile.mkdtemp())
(_CM_ROOT / "src/main/java/com/example/os").mkdir(parents=True)
(_CM_ROOT / "src/main/java/com/example/os/ExportMain.java").write_text(
    "package com.example.os;\npublic class ExportMain {\n    public static void main(String[] a) { }\n}\n", encoding="utf-8")


def _cm_bm(scheduler, tkind, handling, lifecycle="resident", m="settle", **over):
    bm = {"kind": "cron_main", "form": "F9", "runtime": "plain", "name": "com.example.cu.ReportMain#%s@2" % m, "scheduler": scheduler,
          "lifecycle": lifecycle, "file_stem": "report-main-%s" % m, "pascal_name": "ReportMain" + m.capitalize(),
          "source_file": str(_CM_ROOT / "src/main/java/com/example/os/ExportMain.java"),
          "start_method": {"class": "com.example.cu.ReportMain", "method": m},
          "job": {"class": "com.example.cu.ReportMain", "method": m, "exception_handling": handling},
          "trigger": {"kind": tkind, "overrides": ["--report.cron=${FIRE_CRON_UNIX}"] if tkind.endswith(".externalized") else []},
          "effects": {"tables": [{"name": "%s_attempt" % m, "access": "insert"}, {"name": "%s_marker" % m, "access": "read"},
                                 {"name": "%s_result" % m, "access": "insert"}], "url_properties": []},
          "observe": {"target": {"kind": "db_write", "table": "%s_attempt" % m, "access": "insert", "predicate": None},
                      "others": ["%s_result" % m], "window_s": 120, "min_effects": 1},
          "cohabitants": [{"name": "com.example.cu.ReportMain#audit@1", "controllable": True, "via": "agent", "neutralized_by": "agent",
                           "effects": {"tables": [{"name": "audit_log", "access": "insert"}]}}],
          "cohabitants_uncontrolled": [], "injection": {"mode": "agent"}, "isolation": {"mode": "db_per_test"},
          "agent": {"sites": [], "quartz": [], "clock": None}, "generation": "supported", "generation_reasons": []}
    if tkind.endswith(".hardcoded") and scheduler in ("cron-utils", "cron4j"):
        action = "cronutils_fire" if scheduler == "cron-utils" else "cron4j_fire"
        bm["agent"]["sites"] = [{"id": "x", "class": "com.example.cu.ReportMain", "method": "%sLoop" % m, "line": 9, "action": action,
                                 "role": "target", "expr": "0 2 * * *"}]
    if tkind == "clock.hardcoded":
        bm["agent"]["clock"] = {"scope": ["com.example.hr"], "target": "02:00", "zone": "UTC", "lead_ms": 30000}
        bm["clock"] = {"target": "02:00", "scope": ["com.example.hr"]}
    if tkind == "clock.externalized":
        bm["trigger"]["overrides"] = ["--close.time=${FIRE_TIME}"]
    bm.update(over)
    return bm


_CM_OS = _cm_bm("one_shot", "oneshot", "propagates", lifecycle="terminating", m="export",
                name="com.example.os.ExportMain#export@0", file_stem="export-main-export", pascal_name="ExportMainExport",
                start_method={"class": "com.example.os.ExportMain", "method": "main"}, injection={"mode": "none"},
                effects={"tables": [{"name": "export_input", "access": "read"}, {"name": "export_result", "access": "insert"},
                                    {"name": "export_marker", "access": "read"}], "url_properties": ["partner.base-url"]},
                observe={"target": {"kind": "db_write", "table": "export_result", "access": "insert", "predicate": None}, "others": [],
                         "window_s": 30, "min_effects": 1},
                exit_code={"mapping": {"0": "success", "1": "uncaught exception", "2": "System.exit(2)", "3": "System.exit(3)"}},
                cohabitants=[])


def _cm_cli(bm, mode):
    d = Path(tempfile.mkdtemp())
    (d / "bm.json").write_text(_cm_json.dumps(bm), encoding="utf-8")
    r = _cm_sp.run([sys.executable, str(_SKILL_DIR / "cli.py"), "--entry-kind", mode, "--batch-map", str(d / "bm.json"), "--output", str(d / "tp")],
                   capture_output=True, text=True)
    try:
        out = _cm_json.loads(r.stdout)
    except ValueError:
        out = {}
    return r.returncode, out, r.stderr


def _cm_cases(bm, mode="scheduled"):
    cases, _note = pt.build_cron_main_plan(bm, mode)
    return {c["id"]: c["expected"] for c in cases}, [c["id"] for c in cases], _note


_CM_UNK = "unknown"
check("REQ-505b: cron_main resident cases per trigger.kind (cronProperty/cronAgent/clockProperty/clockShift)",
      [_cm_cases(_cm_bm(s, k, _CM_UNK, m=m))[1] for s, k, m in (("cron-utils", "cronutils.externalized", "report"), ("cron-utils", "cronutils.hardcoded", "settle"),
                                                              ("cron4j", "cron4j.externalized", "run"), ("cron4j", "cron4j.hardcoded", "execute"),
                                                              ("hand_rolled", "clock.externalized", "close"), ("hand_rolled", "clock.hardcoded", "close"))],
      [["cronProperty_report"], ["cronAgent_settle"], ["cronProperty_run"], ["cronAgent_execute"], ["clockProperty_close"], ["clockShift_close"]])
_cmp_by = _cm_cases(_cm_bm("cron-utils", "cronutils.externalized", "caught", m="report"))[0]["cronProperty_report"]
_cma_by = _cm_cases(_cm_bm("cron-utils", "cronutils.hardcoded", "propagates"))[0]["cronAgent_settle"]
_cms_by = _cm_cases(_cm_bm("hand_rolled", "clock.hardcoded", "propagates", m="close"))[0]["clockShift_close"]
check("REQ-505b: cron_main common expected — trigger_path/min_effects/window_s, override_args placeholder verbatim, agent{action}, clock{target,scope,lead_eff}",
      ((_cmp_by["trigger_path"], _cmp_by["override_args"], _cmp_by["min_effects"], _cmp_by["window_s"], _cmp_by.get("assert_fired_within")),
       (_cma_by["trigger_path"], _cma_by["agent"], _cma_by["override_args"]),
       (_cms_by["trigger_path"], _cms_by["clock"], _cms_by["coexisting_effect_zero"])),
      (("property", ["--report.cron=${FIRE_CRON_UNIX}"], 1, 120, True),
       ("agent", {"action": "cronutils_fire", "period_ms": None}, []),
       ("agent", {"target": "02:00", "scope": ["com.example.hr"], "lead_eff": 30000}, ["com.example.cu.ReportMain#audit@1"])))
check("REQ-533c: cronAgent_/clockShift_ assert increase ≥ 1 only",
      [(e["min_effects"], e.get("increase_only"), e.get("baseline_delta"), "exactly_once" in e) for e in (_cma_by, _cms_by)],
      [(1, True, True, False), (1, True, True, False)])

# 1회 실행형 — batch 모드
_cm_rc, _cm_out, _cm_err = _cm_cli(_CM_OS, "batch")
_cm_os = {c["id"]: c["expected"] for c in _cm_out.get("test_cases") or []}
check("REQ-534d: one_shot batch-mode cases oneShot/oneShotFailure + exit_code/isolation",
      (_cm_rc, [c["id"] for c in _cm_out.get("test_cases") or []],
       [(_cm_os.get(i) or {}).get(k) for i in ("oneShot_export", "oneShotFailure_export") for k in ("trigger_path", "exit_code", "isolation")],
       (_cm_os.get("oneShot_export") or {}).get("await_effect", {}).get("table"),
       [(_cm_os.get("oneShotFailure_export") or {}).get(k) for k in ("marker_table", "marker_present", "target_unchanged", "external_calls")]),
      (0, ["oneShot_export", "oneShotFailure_export"], ["oneshot", 0, "db_per_test", "oneshot", 2, "db_per_test"], "export_result",
       ["export_marker", True, "export_result", {"partner.base-url": 0}]))
check("REQ-505b: _batch_focal returns start_method for one_shot",
      (Path(pt._batch_focal(_CM_OS)[0]).name, pt._batch_focal(_CM_OS)[1]), ("ExportMain.java", "main"))
_cm_mm = [_cm_cli(_CM_OS, "scheduled"), _cm_cli(_cm_bm("cron-utils", "cronutils.hardcoded", "propagates"), "batch")]
check("REQ-505b: lifecycle/mode mismatch → exit 2 + message (both directions)",
      [(rc, "cron_main lifecycle %s not plannable with --entry-kind %s" % (lc, md) in err, out.get("test_cases"))
       for (rc, out, err), lc, md in zip(_cm_mm, ("terminating", "resident"), ("scheduled", "batch"))],
      [(2, True, None), (2, True, None)])
_cm_lc_none = _cm_cli(_cm_bm("cron-utils", "cronutils.hardcoded", "propagates", lifecycle=None), "scheduled")
check("REQ-505b: cron_main without lifecycle → exit 2 (fail closed, not planned as resident)",
      (_cm_lc_none[0], "cron_main lifecycle None not plannable with --entry-kind scheduled" in _cm_lc_none[2]), (2, True))

# §9 실패 표
_P = "--bbtg.agent.period-ms=2000"
_c4c = _cm_cases(_cm_bm("cron4j", "cron4j.hardcoded", "caught", m="execute"))
_cuc = _cm_cases(_cm_bm("cron-utils", "cronutils.hardcoded", "caught"))
_cup = _cm_cases(_cm_bm("cron-utils", "cronutils.hardcoded", "propagates"))
_hrp = _cm_cases(_cm_bm("hand_rolled", "clock.hardcoded", "propagates", m="close"))
_hrpx = _cm_cases(_cm_bm("hand_rolled", "clock.externalized", "propagates", m="close"))


def _fail_row(plan, cid):
    e = plan[0].get(cid) or {}
    return (e.get("marker_present"), e.get("marker_table"), e.get("attempt_table"), _P in (e.get("override_args") or []), (e.get("agent") or {}).get("period_ms"),
            e.get("continue_s"), e.get("additional_attempts_min"), e.get("quiet_s"), e.get("additional_attempts"), e.get("expect_container_exit"),
            e.get("expect_exit_nonzero"))


check("REQ-536d: §9 rows — cron4j caught continues, cron-utils caught continues, cron-utils propagates stops, hand_rolled propagates stops, one_shot failure",
      ([p[1] for p in (_c4c, _cuc, _cup, _hrp, _hrpx)],
       _fail_row(_c4c, "failureContinues_execute"), _fail_row(_cuc, "failureContinues_settle"), _fail_row(_cup, "failureStops_settle"),
       _fail_row(_hrp, "failureStops_close"), _fail_row(_hrpx, "failureStops_close"),
       [(_cup[0]["failureControl_settle"].get(k), _hrp[0]["failureControl_close"].get(k)) for k in ("marker_present", "min_effects", "expect_running")],
       (_hrp[0]["failureStops_close"].get("clock"), _hrpx[0]["failureStops_close"].get("override_args")),
       (_cm_os.get("oneShotFailure_export") or {}).get("exit_code")),
      ([["cronAgent_execute", "failureContinues_execute", "failureControl_execute"], ["cronAgent_settle", "failureContinues_settle", "failureControl_settle"],
        ["cronAgent_settle", "failureStops_settle", "failureControl_settle"], ["clockShift_close", "failureStops_close", "failureControl_close"],
        ["clockProperty_close", "failureStops_close", "failureControl_close"]],
       (True, "execute_marker", "execute_attempt", True, 2000, 6, 1, None, None, None, None),
       (True, "settle_marker", "settle_attempt", True, 2000, 6, 1, None, None, None, None),
       (True, "settle_marker", "settle_attempt", True, 2000, None, None, 6, 0, True, True),
       (True, "close_marker", "close_attempt", False, None, None, None, None, None, True, True),
       (True, "close_marker", "close_attempt", False, None, None, None, None, None, True, True),
       [(False, False), (2, 1), (None, True)],
       ({"target": "02:00", "scope": ["com.example.hr"], "lead_eff": 30000}, ["--close.time=${FIRE_TIME}"]),
       2))
# 시도 기록(오류) 테이블이 있으면 그것, 없으면 대상 효과 테이블 (spec §9 끝 문단)
_cue = _cm_bm("cron-utils", "cronutils.hardcoded", "caught")
_cue["effects"]["tables"].append({"name": "settle_error", "access": "insert"})
check("REQ-536d: attempt_table = written error table when present, else observe target table",
      (_cm_cases(_cue)[0]["failureContinues_settle"]["attempt_table"], _cuc[0]["failureContinues_settle"]["attempt_table"]), ("settle_error", "settle_attempt"))
_hrc = _cm_cases(_cm_bm("hand_rolled", "clock.externalized", "caught", m="close"))
check("REQ-536d: hand_rolled caught → notes, no failure case",
      (_hrc[1], "failure continuation not observable for hand_rolled caught loop" in _hrc[2]), (["clockProperty_close"], True))
_unk = [_cm_cases(_cm_bm(s, k, "unknown", m=m)) for s, k, m in (("cron-utils", "cronutils.hardcoded", "settle"), ("hand_rolled", "clock.hardcoded", "close"),
                                                                 ("cron4j", "cron4j.hardcoded", "execute"))]
check("REQ-536d: unknown → notes",
      [(p[1], "failure case not generated: exception handling unknown" in p[2]) for p in _unk],
      [(["cronAgent_settle"], True), (["clockShift_close"], True), (["cronAgent_execute"], True)])
_ext = [_cm_cases(_cm_bm(s, k, "caught", m=m)) for s, k, m in (("cron-utils", "cronutils.externalized", "report"), ("cron4j", "cron4j.externalized", "run"))]
check("REQ-536d: externalized cron → notes (R-6)",
      [(p[1], p[2]) for p in _ext],
      [(["cronProperty_report"], "failure continuation not observable for externalized cron-utils entry (fires once)"),
       (["cronProperty_run"], "failure continuation not observable for externalized cron4j entry (fires once)")])
_nom = _cm_bm("cron-utils", "cronutils.hardcoded", "caught")
_nom["effects"]["tables"] = [t for t in _nom["effects"]["tables"] if t["access"] != "read"]
_nom_os = _cm_copy.deepcopy(_CM_OS)
_nom_os["effects"]["tables"] = [t for t in _nom_os["effects"]["tables"] if t["name"] != "export_marker"]
check("REQ-536d: no marker (read) table → no failure case + notes (resident and one_shot)",
      [(p[1], "failure case not generated: no marker table" in p[2]) for p in (_cm_cases(_nom), _cm_cases(_nom_os, "batch"))],
      [(["cronAgent_settle"], True), (["oneShot_export"], True)])
_cm_sched = _cm_cli(_cm_bm("cron-utils", "cronutils.externalized", "caught", m="report"), "scheduled")
check("REQ-536d: CLI scheduled cron_main prints notes list (R-6) + cases",
      (_cm_sched[0], [c["id"] for c in _cm_sched[1].get("test_cases") or []], _cm_sched[1].get("notes")),
      (0, ["cronProperty_report"], ["failure continuation not observable for externalized cron-utils entry (fires once)"]))
# Task 14 fix round 1
_os_unk = _cm_copy.deepcopy(_CM_OS)
_os_unk["job"]["exception_handling"] = "unknown"
_os_unk_p = _cm_cases(_os_unk, "batch")
check("REQ-536d: one_shot with exception_handling unknown → no oneShotFailure_, notes (spec §9 어느 것이든 · unknown)",
      (_os_unk_p[1], "failure case not generated: exception handling unknown" in _os_unk_p[2]), (["oneShot_export"], True))
check("REQ-536d: cron-library failure/control expected agent_period_ms = 2000 (agent.period_ms·period_ms 와 같은 값)",
      [(e.get("agent_period_ms"), (e.get("agent") or {}).get("period_ms"), e.get("period_ms"))
       for e in (_c4c[0]["failureContinues_execute"], _c4c[0]["failureControl_execute"], _cup[0]["failureStops_settle"], _cup[0]["failureControl_settle"])],
      [(2000, 2000, 2000)] * 4)
check("REQ-536d: cron4j is always caught — propagates in batch-map still plans failureContinues_",
      _cm_cases(_cm_bm("cron4j", "cron4j.hardcoded", "propagates", m="execute"))[1],
      ["cronAgent_execute", "failureContinues_execute", "failureControl_execute"])
_me2 = [_cm_bm("cron-utils", "cronutils.hardcoded", "caught"), _cm_bm("hand_rolled", "clock.hardcoded", "propagates", m="close")]
for _b in _me2:
    _b["observe"]["min_effects"] = 2
check("REQ-533c: cronAgent_/clockShift_ min_effects = 1 even when observe.min_effects = 2",
      [(_cm_cases(_me2[0])[0]["cronAgent_settle"]["min_effects"]), (_cm_cases(_me2[1])[0]["clockShift_close"]["min_effects"])], [1, 1])
check("REQ-534d(T14-c): oneShotFailure_ min_effects 0, no await_effect (target_unchanged governs)",
      ((_cm_os.get("oneShotFailure_export") or {}).get("min_effects"), "await_effect" in (_cm_os.get("oneShotFailure_export") or {}),
       (_cm_os.get("oneShotFailure_export") or {}).get("target_unchanged")),
      (0, False, "export_result"))

# ─── 4d Task 22: --layout (REQ-589c) — 합성 runtime.json·합성 소스 (공통 정의 common_lib/selftest_parts/layout_tools.py) ───
sys.path.insert(0, str(_SKILL_DIR.parent))
from common_lib.selftest_parts import layout_tools as _lt  # noqa: E402
_lt.run_plan_tests(check, _SKILL_DIR)
_lt.run_plan_tests_roots(check, pt)
_lt.run_p11(check)


def main():
    failed = [r for r in _results if not r[1]]
    for name, ok, actual, expected in _results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
        if not ok:
            print(f"        actual={actual!r}\n        expected={expected!r}")
    print(f"\nplan-tests selftest: {len(_results) - len(failed)}/{len(_results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
