#!/usr/bin/env python3
"""
scan-test-assets 자체 회귀 테스트.

`tests/run_tests.py` 는 이 저장소의 기존 스킬 픽스처 러너이고 수정 대상이 아니므로,
이 스캐너의 회귀는 여기서 고정한다. 각 케이스는 **실제 리뷰에서 발견된 결함의 재현**이며,
수정 전에는 실패하고 수정 후에는 통과한다.

실행:
    python3 skills/scan-test-assets/selftest.py
    (tree-sitter 미설치 환경에서도 대부분의 케이스는 순수 문자열 분석이라 동작한다)
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import cli  # noqa: E402

_RESULTS = []


def check(case_id: str, description: str, ok: bool, detail: str = "") -> None:
    _RESULTS.append((case_id, description, bool(ok), detail))


def _gradle(text: str) -> list:
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "build.gradle"
        path.write_text(text, encoding="utf-8")
        return cli.parse_gradle_build(path)


def _maven(text: str) -> list:
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "pom.xml"
        path.write_text(text, encoding="utf-8")
        return cli.parse_maven_build(path)


def _task(tasks: list, name: str):
    for t in tasks:
        if t["name"] == name:
            return t
    return None


# ---------------------------------------------------------------------------
# A. false duplicate 경로 (최우선)
# ---------------------------------------------------------------------------

def test_a1_status_not_fabricated_across_endpoints():
    """A1: 사전조건 호출의 상태코드가 대상 엔드포인트에 조작되어 붙으면 안 된다.

    사전조건 GET 만 .statusCode(200) 을 갖고, 대상 POST 는 DB 로 결과를 확인한다.
    전역 수집 + 교차곱이면 POST 에도 status=200, certain=True 가 붙어
    실제로는 검증되지 않은 시나리오가 '이미 커버됨'으로 오판된다.
    """
    body = '''{
        given().when().get("/api/seed").then().statusCode(200);
        given().body(payload).when().post("/api/owners");
        assertEquals(1, countRows());
    }'''
    endpoints = cli.extract_endpoints(body, {})
    cli.attribute_statuses(endpoints, cli.extract_status_matchers(body))
    post = [e for e in endpoints if e["http_method"] == "POST"][0]
    get = [e for e in endpoints if e["http_method"] == "GET"][0]
    check("A1", "사전조건 상태코드가 대상 엔드포인트로 전이되지 않음",
          post["expected_status"] == [] and post["status_certain"] is False,
          "POST expected_status=%s certain=%s / GET expected_status=%s"
          % (post["expected_status"], post["status_certain"], get["expected_status"]))


def test_a1b_multi_endpoint_downgrades_certainty():
    """A1: 엔드포인트가 2개 이상이면 귀속이 맞아도 certain 을 강등한다(안전 우선)."""
    body = '''{
        given().body(b).when().post("/api/owners").then().statusCode(201);
        given().when().get("/api/owners/1").then().statusCode(200);
    }'''
    endpoints = cli.extract_endpoints(body, {})
    cli.attribute_statuses(endpoints, cli.extract_status_matchers(body))
    post = [e for e in endpoints if e["http_method"] == "POST"][0]
    get = [e for e in endpoints if e["http_method"] == "GET"][0]
    ok = (post["expected_status"] == [201] and get["expected_status"] == [200]
          and post["status_certain"] is False and get["status_certain"] is False)
    check("A1b", "다중 엔드포인트: 귀속은 정확, certain 은 강등",
          ok, "POST=%s(certain=%s) GET=%s(certain=%s)"
          % (post["expected_status"], post["status_certain"],
             get["expected_status"], get["status_certain"]))


def test_a1c_single_endpoint_keeps_certainty():
    """단일 엔드포인트 + 단일 상태코드는 확정으로 남아야 한다(강등이 과하지 않은지)."""
    body = '{ given().when().get("/api/owners/1").then().statusCode(200); }'
    endpoints = cli.extract_endpoints(body, {})
    cli.attribute_statuses(endpoints, cli.extract_status_matchers(body))
    ep = endpoints[0]
    check("A1c", "단일 엔드포인트는 확정성 유지",
          ep["expected_status"] == [200] and ep["status_certain"] is True,
          "status=%s certain=%s" % (ep["expected_status"], ep["status_certain"]))


def test_a1d_anyof_is_uncertain():
    body = '{ given().when().get("/api/owners").then().statusCode(anyOf(is(401), is(403))); }'
    endpoints = cli.extract_endpoints(body, {})
    cli.attribute_statuses(endpoints, cli.extract_status_matchers(body))
    ep = endpoints[0]
    check("A1d", "anyOf 다중 매처는 미확정",
          ep["status_certain"] is False, "status=%s certain=%s"
          % (ep["expected_status"], ep["status_certain"]))


def test_a2_query_keys_after_verb():
    """A2: MockMvc 는 verb 뒤에 .param(...) 이 온다. 뒤쪽도 봐야 서명이 갈린다."""
    body = '{ mockMvc.perform(get("/api/owners").param("lastName", "Davis")).andExpect(status().isOk()); }'
    endpoints = cli.extract_endpoints(body, {})
    ep = [e for e in endpoints if e["path"] == "/api/owners"][0]
    check("A2", "verb 뒤 .param(...) 쿼리키 수집 (MockMvc)",
          ep["query_keys"] == ["lastName"], "query_keys=%s" % ep["query_keys"])


def test_a2b_query_keys_before_verb():
    """REST Assured 는 verb 앞에 .queryParam(...) 이 온다 (기존 동작 유지)."""
    body = '{ given().queryParam("lastName", "Davis").when().get("/api/owners").then().statusCode(200); }'
    endpoints = cli.extract_endpoints(body, {})
    ep = endpoints[0]
    check("A2b", "verb 앞 .queryParam(...) 쿼리키 수집 (REST Assured)",
          ep["query_keys"] == ["lastName"], "query_keys=%s" % ep["query_keys"])


def test_a2c_query_keys_not_leaked_across_statements():
    """옆 문장의 파라미터를 끌어오면 안 된다(문장 경계 한정)."""
    body = '''{
        given().queryParam("lastName", "Davis").when().get("/api/owners").then().statusCode(200);
        given().when().get("/api/vets").then().statusCode(200);
    }'''
    endpoints = cli.extract_endpoints(body, {})
    vets = [e for e in endpoints if e["path"] == "/api/vets"][0]
    check("A2c", "쿼리키가 옆 문장으로 새지 않음",
          vets["query_keys"] == [], "vets query_keys=%s" % vets["query_keys"])


# ---------------------------------------------------------------------------
# B. 빌드 선택 예측
# ---------------------------------------------------------------------------

def test_b1_multiline_include():
    """B1: 여러 줄에 걸친 include(...) 를 놓치면 필터가 사라져 오탐 '선택됨'이 된다."""
    tasks = _gradle("""
test {
  useJUnitPlatform()
  include(
    '**/*IT.class'
  )
}
""")
    t = _task(tasks, "test")
    check("B1", "다중행 include(...) 파싱",
          t is not None and t["include_patterns"] == ["**/*IT.class"],
          "include_patterns=%s" % (t["include_patterns"] if t else None))


def test_b1b_include_engines_not_a_glob():
    """B2(1차 리뷰): includeEngines 를 클래스 글롭으로 오인하면 전 클래스가 미선택이 된다."""
    tasks = _gradle("""
test {
  useJUnitPlatform {
    includeEngines 'junit-jupiter'
    excludeTags 'blackbox'
  }
}
""")
    t = _task(tasks, "test")
    check("B1b", "includeEngines 는 include 패턴이 아님",
          t is not None and t["include_patterns"] == [] and t["exclude_tags"] == ["blackbox"],
          "include_patterns=%s exclude_tags=%s"
          % (t["include_patterns"] if t else None, t["exclude_tags"] if t else None))


def test_b2_typed_named_task():
    """B2: tasks.named<Test> 처럼 타입이 명시된 태스크는 useJUnitPlatform 이 없어도 유효하다."""
    tasks = _gradle("""
tasks.named<Test>("integrationTest") {
  include '**/*IT.class'
}
""")
    t = _task(tasks, "integrationTest")
    check("B2", "tasks.named<Test> 태스크 인식",
          t is not None and t["include_patterns"] == ["**/*IT.class"],
          "task=%s" % (t if t is None else t["include_patterns"]))


def test_b3_maven_executions_not_merged():
    """B3: execution 별 설정을 하나로 합치면 한 execution 의 exclude 가 전체에 적용된다."""
    tasks = _maven("""<?xml version="1.0"?>
<project><build><plugins>
  <plugin>
    <artifactId>maven-failsafe-plugin</artifactId>
    <executions>
      <execution>
        <id>slow</id>
        <configuration><excludedGroups>fast</excludedGroups></configuration>
      </execution>
      <execution>
        <id>fast</id>
        <configuration><groups>fast</groups></configuration>
      </execution>
    </executions>
  </plugin>
</plugins></build></project>
""")
    slow = _task(tasks, "verify#slow")
    fast = _task(tasks, "verify#fast")
    ok = (slow is not None and fast is not None
          and slow["exclude_tags"] == ["fast"] and slow["include_tags"] == []
          and fast["include_tags"] == ["fast"] and fast["exclude_tags"] == [])
    check("B3", "Maven execution 별 필터 분리",
          ok, "tasks=%s" % [(t["name"], t["include_tags"], t["exclude_tags"]) for t in tasks])


def test_b4_untagged_dedicated_task_becomes_convention():
    """B4: 태그 없이 include 패턴만 쓰는 전용 태스크도 규약 후보여야 한다.

    아니면 conventions.blackbox 가 null 이 되어 Step 5-B/6-0 검증이 통째로 생략된다.
    """
    build = {"tasks": [
        {"id": "gradle:test", "name": "test", "kind": "gradle-test", "include_tags": [],
         "exclude_tags": [], "include_patterns": [], "exclude_patterns": [], "source": "build.gradle"},
        {"id": "gradle:integrationTest", "name": "integrationTest", "kind": "gradle-test",
         "include_tags": [], "exclude_tags": [], "include_patterns": ["**/*IT.class"],
         "exclude_patterns": [], "source": "build.gradle"},
    ]}
    conv = cli.infer_conventions([], build)
    bb = conv["blackbox"]
    check("B4", "태그 없는 전용 Test 태스크도 규약 후보",
          bb is not None and bb["task"] == "integrationTest",
          "blackbox=%s" % (bb["task"] if bb else None))


def test_b5_unit_test_is_not_integration():
    """B5: 'it' 를 부분문자열로 보면 unitTest 까지 통합테스트 후보가 된다."""
    unit = {"name": "unitTest", "include_tags": ["unit"]}
    integ = {"name": "integrationTest", "include_tags": ["slow"]}
    it_task = {"name": "itTest", "include_tags": []}
    check("B5", "'unitTest' 는 통합테스트 힌트가 아님",
          cli._task_is_integration_hint(unit) is False
          and cli._task_is_integration_hint(integ) is True
          and cli._task_is_integration_hint(it_task) is True,
          "unitTest=%s integrationTest=%s itTest=%s"
          % (cli._task_is_integration_hint(unit), cli._task_is_integration_hint(integ),
             cli._task_is_integration_hint(it_task)))


def test_b_abstract_never_selected():
    task = {"kind": "gradle-test", "include_tags": [], "exclude_tags": [],
            "include_patterns": [], "exclude_patterns": []}
    selected, reason = cli.predict_selection(task, "AbstractApiIT", "src/test/java/AbstractApiIT.java",
                                             "AbstractApiIT", [], "AbstractApiIT.java", True)
    check("B6", "abstract 클래스는 어떤 태스크에서도 미선택",
          selected is False and "abstract" in reason, reason)


def test_b_package_scoped_pattern():
    ok = cli.pattern_matches("com/example/**/*IT.java", "src/test/java/com/example/FooIT.java",
                             "FooIT", "com.example.FooIT", "com/example/FooIT.java")
    check("B7", "테스트 루트 상대 경로 기준 패턴 매칭", ok, "matched=%s" % ok)


def test_b_nested_sourceset_test_block():
    """C8: sourceSets { test { ... } } 의 중첩 블록은 Test 태스크가 아니다."""
    tasks = _gradle("""
sourceSets {
  test {
    java { srcDir 'src/test/java' }
  }
}
""")
    check("B8", "sourceSets 안의 test 블록은 태스크가 아님",
          _task(tasks, "test") is None, "tasks=%s" % [t["name"] for t in tasks])


# ---------------------------------------------------------------------------
# C. 데이터 오염 / 입력 처리
# ---------------------------------------------------------------------------

def test_c_comment_stripping():
    body = '''{
        // given().when().get("/old/path").then().statusCode(404);
        /* given().when().get("/blocked").then().statusCode(500); */
        given().when().get("/api/live").then().statusCode(200);
    }'''
    endpoints = cli.extract_endpoints(body, {})
    paths = [e["path"] for e in endpoints]
    check("C-comment", "주석 처리된 호출은 커버리지로 잡지 않음",
          paths == ["/api/live"], "paths=%s" % paths)


def test_c6_constant_with_semicolon():
    src = 'private static final String SEP = "a;b"; private static final String P = "/api/x";'
    consts = cli.collect_string_constants(src)
    check("C6", "값에 세미콜론이 있어도 상수 파싱이 끊기지 않음",
          consts.get("SEP") == "a;b" and consts.get("P") == "/api/x", "constants=%s" % consts)


def test_c5_class_decl_with_extra_whitespace():
    src = 'package a.b;\n@Tag("blackbox")\nclass    SpacedIT {\n}\n'
    check("C5", "class 와 클래스명 사이 공백이 여럿이어도 visibility 판정",
          cli._class_visibility(src, "SpacedIT") == "package-private",
          "visibility=%s" % cli._class_visibility(src, "SpacedIT"))


def test_c_path_constant_resolution():
    body = '{ given().when().post(API_PATH).then().statusCode(201); }'
    endpoints = cli.extract_endpoints(body, {"API_PATH": "/api/owners"})
    check("C-const", "상수 경로 해석",
          endpoints and endpoints[0]["path"] == "/api/owners",
          "endpoints=%s" % [(e["http_method"], e["path"]) for e in endpoints])


def test_c_map_get_not_an_endpoint():
    body = '{ String v = params.get("PHONE"); info.getTestMethod().get(); }'
    endpoints = cli.extract_endpoints(body, {})
    check("C-noise", "map.get(\"KEY\") 는 엔드포인트가 아님",
          endpoints == [], "endpoints=%s" % endpoints)


def test_c_canonical_path_merge():
    a = cli.canonical_path("/api/owners/1")
    b = cli.canonical_path("/api/owners/{ownerId}")
    c = cli.canonical_path("/api/owners?lastName=Davis")
    check("C-canon", "경로 정규화(숫자/변수 병합, 쿼리 분리)",
          a == b == "/api/owners/{}" and c == "/api/owners",
          "a=%s b=%s c=%s" % (a, b, c))


# ---------------------------------------------------------------------------
# D1. 3단 중복 판정
# ---------------------------------------------------------------------------

def _coverage(entries):
    cov = {}
    for e in entries:
        cov.setdefault("%s %s" % (e["verb"], e["path"]), []).append({
            "class": e.get("cls", "ExistingIT"), "fqn": "com.x." + e.get("cls", "ExistingIT"),
            "method": e["method"], "status": e["status"],
            "scenario_class": cli.scenario_class_for(e["status"]),
            "certain": e.get("certain", True), "query_keys": e.get("query_keys", []),
            "intent_tokens": cli.intent_tokens(e["method"]),
        })
    return cov


def test_d1_duplicate_requires_intent_match():
    cov = _coverage([{"verb": "GET", "path": "/api/owners/{}", "method": "getOwnerById",
                      "status": 200}])
    plan = [{"case_id": "happyPath_getOwnerById_success", "http_method": "GET",
             "path": "/api/owners/{ownerId}", "expected_status": 200}]
    out = cli.check_duplicates(plan, cov)
    check("D1a", "의도 토큰이 겹치면 duplicate",
          out["cases"][0]["verdict"] == "duplicate",
          "%s (%s)" % (out["cases"][0]["verdict"], out["cases"][0]["reason"]))


def test_d1_same_signature_different_scenarios_not_duplicate():
    """설계의 핵심: 같은 (method, path, status) 를 공유하는 다른 시나리오는 duplicate 가 아니다."""
    cov = _coverage([{"verb": "POST", "path": "/api/owners", "method": "createOwner",
                      "status": 201}])
    plan = [{"case_id": "happyPath_createOwner_maxColumnLength", "http_method": "POST",
             "path": "/api/owners", "expected_status": 201}]
    out = cli.check_duplicates(plan, cov)
    check("D1b", "서명은 같지만 의도가 다르면 partial(생성)",
          out["cases"][0]["verdict"] == "partial",
          "%s (%s)" % (out["cases"][0]["verdict"], out["cases"][0]["reason"]))


def test_d1_one_existing_consumed_once():
    """1:1 소비 — 기존 메서드 하나가 계획 케이스 두 건을 동시에 덮지 않는다."""
    cov = _coverage([{"verb": "POST", "path": "/api/owners", "method": "createOwner",
                      "status": 201}])
    plan = [
        {"case_id": "happyPath_createOwner_1", "http_method": "POST", "path": "/api/owners",
         "expected_status": 201},
        {"case_id": "happyPath_createOwner_2", "http_method": "POST", "path": "/api/owners",
         "expected_status": 201},
    ]
    out = cli.check_duplicates(plan, cov)
    verdicts = [c["verdict"] for c in out["cases"]]
    check("D1c", "기존 메서드 1개는 계획 케이스 1개만 소비",
          verdicts.count("duplicate") <= 1, "verdicts=%s" % verdicts)


def test_d1_uncertain_never_duplicate():
    cov = _coverage([{"verb": "POST", "path": "/api/owners", "method": "createOwner",
                      "status": 201, "certain": False}])
    plan = [{"case_id": "happyPath_createOwner_success", "http_method": "POST",
             "path": "/api/owners", "expected_status": 201}]
    out = cli.check_duplicates(plan, cov)
    check("D1d", "상태코드 미확정이면 절대 duplicate 아님",
          out["cases"][0]["verdict"] == "partial", out["cases"][0]["reason"])


def test_d1_query_keys_separate_scenarios():
    cov = _coverage([{"verb": "GET", "path": "/api/owners", "method": "listAllOwners",
                      "status": 200, "query_keys": []}])
    plan = [{"case_id": "happyPath_listOwners_filterByLastName", "http_method": "GET",
             "path": "/api/owners", "query_keys": ["lastName"], "expected_status": 200}]
    out = cli.check_duplicates(plan, cov)
    check("D1e", "쿼리 키가 다르면 duplicate 아님",
          out["cases"][0]["verdict"] == "partial", out["cases"][0]["reason"])


def test_d1_new_when_no_endpoint():
    cov = _coverage([{"verb": "GET", "path": "/api/owners", "method": "listAllOwners",
                      "status": 200}])
    plan = [{"case_id": "happyPath_deleteOwner", "http_method": "DELETE",
             "path": "/api/owners/{id}", "expected_status": 204}]
    out = cli.check_duplicates(plan, cov)
    check("D1f", "엔드포인트 후보가 없으면 new",
          out["cases"][0]["verdict"] == "new", out["cases"][0]["reason"])


def test_req015_entry_query():
    """REQ-015: --entry 질의 — BatchLauncher 를 쓰는 기존 배치 테스트를 찾는다"""
    import subprocess
    tmp = Path(tempfile.mkdtemp())
    (tmp / "src/test/java/x").mkdir(parents=True)
    (tmp / "src/test/java/x/SettlementJobBatchBlackBoxTest.java").write_text(
        'package x;\nclass SettlementJobBatchBlackBoxTest { void a() { BatchLauncher.launch("T1", '
        'java.util.List.of("--spring.batch.job.name=settlementJob", "partnerId=P1"), '
        'java.time.Duration.ofMinutes(1)); } }', encoding="utf-8")
    (tmp / "src/test/java/x/OtherTest.java").write_text("package x; class OtherTest { void a() {} }", encoding="utf-8")
    (tmp / "pom.xml").write_text("<project><artifactId>t</artifactId></project>", encoding="utf-8")
    recs = cli.collect_classes(cli.find_test_roots(tmp, []), tmp, cli.JavaParser())
    q = cli.build_entry_query("batch settlementJob", recs, {"blackbox": None})
    check("REQ-015", "existing 1건", [e["class"] for e in q["existing"]] == ["SettlementJobBatchBlackBoxTest"], str(q["existing"]))
    check("REQ-015", "verdict existing_coverage_found", q["verdict"] == "existing_coverage_found", q["verdict"])
    check("REQ-015", "다른 Job 은 0건", cli.build_entry_query("batch fullScanJob", recs, {"blackbox": None})["existing"] == [])
    check("REQ-015", "runner 질의 0건", cli.build_entry_query("runner PurgeRunner", recs, {"blackbox": None})["existing"] == [])
    r = subprocess.run([sys.executable, str(Path(__file__).resolve().parent / "cli.py"), "--path", str(tmp),
                        "--entry", "batch settlementJob", "--endpoint", "GET /x", "--no-save"],
                       capture_output=True, text=True)
    check("REQ-015", "--entry 와 --endpoint 상호 배타 (exit != 0)", r.returncode != 0, r.stderr[-200:])


def test_c4_entry_query_exact_match():
    """C4: 배치/Runner 기존 커버리지 판정은 부분 문자열이 아니라 이름 경계로 일치"""
    tmp = Path(tempfile.mkdtemp())
    (tmp / "src/test/java/x").mkdir(parents=True)
    (tmp / "src/test/java/x/SettlementJobBatchBlackBoxTest.java").write_text(
        'package x;\nclass SettlementJobBatchBlackBoxTest { void a() { BatchLauncher.launch("T1", '
        'java.util.List.of("--spring.batch.job.name=settlementJob"), java.time.Duration.ofMinutes(1)); } }', encoding="utf-8")
    (tmp / "src/test/java/x/PurgeRunnerRunBlackBoxTest.java").write_text(
        'package x;\nclass PurgeRunnerRunBlackBoxTest { // runs com.example.PurgeRunner\n void a() { BatchLauncher.launch("T1", '
        'java.util.List.of("--bbtg.runner=PurgeRunner"), java.time.Duration.ofMinutes(1)); } }', encoding="utf-8")
    (tmp / "pom.xml").write_text("<project><artifactId>t</artifactId></project>", encoding="utf-8")
    recs = cli.collect_classes(cli.find_test_roots(tmp, []), tmp, cli.JavaParser())

    def q(entry):
        return [x["class"] for x in cli.build_entry_query(entry, recs, {"blackbox": None})["existing"]]
    check("C4", "batch settle 은 settlementJob 테스트와 불일치", q("batch settle") == [], str(q("batch settle")))
    check("C4", "batch settlementJob 은 일치", q("batch settlementJob") == ["SettlementJobBatchBlackBoxTest"])
    check("C4", "batch settlementJo 처럼 접두만 같은 이름은 불일치", q("batch settlementJo") == [])
    check("C4", "runner Purge 는 PurgeRunner 테스트와 불일치", q("runner Purge") == [], str(q("runner Purge")))
    check("C4", "runner PurgeRunner 는 일치", q("runner PurgeRunner") == ["PurgeRunnerRunBlackBoxTest"])
    check("C4", "runner FQN 도 일치", q("runner com.example.PurgeRunner") == ["PurgeRunnerRunBlackBoxTest"])


def test_req146_scheduled_quartz_entry_query():
    """REQ-146a..b: scheduled/quartz --entry 는 테스트 클래스명 경계 일치로 기존 커버리지를 판정"""
    fixture = Path(__file__).resolve().parents[2] / "tests" / "springboot-scheduled"
    frecs = cli.collect_classes(cli.find_test_roots(fixture, []), fixture, cli.JavaParser())
    entry = "scheduled com.example.settle.schedule.SettleScheduler#settleDaily"
    fv = cli.build_entry_query(entry, frecs, {"blackbox": None})
    check("REQ-146a", "fixture(테스트 없음) + --entry scheduled …#settleDaily → no_existing_coverage",
          fv["verdict"] == "no_existing_coverage", str(fv.get("verdict")))
    tmp = Path(tempfile.mkdtemp())
    (tmp / "src/test/java/x").mkdir(parents=True)
    (tmp / "src/test/java/x/SettleNightlyQuartzBlackBoxTest.java").write_text(
        "package x;\nclass SettleNightlyQuartzBlackBoxTest { void a() {} }", encoding="utf-8")
    (tmp / "pom.xml").write_text("<project><artifactId>t</artifactId></project>", encoding="utf-8")
    recs = cli.collect_classes(cli.find_test_roots(tmp, []), tmp, cli.JavaParser())

    def q(entry):
        return cli.build_entry_query(entry, recs, {"blackbox": None})
    check("REQ-146b", "SettleNightlyQuartzBlackBoxTest 있는 디렉터리: quartz settle.nightly → existing_coverage_found",
          q("quartz settle.nightly")["verdict"] == "existing_coverage_found", str(q("quartz settle.nightly")["existing"]))
    check("REQ-146b", "quartz settle.night (접두만 같음) → 일치하지 않음(no_existing_coverage)",
          q("quartz settle.night")["verdict"] == "no_existing_coverage")
    check("scan-test-assets", "tmp(해당 테스트 없음) + scheduled …#settleDaily → no_existing_coverage",
          q(entry)["verdict"] == "no_existing_coverage")


def test_req251a_listener_entry_query():
    """REQ-251a: listener --entry 는 <Class><Method>ListenerBlackBoxTest 클래스명 경계 일치로 기존 커버리지를 판정"""
    tmp = Path(tempfile.mkdtemp())
    (tmp / "src/test/java/x").mkdir(parents=True)
    (tmp / "src/test/java/x/OrderEventListenerOnOrderCreatedListenerBlackBoxTest.java").write_text(
        "package x;\nclass OrderEventListenerOnOrderCreatedListenerBlackBoxTest { void a() {} }", encoding="utf-8")
    (tmp / "pom.xml").write_text("<project><artifactId>t</artifactId></project>", encoding="utf-8")
    recs = cli.collect_classes(cli.find_test_roots(tmp, []), tmp, cli.JavaParser())

    def q(entry):
        return cli.build_entry_query(entry, recs, {"blackbox": None})
    entry = "listener com.example.order.listener.OrderEventListener#onOrderCreated"
    check("REQ-251a", "OrderEventListenerOnOrderCreatedListenerBlackBoxTest 있음: listener …#onOrderCreated → existing_coverage_found",
          q(entry)["verdict"] == "existing_coverage_found", str(q(entry)["existing"]))
    check("REQ-251a", "다른 메서드(#onOrder) 는 불일치", q("listener com.example.order.listener.OrderEventListener#onOrder")["verdict"] == "no_existing_coverage")
    check("REQ-251a", "scheduled 로 질의하면 ListenerBlackBoxTest 는 불일치",
          q("scheduled com.example.order.listener.OrderEventListener#onOrderCreated")["verdict"] == "no_existing_coverage")
    try:
        q("listener com.example.NoMethod")
        raised = False
    except ValueError:
        raised = True
    check("REQ-251a", "listener 인데 #method 없으면 ValueError", raised)


def test_req251a_listener_entry_fixture():
    """REQ-251a: 테스트 없는 fixture 는 no_existing_coverage"""
    fixture = Path(__file__).resolve().parents[2] / "tests" / "springboot-listener"
    frecs = cli.collect_classes(cli.find_test_roots(fixture, []), fixture, cli.JavaParser())
    v = cli.build_entry_query("listener com.example.order.listener.OrderEventListener#onOrderCreated", frecs, {"blackbox": None})
    check("REQ-251a", "fixture(테스트 없음) → no_existing_coverage", v["verdict"] == "no_existing_coverage", str(v))


def _scan_match(entry: str, file_name: str) -> bool:
    """tmp 프로젝트에 file_name 테스트 클래스 1개를 두고 --entry 질의가 기존 커버리지로 판정하는지 반환."""
    tmp = Path(tempfile.mkdtemp())
    (tmp / "src/test/java/x").mkdir(parents=True)
    cls = file_name[:-len(".java")]
    (tmp / "src/test/java/x" / file_name).write_text("package x;\nclass %s { void a() {} }" % cls, encoding="utf-8")
    (tmp / "pom.xml").write_text("<project><artifactId>t</artifactId></project>", encoding="utf-8")
    recs = cli.collect_classes(cli.find_test_roots(tmp, []), tmp, cli.JavaParser())
    return cli.build_entry_query(entry, recs, {"blackbox": None})["verdict"] == "existing_coverage_found"


def test_req366a_dbjob_entry_query():
    """REQ-366a / C18: dbjob <lib>:<id> 는 <Pascal(file_stem)>DbJobBlackBoxTest 클래스명 경계 일치로 판정"""
    check("C18", "scan 클래스 매칭 (jobrunr:settle-daily)", _scan_match("dbjob jobrunr:settle-daily", "JobrunrSettleDailyDbJobBlackBoxTest.java"))
    check("C18", "scan 다른 클래스 불일치", not _scan_match("dbjob jobrunr:settle-daily", "JobrunrSettleDailyXDbJobBlackBoxTest.java"))
    check("REQ-366a", "dbscheduler:notify-user ↔ DbschedulerNotifyUserDbJobBlackBoxTest", _scan_match("dbjob dbscheduler:notify-user", "DbschedulerNotifyUserDbJobBlackBoxTest.java"))
    check("REQ-366a", "listener 접미 클래스는 dbjob 질의에 불일치", not _scan_match("dbjob jobrunr:settle-daily", "JobrunrSettleDailyListenerBlackBoxTest.java"))
    check("REQ-366a", "scheduled 질의는 DbJobBlackBoxTest 에 불일치", not _scan_match("scheduled com.example.JobrunrSettle#daily", "JobrunrSettleDailyDbJobBlackBoxTest.java"))
    # 최종 리뷰 #4: 대문자 스네이크 id — 생성 클래스 이름(inspect-batch pascal_name)과 같은 규칙으로 찾는다
    check("#4", "dbscheduler:SEND_MAIL ↔ DbschedulerSENDMAILDbJobBlackBoxTest (생성 이름)",
          _scan_match("dbjob dbscheduler:SEND_MAIL", "DbschedulerSENDMAILDbJobBlackBoxTest.java"))
    check("#4", "dbscheduler:SEND_MAIL 은 DbschedulerSendMailDbJobBlackBoxTest 와 불일치",
          not _scan_match("dbjob dbscheduler:SEND_MAIL", "DbschedulerSendMailDbJobBlackBoxTest.java"))
    for bad in ("dbjob settle-daily", "dbjob Jobrunr:x", "dbjob :x", "dbjob jobrunr:"):
        try:
            _scan_match(bad, "XDbJobBlackBoxTest.java")
            raised = False
        except ValueError:
            raised = True
        check("C18", "scan 음성 %s → ValueError" % bad, raised)


_rrecs = [{"java_class": type("C", (), {"name": "HeartbeatRunnerRunScheduledBlackBoxTest"})(), "path": "x", "source": ""}]
_rq = cli.build_entry_query("resident com.example.resident.loop.HeartbeatRunner#run", _rrecs, {"blackbox": None})
check("REQ-505b", "resident 질의 → <Class><Method>ScheduledBlackBoxTest 일치", [x["class"] for x in _rq["existing"]] == ["HeartbeatRunnerRunScheduledBlackBoxTest"],
      str(_rq["existing"]))
_brecs = [{"java_class": type("C", (), {"name": "SettleBatchBlackBoxTest"})(), "path": "x",
           "source": 'BatchLauncher.launch(tid, List.of("com.example.plain.SettleMain", "settle", "bbtg.tid=" + tid), Duration.ofMinutes(3));'}]
_bq = cli.build_entry_query("batch settle", _brecs, {"blackbox": None})
check("REQ-551a", "F2 batch 질의 → <Name>BatchBlackBoxTest 클래스명 일치 (#19)", [x["class"] for x in _bq["existing"]] == ["SettleBatchBlackBoxTest"], str(_bq["existing"]))


# 4b REQ-505b: executor <FQN>#<method>@<k> · quartz <SCHED>/<group>.<name> — 테스트 클래스명은 batch-map 저장 pascal_name + ScheduledBlackBoxTest
_xbmd = Path(tempfile.mkdtemp())
(_xbmd / "main-main-3.json").write_text(json.dumps({"kind": "executor_task", "name": "com.example.jx.Main#main@3", "file_stem": "main-main-3",
                                                     "pascal_name": "MainMain3"}), encoding="utf-8")
(_xbmd / "custom.json").write_text(json.dumps({"kind": "executor_task", "name": "com.example.jx.Main#main@4", "file_stem": "custom",
                                                "pascal_name": "StoredPascalName"}), encoding="utf-8")
(_xbmd / "report-daily-report-sched-a.json").write_text(json.dumps({"kind": "quartz_job", "name": "schedA/report.dailyReport",
                                                                    "file_stem": "report-daily-report-sched-a", "pascal_name": "ReportDailyReportSchedA"}), encoding="utf-8")
_xrecs = [{"java_class": type("C", (), {"name": n})(), "path": n, "source": ""} for n in (
    "MainMain3ScheduledBlackBoxTest", "MainMain30ScheduledBlackBoxTest", "MainMainScheduledBlackBoxTest", "MainMain4ScheduledBlackBoxTest",
    "StoredPascalNameScheduledBlackBoxTest", "ReportDailyReportSchedAScheduledBlackBoxTest", "ReportDailyReportSchedBScheduledBlackBoxTest",
    "ReportDailyReportQuartzBlackBoxTest")]
_xq = lambda e: [x["class"] for x in cli.build_entry_query(e, _xrecs, {"blackbox": None}, batch_map_dir=_xbmd)["existing"]]
check("REQ-505b", "selector with @k parsed — executor …@3 → MainMain3ScheduledBlackBoxTest 만", _xq("executor com.example.jx.Main#main@3") == ["MainMain3ScheduledBlackBoxTest"],
      str(_xq("executor com.example.jx.Main#main@3")))
check("REQ-505b", "stored pascal_name used for test class lookup (재조합 MainMain4 아님)", _xq("executor com.example.jx.Main#main@4") == ["StoredPascalNameScheduledBlackBoxTest"],
      str(_xq("executor com.example.jx.Main#main@4")))
check("REQ-505b", "non-Boot quartz_job — quartz <SCHED>/<group>.<name> → 저장 pascal_name(SCHED 포함)",
      _xq("quartz schedA/report.dailyReport") == ["ReportDailyReportSchedAScheduledBlackBoxTest"], str(_xq("quartz schedA/report.dailyReport")))
check("REQ-594a", "Boot quartz <group.name> 질의는 2차 규칙 그대로", _xq("quartz report.dailyReport") == ["ReportDailyReportQuartzBlackBoxTest"],
      str(_xq("quartz report.dailyReport")))
_xbad = []
for _e in ("executor com.example.jx.Main#main", "executor com.example.jx.Main#main@9", "quartz schedZ/report.dailyReport", "quartz schedA/"):
    try:
        _xq(_e)
    except ValueError:
        _xbad.append(_e)
check("REQ-505b", "@k 없는 선택자·batch-map 없는 선택자 → ValueError", len(_xbad) == 4, str(_xbad))

# 4c REQ-505b: cron <main FQN>#<method>@<k> — 저장 pascal_name + 상주형 ScheduledBlackBoxTest / 1회 실행형 BatchBlackBoxTest
(_xbmd / "report-main-settle.json").write_text(json.dumps({"kind": "cron_main", "name": "com.example.cu.ReportMain#settle@2", "lifecycle": "resident",
                                                            "file_stem": "report-main-settle", "pascal_name": "StoredSettle"}), encoding="utf-8")
(_xbmd / "export-main-export.json").write_text(json.dumps({"kind": "cron_main", "name": "com.example.os.ExportMain#export@0", "lifecycle": "terminating",
                                                            "file_stem": "export-main-export", "pascal_name": "ExportMainExport"}), encoding="utf-8")
_crecs = [{"java_class": type("C", (), {"name": n})(), "path": n, "source": ""} for n in (
    "StoredSettleScheduledBlackBoxTest", "ReportMainSettleScheduledBlackBoxTest", "StoredSettleBatchBlackBoxTest",
    "ExportMainExportBatchBlackBoxTest", "ExportMainExportScheduledBlackBoxTest")]
_cq = lambda e: [x["class"] for x in cli.build_entry_query(e, _crecs, {"blackbox": None}, batch_map_dir=_xbmd)["existing"]]
check("REQ-505b", "cron selector with @k parsed — resident → <pascal>ScheduledBlackBoxTest, one_shot → <pascal>BatchBlackBoxTest",
      (_cq("cron com.example.cu.ReportMain#settle@2"), _cq("cron com.example.os.ExportMain#export@0"))
      == (["StoredSettleScheduledBlackBoxTest"], ["ExportMainExportBatchBlackBoxTest"]),
      str((_cq("cron com.example.cu.ReportMain#settle@2"), _cq("cron com.example.os.ExportMain#export@0"))))
check("REQ-505b", "cron_main stored pascal_name used for test class lookup (재조합 ReportMainSettle 아님)",
      "ReportMainSettleScheduledBlackBoxTest" not in _cq("cron com.example.cu.ReportMain#settle@2"), str(_cq("cron com.example.cu.ReportMain#settle@2")))
_cbad = []
for _e in ("cron com.example.cu.ReportMain#settle", "cron com.example.cu.ReportMain#settle@9"):
    try:
        _cq(_e)
        _cbad.append(None)
    except ValueError as _ex:
        _cbad.append(str(_ex))
check("REQ-505b", "cron 선택자 형식 오류 → 정확한 문구, batch-map 없음 → inspect-batch --cron-main 안내",
      _cbad[0] == '--entry 형식: "cron <main FQN>#<method>@<k>" (예: cron com.example.cu.ReportMain#settle@1)' and "--cron-main" in (_cbad[1] or ""), str(_cbad))


def test_layout_4d():
    """4d Task 22 (REQ-589c): --layout / runtime.json 자동 인식 — 공통 정의 common_lib/selftest_parts/layout_tools.py."""
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from common_lib.selftest_parts import layout_tools

    def _adapter(name, actual, expected):
        check("REQ-589c", name, actual == expected, "actual=%r expected=%r" % (actual, expected))
    layout_tools.run_scan_test_assets(_adapter, Path(__file__).resolve().parent)


def main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in tests:
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            check(fn.__name__, "예외 발생", False, repr(exc))

    width = 76
    print("=" * width)
    failed = 0
    for case_id, desc, ok, detail in _RESULTS:
        print("%-12s %-46s %s" % (case_id, desc, "PASS" if ok else "FAIL"))
        if not ok or "-v" in sys.argv:
            print("             └ %s" % detail)
        failed += (not ok)
    print("=" * width)
    print("%d/%d PASS" % (len(_RESULTS) - failed, len(_RESULTS)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
