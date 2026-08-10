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
