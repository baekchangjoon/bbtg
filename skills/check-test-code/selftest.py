#!/usr/bin/env python3
"""check-test-code 단위 셀프테스트 (외부 의존 없음).

실행: python3 skills/check-test-code/selftest.py
"""
from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
from pathlib import Path

_SKILL_DIR = Path(__file__).resolve().parent


def _load():
    spec = importlib.util.spec_from_file_location("ctc_cli", _SKILL_DIR / "cli.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ctc_cli"] = mod
    spec.loader.exec_module(mod)
    return mod


ctc = _load()
_results = []


def check(name, actual, expected):
    ok = actual == expected
    _results.append((name, ok, actual, expected))
    return ok


def _sql_issues(files: dict) -> list:
    """{filename: content} 를 임시 디렉토리에 쓰고 validate_sql_scope 결과를 반환."""
    with tempfile.TemporaryDirectory() as d:
        for fname, content in files.items():
            Path(d, fname).write_text(content, encoding="utf-8")
        return ctc.validate_sql_scope(d)


# ---------------------------------------------------------------------------
# B1: 괄호 안의 OR은 상위 AND로 이미 한정되어 있으므로 과대범위가 아니다
# ---------------------------------------------------------------------------
issues = _sql_issues({
    "x-teardown.sql":
        "DELETE FROM ORDERS WHERE ORDER_ID = '${ORDER_ID}' AND (status='A' OR status='B');\n",
})
check("B1 괄호 내부 OR은 오탐 아님", issues, [])

# 최상위 OR + 플레이스홀더 없는 항 → 위반
issues = _sql_issues({
    "y-teardown.sql":
        "DELETE FROM DIARY WHERE user_id = '${USER_ID}' OR primary_emotion = 'CALM';\n",
})
check("B1 최상위 OR 과대범위 탐지", len(issues), 1)
check("B1 메시지에 미한정 항 포함",
      "primary_emotion" in (issues[0] if issues else ""), True)

# ---------------------------------------------------------------------------
# B2: 서브쿼리의 WHERE가 아니라 바깥 WHERE를 검사해야 한다
# ---------------------------------------------------------------------------
issues = _sql_issues({
    "sub-teardown.sql":
        "DELETE FROM ORDER_ITEM WHERE order_id IN "
        "(SELECT id FROM ORDERS WHERE cust_id = 'X' OR status = 'DONE') "
        "AND item_id = '${ITEM_ID}';\n",
})
check("B2 서브쿼리 내부 OR은 바깥 조건으로 한정됨 → 오탐 아님", issues, [])

# 바깥 WHERE 자체가 없으면 서브쿼리가 있어도 위반
issues = _sql_issues({
    "sub2-teardown.sql":
        "DELETE FROM ORDER_ITEM;\n",
})
check("B2 WHERE 없는 DELETE 탐지", len(issues), 1)

# ---------------------------------------------------------------------------
# B3: 탭/개행 앞 WHERE도 인식해야 한다
# ---------------------------------------------------------------------------
issues = _sql_issues({
    "tab-teardown.sql": "DELETE FROM ORDERS\n\tWHERE\tORDER_ID = '${ORDER_ID}';\n",
})
check("B3 탭 구분 WHERE 인식 (오탐 없음)", issues, [])

issues = _sql_issues({
    "tab2-teardown.sql": "DELETE\tFROM\tORDERS;\n",
})
check("B3 탭 구분 WHERE 없음 탐지", len(issues), 1)

# 문자열 리터럴 안의 세미콜론이 문장을 쪼개지 않아야 한다
issues = _sql_issues({
    "semi-teardown.sql":
        "DELETE FROM LOGS WHERE msg = 'a;b' AND log_id = '${LOG_ID}';\n",
})
check("문자열 내 세미콜론 무시", issues, [])

# TRUNCATE 금지
issues = _sql_issues({"t-teardown.sql": "TRUNCATE TABLE ORDERS;\n"})
check("TRUNCATE 탐지", len(issues) >= 1, True)

# setup에 INSERT가 없으면 위반, 있으면 통과
issues = _sql_issues({"a-setup.sql": "DELETE FROM ORDERS WHERE ID = '${ID}';\n"})
check("INSERT 없는 setup 탐지", len(issues), 1)
issues = _sql_issues({
    "b-setup.sql": "DELETE FROM ORDERS WHERE ID = '${ID}';\n"
                   "INSERT INTO ORDERS (ID) VALUES ('${ID}');\n"})
check("INSERT 있는 setup 통과", issues, [])

# ---------------------------------------------------------------------------
# A1: assertFalse(rs.next()) 오탐 — 위반이 아니라 경고여야 한다
# ---------------------------------------------------------------------------
legit_cardinality = """
class T {
  void t() throws Exception {
    ResultSet rs = ps.executeQuery();
    assertTrue(rs.next());
    assertEquals("COMPLETED", rs.getString("status"));
    assertFalse(rs.next());
  }
}
"""
check("A1 정당한 cardinality 단언은 위반 아님",
      ctc._find_always_true_assertions(legit_cardinality), [])
check("A1 정당한 cardinality 단언은 경고로 안내",
      len(ctc._find_assertion_warnings(legit_cardinality)), 1)

deletion_check = """
class T {
  void t() throws Exception {
    ResultSet rs = ps.executeQuery();
    assertFalse(rs.next());
  }
}
"""
check("A1 삭제 검증(선행 next 없음)은 위반 아님",
      ctc._find_always_true_assertions(deletion_check), [])
check("A1 삭제 검증은 경고도 없음",
      ctc._find_assertion_warnings(deletion_check), [])

# 진짜 항상 참인 단언은 여전히 위반
check("항상 참 size()>=0 탐지",
      len(ctc._find_always_true_assertions("assertTrue(list.size() >= 0);")), 1)
check("항상 참 리터럴 단언 탐지",
      len(ctc._find_always_true_assertions("assertTrue(true);")), 1)

# ---------------------------------------------------------------------------
# validate_java_file 3-튜플 계약
# ---------------------------------------------------------------------------
with tempfile.TemporaryDirectory() as d:
    jf = Path(d, "T.java")
    jf.write_text(legit_cardinality, encoding="utf-8")
    ret = ctc.validate_java_file(str(jf))
    check("validate_java_file은 (valid, violations, warnings) 3-튜플", len(ret), 3)
    check("정당한 테스트는 valid=True", ret[0], True)
    # 파일 없음 경로도 동일한 3-튜플 계약을 지켜야 한다 (호출부 언패킹 크래시 방지)
    missing = ctc.validate_java_file(str(Path(d, "NoSuchFile.java")))
    check("파일 없음도 3-튜플", (len(missing), missing[0], missing[2]), (3, False, []))


# ---------------------------------------------------------------------------
# D3: 주석/Javadoc 안의 금지 키워드는 위반이 아니다.
#     Step 0.5는 "기존 자산이 in-process(@SpringBootTest / MockMvc)라 재사용하지 않는다"는
#     판정 근거를 Javadoc에 남기라고 요구한다 — 그 설명이 exit 1을 내면 두 지침이 충돌한다.
# ---------------------------------------------------------------------------
def _validate(source: str):
    with tempfile.TemporaryDirectory() as d:
        jf = Path(d, "T.java")
        jf.write_text(source, encoding="utf-8")
        return ctc.validate_java_file(str(jf))


javadoc_only = '''
/**
 * Black-Box API Integration Test
 *
 * Existing coverage 판정: 기존 테스트는 in-process(@SpringBootTest / MockMvc)이므로
 * 재사용하지 않는다. @MockBean, @Autowired, stubFor( 를 쓰는 자산은 블랙박스가 아니다.
 */
class T {
    // 아래 주석은 설명일 뿐이다: mockStatic, MockedConstruction, org.mockito. 금지
    @Test
    void happyPath() {
        given().get("/api/x").then().statusCode(200);
    }
}
'''
valid, violations, _ = _validate(javadoc_only)
check("D3 Javadoc/주석 속 금지 키워드는 위반 아님", violations, [])
check("D3 주석만 있는 파일은 valid", valid, True)

real_violation = '''
/** 이 주석은 무해하다: @MockBean */
class T {
    @MockBean
    private FooService foo;
}
'''
valid, violations, _ = _validate(real_violation)
check("D3 실제 코드의 금지 키워드는 여전히 위반", valid, False)
check("D3 위반 1건만 보고(주석 중복 계상 없음)",
      [v for v in violations if "@MockBean" in v], ["금지 키워드 발견: @MockBean"])

commented_import = '''
class T {
    // import com.example.demo.service.FooService;  ← 예전에 쓰던 방식
}
'''
pat = ctc._build_internal_import_pattern([r'com\.example\.demo\.'])
with tempfile.TemporaryDirectory() as d:
    jf = Path(d, "T.java")
    jf.write_text(commented_import, encoding="utf-8")
    check("D3 주석 내부 import 무시", ctc.validate_java_file(str(jf), pat)[1], [])
    jf.write_text("import com.example.demo.service.FooService;\nclass T {}\n",
                  encoding="utf-8")
    check("D3 실제 내부 import는 위반",
          len(ctc.validate_java_file(str(jf), pat)[1]), 1)

# 문자열 리터럴은 보존해야 한다 — 리터럴 속 '//'를 주석으로 오인하면 뒤의 진짜 위반을 놓친다
literal_then_violation = '''
class T {
    String url = "http://localhost:8080/api";
    @MockBean private Foo foo;
}
'''
check("D3 문자열 속 '//' 뒤의 실제 위반을 놓치지 않음",
      _validate(literal_then_violation)[0], False)

block_comment_then_violation = '''
class T {
    String s = "/* not a comment */";
    @Autowired private Foo foo;
}
'''
check("D3 문자열 속 블록 주석 기호 뒤의 위반도 탐지",
      _validate(block_comment_then_violation)[0], False)

check("D3 strip_java_comments는 줄 수를 보존",
      ctc.strip_java_comments("a\n// x\n/* y\n z */\nb").count("\n"),
      "a\n// x\n/* y\n z */\nb".count("\n"))


def main():
    failed = [r for r in _results if not r[1]]
    for name, ok, actual, expected in _results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
        if not ok:
            print(f"        actual={actual!r}\n        expected={expected!r}")
    print(f"\ncheck-test-code selftest: {len(_results) - len(failed)}/{len(_results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
