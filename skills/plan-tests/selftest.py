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
