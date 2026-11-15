#!/usr/bin/env python3
"""find-external-calls 단위 셀프테스트 (S11 / C1 / C2 / C7).

tree-sitter가 없어도 동작하도록, 파서 대신 최소 스텁 클래스로 검사한다.
실행: python3 skills/find-external-calls/selftest.py
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_SKILL_DIR = Path(__file__).resolve().parent


def _load():
    spec = importlib.util.spec_from_file_location("fec_cli", _SKILL_DIR / "cli.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["fec_cli"] = mod
    spec.loader.exec_module(mod)
    return mod


fec = _load()
_results = []


def check(name, actual, expected):
    _results.append((name, actual == expected, actual, expected))


class _M:
    def __init__(self, name, body, start_line=1):
        self.name = name
        self.body = body
        self.start_line = start_line


class _C:
    def __init__(self, fields, methods, source_code, imports=None, name="Svc"):
        self.fields = fields
        self.methods = methods
        self.source_code = source_code
        self.imports = imports or []
        self.name = name


SOURCE = '''
package com.example.diary.service;

@Service
public class DiaryService {
    private final KafkaTemplate<String, DiaryCreatedEvent> kafkaTemplate;
    private final ApplicationEventPublisher eventPublisher;

    @Value("${diary.topic.created}")
    private String createdTopic;

    public String create(DiaryRequest r) {
        kafkaTemplate.send(createdTopic, r.getUserId(), new DiaryCreatedEvent(r.getUserId()));
        eventPublisher.publishEvent(new DiaryIndexedEvent(r.getUserId()));
        return "ok";
    }

    public void archive(String id) {
        kafkaTemplate.send("diary.archived", id);
    }
}
'''

# 파서는 필드 타입에서 제네릭을 제거하므로(공용 파서 미수정 전제) 그 상태를 재현한다
CLS = _C(
    fields=[("kafkaTemplate", "KafkaTemplate"), ("eventPublisher", "ApplicationEventPublisher")],
    methods=[
        _M("create",
           'kafkaTemplate.send(createdTopic, r.getUserId(), new DiaryCreatedEvent(r.getUserId()));'
           ' eventPublisher.publishEvent(new DiaryIndexedEvent(r.getUserId()));'),
        _M("archive", 'kafkaTemplate.send("diary.archived", id);', 20),
    ],
    source_code=SOURCE,
)

events = fec._find_event_publish_calls(CLS)
by_key = {(e.type, e.location["method"]): e for e in events}

# --- C2: 호출 지점(메서드)별로 분리되어야 한다 ---
check("C2 create/archive 각각 분리", sorted(k[1] for k in by_key if k[0] == "KafkaTemplate"),
      ["archive", "create"])
check("C2 create의 채널만 포함",
      by_key[("KafkaTemplate", "create")].event_channel, "diary.topic.created")
check("C2 archive의 채널만 포함",
      by_key[("KafkaTemplate", "archive")].event_channel, "diary.archived")

# --- S11: 채널 출처 판정 ---
check("S11 @Value 프로퍼티 키 판정",
      by_key[("KafkaTemplate", "create")].event_channel_source, "property")
check("S11 리터럴 토픽 판정",
      by_key[("KafkaTemplate", "archive")].event_channel_source, "literal")
check("S11 ApplicationEvent는 이벤트 클래스명",
      by_key[("ApplicationEventPublisher", "create")].event_channel, "DiaryIndexedEvent")
check("S11 WireMock 대상 아님",
      by_key[("KafkaTemplate", "create")].wiremock_applicable, False)
check("S11 integration_kind=event",
      by_key[("KafkaTemplate", "create")].integration_kind, "event")

# --- C7: 제네릭 페이로드 타입을 원문에서 복원 ---
check("C7 원문에서 제네릭 인자 복원",
      fec._field_generic_args(SOURCE, "kafkaTemplate", "KafkaTemplate"),
      ["String", "DiaryCreatedEvent"])
check("C7 인자 없는 발행도 선언 제네릭으로 payload 확정",
      by_key[("KafkaTemplate", "archive")].event_payload_type, "DiaryCreatedEvent")

# --- C1: 발행 메서드 목록에 없는 호출도 event_publish로 남고 di_component가 되지 않는다 ---
TX_CLS = _C(
    fields=[("kafkaTemplate", "KafkaTemplate")],
    methods=[_M("tx", 'kafkaTemplate.executeInTransaction(ops -> ops.send("t", "v"));')],
    source_code="private KafkaTemplate<String, String> kafkaTemplate;",
)
tx_events = fec._find_event_publish_calls(TX_CLS)
tx_di = fec._find_di_external_calls(TX_CLS)
check("C1 executeInTransaction도 event_publish로 수집", len(tx_events), 1)
check("C1 di_component로 오분류되지 않음", tx_di, [])
check("C1 WireMock 대상 아님", tx_events[0].wiremock_applicable, False)
check("C1 수동 확인 안내 포함",
      "executeInTransaction" in tx_events[0].event_verification, True)

# --- 이벤트 퍼블리셔가 아닌 DI 외부 컴포넌트는 그대로 di_component ---
HTTP_CLS = _C(
    fields=[("paymentClient", "PaymentClient")],
    methods=[_M("pay", "paymentClient.requestPayment(req);")],
    source_code="private PaymentClient paymentClient;",
)
check("HTTP 클라이언트는 di_component 유지",
      [c.pattern for c in fec._find_di_external_calls(HTTP_CLS)], ["di_component"])

# --- 리스너 수집 ---
listeners = fec._find_event_listeners(
    '@TransactionalEventListener\npublic void on(DiaryIndexedEvent e) {}\n'
    '@KafkaListener(topics = "diary.created")\npublic void c(String m) {}')
check("리스너 2건 수집", len(listeners), 2)
check("KafkaListener 토픽 추출",
      [l["topics"] for l in listeners if l["annotation"] == "KafkaListener"],
      [["diary.created"]])


# ---------------------------------------------------------------------------
# D9: import 문이 없는 같은 패키지 의존성도 DI 체인 탐색에 포함돼야 한다.
#     (tree-sitter가 없는 환경에서는 체인 탐색이 진입 파일만 반환하므로 건너뛴다)
# ---------------------------------------------------------------------------
if fec.PARSER_AVAILABLE:
    import tempfile

    _root = Path(tempfile.mkdtemp()) / "src" / "main" / "java"
    _pkg = _root / "com" / "example" / "app"
    _pkg.mkdir(parents=True)
    (_pkg / "OrderController.java").write_text('''
package com.example.app;

@RestController
public class OrderController {
    private final OrderService orderService;
    public OrderController(OrderService orderService) { this.orderService = orderService; }
    @PostMapping("/orders")
    public String create() { return orderService.create(); }
}
''', encoding="utf-8")
    (_pkg / "OrderService.java").write_text('''
package com.example.app;

@Service
public class OrderService {
    public String create() { return "ok"; }
}
''', encoding="utf-8")

    chain = fec._collect_dependency_files(_pkg / "OrderController.java", _root, set())
    check("D9 import 없는 같은 패키지 서비스도 DI 체인에 포함",
          sorted(c[1] for c in chain), ["OrderController", "OrderService"])


# ---------------------------------------------------------------------------
# F1: is_interface 는 이름 휴리스틱이 아니라 실제 타입 선언(class/interface)으로
#     판정해야 한다. 기존 휴리스틱은 *Service 클래스를 인터페이스로,
#     *Mapper 인터페이스를 클래스로 뒤집어 보고했다 (독푸딩 실측).
# ---------------------------------------------------------------------------
if fec.PARSER_AVAILABLE:
    import tempfile as _tf

    _f1_root = Path(_tf.mkdtemp()) / "src" / "main" / "java"
    _f1_pkg = _f1_root / "com" / "example" / "f1"
    _f1_pkg.mkdir(parents=True)
    (_f1_pkg / "PayController.java").write_text("""
package com.example.f1;

@RestController
public class PayController {
    private final PayService payService;
    private final PayMapper payMapper;
    public PayController(PayService payService, PayMapper payMapper) {
        this.payService = payService;
        this.payMapper = payMapper;
    }
    @PostMapping("/pay")
    public String pay() { payMapper.insert(); return payService.pay(); }
}
""", encoding="utf-8")
    (_f1_pkg / "PayService.java").write_text("""
package com.example.f1;

@Service
public class PayService {
    public String pay() { return "ok"; }
}
""", encoding="utf-8")
    (_f1_pkg / "PayMapper.java").write_text("""
package com.example.f1;

@Mapper
public interface PayMapper {
    void insert();
}
""", encoding="utf-8")

    _f1_di = fec.analyze_di_dependencies(_f1_pkg / "PayController.java", _f1_root)
    _f1_by_type = {d["type"]: d for d in _f1_di["dependencies"]}
    check("F1 실제 클래스(PayService)는 is_interface=False",
          _f1_by_type["PayService"]["is_interface"], False)
    check("F1 실제 인터페이스(PayMapper)는 is_interface=True",
          _f1_by_type["PayMapper"]["is_interface"], True)


# ---------------------------------------------------------------------------
# F2: 외부 호출의 location.line 은 메서드 선언부가 아니라 실제 호출 지점
#     (메서드 본문 내 invocation)의 행이어야 한다. 기존 구현은 전부
#     method.start_line(어노테이션 행)을 기록했다 (독푸딩 실측: 51/60행 → 34행).
#     픽스처 파일의 실제 행 번호와 대조해 고정한다.
# ---------------------------------------------------------------------------
if fec.PARSER_AVAILABLE:
    _f2_fixture = (_SKILL_DIR.parent.parent / "tests" / "springboot-mybatis" / "src"
                   / "main" / "java" / "com" / "example" / "order" / "controller"
                   / "OrderController.java")
    _f2_src_root = _SKILL_DIR.parent.parent / "tests" / "springboot-mybatis" / "src" / "main" / "java"
    _f2_class, _f2_calls = fec._analyze_single_file(_f2_fixture, _f2_src_root)
    _f2_by_type = {c.type: c for c in _f2_calls}
    # 픽스처 실제 행: paymentClient.requestPayment(...) = 51행, new SmsAdapter() = 60행
    check("F2 di_component 호출 행 = 51 (paymentClient.requestPayment)",
          _f2_by_type["PaymentClient"].location.get("line"), 51)
    check("F2 new_instance 호출 행 = 60 (new SmsAdapter())",
          _f2_by_type["SmsAdapter"].location.get("line"), 60)


# ---------------------------------------------------------------------------
# F3: DI 분석 산출물의 권고 라벨은 블랙박스 원칙과 일치해야 한다.
#     bbtg 는 내부 bean 을 mock 하지 않고 외부 HTTP 는 WireMock 으로 스텁한다.
#     기존 "must_mock: PaymentClient" 는 소비자에게 bean mocking 을 오도했다.
#     새 계약: test_strategy = "stub_via_wiremock" | "use_real_bean"
#     + strategy_summary.{stub_via_wiremock, use_real_bean}
#     + stub_via_wiremock 항목에는 URL 프로퍼티 오버라이드 안내(strategy_note).
# ---------------------------------------------------------------------------
if fec.PARSER_AVAILABLE:
    import tempfile as _tf3

    _f3_root = Path(_tf3.mkdtemp()) / "src" / "main" / "java"
    _f3_pkg = _f3_root / "com" / "example" / "f3"
    _f3_pkg.mkdir(parents=True)
    (_f3_pkg / "ShopController.java").write_text("""
package com.example.f3;

@RestController
public class ShopController {
    private final ShopService shopService;
    private final BillingClient billingClient;
    public ShopController(ShopService shopService, BillingClient billingClient) {
        this.shopService = shopService;
        this.billingClient = billingClient;
    }
    @PostMapping("/buy")
    public String buy() { billingClient.charge(); return shopService.buy(); }
}
""", encoding="utf-8")
    (_f3_pkg / "ShopService.java").write_text("""
package com.example.f3;

@Service
public class ShopService {
    public String buy() { return "ok"; }
}
""", encoding="utf-8")
    (_f3_pkg / "BillingClient.java").write_text("""
package com.example.f3;

@Component
public class BillingClient {
    public void charge() {}
}
""", encoding="utf-8")

    _f3_di = fec.analyze_di_dependencies(_f3_pkg / "ShopController.java", _f3_root)
    _f3_by_type = {d["type"]: d for d in _f3_di["dependencies"]}
    check("F3 외부 HTTP DI 컴포넌트는 stub_via_wiremock",
          _f3_by_type["BillingClient"].get("test_strategy"), "stub_via_wiremock")
    check("F3 내부 bean 은 use_real_bean",
          _f3_by_type["ShopService"].get("test_strategy"), "use_real_bean")
    check("F3 stub 항목에 URL 프로퍼티 오버라이드 안내 포함",
          "WireMock" in _f3_by_type["BillingClient"].get("strategy_note", "")
          and "프로퍼티" in _f3_by_type["BillingClient"].get("strategy_note", ""), True)
    check("F3 mock 을 지시하는 구 must_mock 필드 제거",
          "must_mock" in _f3_di.get("strategy_summary", _f3_di.get("mock_summary", {})), False)
    check("F3 strategy_summary.stub_via_wiremock",
          _f3_di.get("strategy_summary", {}).get("stub_via_wiremock"), ["BillingClient"])
    check("F3 strategy_summary.use_real_bean 에 내부 bean 포함",
          "ShopService" in _f3_di.get("strategy_summary", {}).get("use_real_bean", []), True)


# ---------------------------------------------------------------------------
# F4: (a) 이벤트 퍼블리셔 DI 타입(KafkaTemplate 류)이 stub_via_wiremock 으로
#     오분류됐다 (GPT 독푸딩 실측) — event_publish 계약(브로커/컨슈머 검증)과
#     일치하는 verify_via_broker_or_consumer 전략이어야 한다.
#     (b) 구 스키마 하위 호환 — 이미 배포된 mock_recommendation(MOCK/REAL)과
#     mock_summary.{must_mock,real} 를 deprecated 별칭으로 병기해야 한다.
# ---------------------------------------------------------------------------
if fec.PARSER_AVAILABLE:
    import tempfile as _tf4

    _f4_root = Path(_tf4.mkdtemp()) / "src" / "main" / "java"
    _f4_pkg = _f4_root / "com" / "example" / "f4"
    _f4_pkg.mkdir(parents=True)
    (_f4_pkg / "NotifyController.java").write_text("""
package com.example.f4;

@RestController
public class NotifyController {
    private final NotifyService notifyService;
    private final BillingClient billingClient;
    private final KafkaTemplate<String, String> kafkaTemplate;
    public NotifyController(NotifyService notifyService, BillingClient billingClient,
                            KafkaTemplate<String, String> kafkaTemplate) {
        this.notifyService = notifyService;
        this.billingClient = billingClient;
        this.kafkaTemplate = kafkaTemplate;
    }
    @PostMapping("/notify")
    public String notifyUser() {
        billingClient.charge();
        kafkaTemplate.send("notify-topic", "payload");
        return notifyService.notifyUser();
    }
}
""", encoding="utf-8")
    (_f4_pkg / "NotifyService.java").write_text("""
package com.example.f4;

@Service
public class NotifyService {
    public String notifyUser() { return "ok"; }
}
""", encoding="utf-8")
    (_f4_pkg / "BillingClient.java").write_text("""
package com.example.f4;

@Component
public class BillingClient {
    public void charge() {}
}
""", encoding="utf-8")

    _f4_di = fec.analyze_di_dependencies(_f4_pkg / "NotifyController.java", _f4_root)
    _f4_by_type = {d["type"]: d for d in _f4_di["dependencies"]}

    check("F4 이벤트 퍼블리셔 DI 타입은 verify_via_broker_or_consumer",
          _f4_by_type.get("KafkaTemplate", {}).get("test_strategy"),
          "verify_via_broker_or_consumer")
    check("F4 이벤트 퍼블리셔 strategy_note 에 브로커/컨슈머 검증 안내",
          "컨슈머" in _f4_by_type.get("KafkaTemplate", {}).get("strategy_note", "")
          and "WireMock" not in
          _f4_by_type.get("KafkaTemplate", {}).get("test_strategy", ""), True)
    check("F4 strategy_summary.verify_via_broker_or_consumer",
          _f4_di.get("strategy_summary", {}).get("verify_via_broker_or_consumer"),
          ["KafkaTemplate"])
    check("F4 이벤트 퍼블리셔는 stub_via_wiremock 목록에 없음",
          "KafkaTemplate" in _f4_di.get("strategy_summary", {}).get("stub_via_wiremock", []),
          False)

    # (b) deprecated 별칭 — 새 값에서 유도되어 병기된다
    check("F4 별칭: stub_via_wiremock → mock_recommendation=MOCK",
          _f4_by_type.get("BillingClient", {}).get("mock_recommendation"), "MOCK")
    check("F4 별칭: use_real_bean → mock_recommendation=REAL",
          _f4_by_type.get("NotifyService", {}).get("mock_recommendation"), "REAL")
    check("F4 별칭: 브로커 전략 → mock_recommendation=REAL",
          _f4_by_type.get("KafkaTemplate", {}).get("mock_recommendation"), "REAL")
    check("F4 별칭: mock_summary.must_mock == strategy_summary.stub_via_wiremock",
          _f4_di.get("mock_summary", {}).get("must_mock"),
          _f4_di.get("strategy_summary", {}).get("stub_via_wiremock"))
    check("F4 별칭: mock_summary.real 에 내부 bean + 브로커 타입 포함",
          set(_f4_di.get("mock_summary", {}).get("real", []))
          >= {"NotifyService", "KafkaTemplate"}, True)

# ─── 4d Task 22: --layout (REQ-589c) — 합성 runtime.json·합성 소스 (공통 정의 common_lib/selftest_parts/layout_tools.py) ───
sys.path.insert(0, str(_SKILL_DIR.parent))
from common_lib.selftest_parts import layout_tools as _lt  # noqa: E402
_lt.run_find_external_calls(check, fec, _SKILL_DIR)


def main():
    failed = [r for r in _results if not r[1]]
    for name, ok, actual, expected in _results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
        if not ok:
            print(f"        actual={actual!r}\n        expected={expected!r}")
    print(f"\nfind-external-calls selftest: {len(_results) - len(failed)}/{len(_results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
