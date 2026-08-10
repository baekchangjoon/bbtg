#!/usr/bin/env python3
"""
assess-coverage: JaCoCo 리포트 분석 스킬

server-coverage 스킬이 생성한 XML/HTML 리포트를 파싱하여:
1. 타겟 클래스의 INSTRUCTION 커버리지 판정 (PASS/FAIL)
2. 메서드별 커버리지 분석 (missed > 0)
3. 미커버 라인 추출 (HTML 파싱, nc/pc span)
4. dependency-map 산출물 기반 메서드 단위 자동 필터링
"""
from __future__ import annotations


import argparse
import html.parser
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


# ─────────────────────────────────────────────
# dependency-map 산출물 파싱
# ─────────────────────────────────────────────

def parse_dependency_tree(md_path: Path) -> dict[str, list[str]]:
    """dependency-map 산출물(.md)에서 클래스→메서드 매핑을 추출한다.

    반환 형식: { "ClassName": ["method1", "method2"], ... }

    파싱 대상 패턴:
      - 의존성 트리 내 [DI] lines:  "├── [DI] OpenApiService.getCampaignList"
      - 인터셉터 DB 의존성:         "[Interceptor] → OpenApiService.getOpenApiAuth"
      - 핸들러 메서드 (트리 루트):    "sampleList" (### 헤더 아래 ``` 블록 첫 줄)
      - 컨트롤러 클래스명:           "## 기본 정보" 섹션의 클래스 FQN
    """
    content = md_path.read_text(encoding="utf-8")
    result: dict[str, list[str]] = {}

    # 1. 컨트롤러 클래스명 추출
    controller_class = None
    m = re.search(r"- 클래스: `[\w.]+\.(\w+)`", content)
    if m:
        controller_class = m.group(1)

    # 2. 핸들러 메서드명 추출 (### 헤더에서)
    handler_methods = re.findall(r"^### (\w+)\s", content, re.MULTILINE)

    # 컨트롤러에 핸들러 메서드 등록
    if controller_class and handler_methods:
        result[controller_class] = list(handler_methods)

    # 3. [DI]/[Repository]/[Mapper]/[Dao]/[Call] 패턴: "ClassName.methodName"
    #    (DAO가 직접 주입된 호출은 [Repository]/[Mapper]로 표기된다 — S1 계약)
    di_pattern = re.compile(r"\[(?:DI|Repository|Mapper|Dao|DAO|Call)\]\s+(\w+)\.(\w+)")
    for cls_name, method_name in di_pattern.findall(content):
        result.setdefault(cls_name, [])
        if method_name not in result[cls_name]:
            result[cls_name].append(method_name)

    # 4. [Interceptor] → 패턴: "ClassName.methodName"
    interceptor_pattern = re.compile(r"\[Interceptor\].*?(\w+)\.(\w+)")
    for cls_name, method_name in interceptor_pattern.findall(content):
        result.setdefault(cls_name, [])
        if method_name not in result[cls_name]:
            result[cls_name].append(method_name)

    return result


# ─────────────────────────────────────────────
# XML 파싱: 클래스/메서드별 커버리지
# ─────────────────────────────────────────────

def _has_counter(element, counter_type: str) -> bool:
    """해당 타입의 카운터 요소가 존재하는지 (값이 0/0 이어도 존재는 존재다)."""
    return any(c.get("type") == counter_type for c in element.findall("counter"))


def _counter(element, counter_type: str) -> tuple[int, int]:
    """(missed, covered) 반환. 카운터가 없으면 (0, 0).

    JaCoCo는 분기가 하나도 없는 메서드에 BRANCH 카운터 자체를 내보내지 않는다.
    즉 (0, 0)은 "분기 커버리지 0%"가 아니라 "분기가 존재하지 않음"을 뜻한다.
    """
    for counter in element.findall("counter"):
        if counter.get("type") == counter_type:
            return int(counter.get("missed", 0)), int(counter.get("covered", 0))
    return 0, 0


def parse_class_coverage(
    xml_path: Path,
    target_classes: list[str],
    method_filter: dict[str, list[str]] | None = None,
) -> list[dict]:
    """XML 리포트에서 타겟 클래스의 INSTRUCTION/BRANCH 커버리지 추출

    method_filter가 지정되면 해당 메서드들만 합산한 값을 주 지표로 삼되,
    **클래스 전체 수치도 함께 반환한다** (S9: 필터 수치를 '대상 클래스' 커버리지로
    오표기하는 것을 막기 위해 두 값을 항상 병기한다).
    """
    tree = ET.parse(str(xml_path))
    root = tree.getroot()
    results = []

    for pkg in root.findall(".//package"):
        for cls in pkg.findall("class"):
            full_name = cls.get("name", "")
            simple_name = full_name.split("/")[-1]

            if not any(t in simple_name for t in target_classes):
                continue

            all_methods = _parse_all_methods(cls)

            # 클래스 전체(필터 미적용) 수치 — 항상 계산한다
            cls_missed, cls_covered = _counter(cls, "INSTRUCTION")
            cls_br_missed, cls_br_covered = _counter(cls, "BRANCH")
            # C2: metric type을 혼동하지 않도록 LINE/METHOD 카운터도 함께 보존한다
            cls_line_missed, cls_line_covered = _counter(cls, "LINE")
            cls_mth_missed, cls_mth_covered = _counter(cls, "METHOD")

            # 이 클래스에 대한 메서드 필터가 있는지 확인
            cls_methods = None
            if method_filter:
                for filter_cls, filter_methods in method_filter.items():
                    if filter_cls in simple_name:
                        cls_methods = filter_methods
                        break

            entry = {
                "class": simple_name,
                "full_name": full_name,
                # 클래스 전체 실측치 (필터와 무관)
                "class_missed": cls_missed,
                "class_covered": cls_covered,
                "class_total": cls_missed + cls_covered,
                "class_branch_missed": cls_br_missed,
                "class_branch_covered": cls_br_covered,
                "class_branch_total": cls_br_missed + cls_br_covered,
                "class_line_covered": cls_line_covered,
                "class_line_total": cls_line_missed + cls_line_covered,
                "class_method_covered": cls_mth_covered,
                "class_method_total": cls_mth_missed + cls_mth_covered,
            }

            if cls_methods:
                filtered = [m for m in all_methods if m["name"] in cls_methods]
                if not filtered:
                    continue
                entry.update({
                    "scope": "method-filtered",
                    "missed": sum(m["missed"] for m in filtered),
                    "covered": sum(m["covered"] for m in filtered),
                    "total": sum(m["total"] for m in filtered),
                    "branch_missed": sum(m["branch_missed"] for m in filtered),
                    "branch_covered": sum(m["branch_covered"] for m in filtered),
                    "branch_total": sum(m["branch_total"] for m in filtered),
                    "methods": [m for m in filtered if m["missed"] > 0],
                    # E1/TAUTOLOGY 경고용 — missed==0인 메서드까지 모두 보존한다
                    "all_methods": filtered,
                    "method_filter": True,
                    "filtered_methods": [m["name"] for m in filtered],
                })
            else:
                # 클래스 레벨 INSTRUCTION + BRANCH
                # INSTRUCTION 카운터가 있으면 값이 0/0 이어도 판정 집합에 포함한다
                # (E1 회귀 방지 — 0/0은 0%로 계산되어 FAIL이 된다)
                if not _has_counter(cls, "INSTRUCTION"):
                    continue
                entry.update({
                    "scope": "class",
                    "missed": cls_missed,
                    "covered": cls_covered,
                    "total": cls_missed + cls_covered,
                    "branch_missed": cls_br_missed,
                    "branch_covered": cls_br_covered,
                    "branch_total": cls_br_missed + cls_br_covered,
                    "methods": [m for m in all_methods if m["missed"] > 0],
                    "all_methods": all_methods,
                    "method_filter": False,
                })
            results.append(entry)

    return results


def _parse_all_methods(cls_element) -> list[dict]:
    """클래스 내 모든 메서드의 INSTRUCTION/BRANCH 커버리지 추출"""
    methods = []
    for method in cls_element.findall("method"):
        name = method.get("name")
        if not _has_counter(method, "INSTRUCTION"):
            continue
        missed, covered = _counter(method, "INSTRUCTION")
        # 0/0(코드 없는 마커/인터페이스 메서드)도 그대로 포함한다.
        # 제외하면 기존 게이트의 판정 집합이 바뀌어 FAIL이 PASS로 뒤집힌다(E1).
        br_missed, br_covered = _counter(method, "BRANCH")
        methods.append({
            "name": name,
            "missed": missed,
            "covered": covered,
            "total": missed + covered,
            "branch_missed": br_missed,
            "branch_covered": br_covered,
            "branch_total": br_missed + br_covered,
        })
    return methods


def _pct(covered: int, total: int) -> float:
    return covered / total * 100 if total > 0 else 0.0


def _ratio(covered: int, total: int) -> str:
    """`19/38 (50.0%)` 형태. 카운터가 아예 없으면 '해당 없음'으로 구분한다."""
    if total <= 0:
        return "해당 없음(카운터 없음)"
    return f"{covered}/{total} ({_pct(covered, total):.1f}%)"


def _metric_summary(entry: dict) -> str:
    """C2/C3 — 클래스 전체 수치를 metric type과 함께 한 줄로 만든다.

    JaCoCo의 INSTRUCTION / BRANCH / LINE / METHOD는 서로 다른 지표다.
    "메서드 81.9%"처럼 어떤 카운터인지 밝히지 않은 보고가 실제로 오보를 냈다
    (INSTRUCTION 81.9% vs METHOD 42.9%). 항상 라벨을 붙여 병기한다.
    """
    return (f"INSTRUCTION {_ratio(entry['class_covered'], entry['class_total'])}"
            f" | BRANCH {_ratio(entry['class_branch_covered'], entry['class_branch_total'])}"
            f" | LINE {_ratio(entry.get('class_line_covered', 0), entry.get('class_line_total', 0))}"
            f" | METHOD {_ratio(entry.get('class_method_covered', 0), entry.get('class_method_total', 0))}")


def is_tautological(entry: dict) -> bool:
    """커버리지 100%가 tautology인가 — 분기가 0개인데 명령어 커버리지가 100%인 경우.

    근거: 분기가 없는 메서드는 happy path 1건만으로 instruction/line/branch가
    모두 최댓값이 된다. 이 상태에서 "70% 이상" 게이트는 항상 참인 명제이며,
    테스트를 몇 건 더 써도 지표가 움직이지 않는다(tainted-spring-community
    createPost 사례: 18건을 추가해도 커버리지 변화 0).
    """
    return entry.get("branch_total", 0) == 0 and entry["total"] > 0 and entry["missed"] == 0


# ─────────────────────────────────────────────
# HTML 파싱: 미커버 라인 추출
# ─────────────────────────────────────────────

class UncoveredLineParser(html.parser.HTMLParser):
    """JaCoCo HTML 리포트에서 nc(not covered), pc(partially covered) 라인 추출"""

    def __init__(self):
        super().__init__()
        self.in_span = False
        self.current_class = ""
        self.lines: list[tuple[str, str]] = []  # (nc|pc, code_text)

    def handle_starttag(self, tag, attrs):
        if tag == "span":
            cls = dict(attrs).get("class", "")
            if cls in ("nc", "pc"):
                self.current_class = cls
                self.in_span = True

    def handle_endtag(self, tag):
        if tag == "span":
            self.in_span = False
            self.current_class = ""

    def handle_data(self, data):
        if self.in_span and self.current_class in ("nc", "pc"):
            stripped = data.strip()
            if stripped and len(stripped) > 2:
                self.lines.append((self.current_class, stripped))


def find_html_report(report_dir: Path, class_full_name: str) -> Path | None:
    """클래스의 HTML 리포트 파일 찾기"""
    parts = class_full_name.rsplit("/", 1)
    if len(parts) == 2:
        pkg, cls_name = parts
        pkg_dotted = pkg.replace("/", ".")
        html_file = report_dir / pkg_dotted / f"{cls_name}.java.html"
        if html_file.exists():
            return html_file

    cls_simple = class_full_name.split("/")[-1]
    matches = list(report_dir.glob(f"**/{cls_simple}.java.html"))
    return matches[0] if matches else None


def parse_uncovered_lines(html_path: Path) -> list[tuple[str, str]]:
    """HTML 리포트에서 미커버 라인 추출"""
    content = html_path.read_text(encoding="utf-8", errors="replace")
    parser = UncoveredLineParser()
    parser.feed(content)
    return parser.lines


# ─────────────────────────────────────────────
# 출력
# ─────────────────────────────────────────────

def print_coverage_report(results: list[dict], threshold: float):
    """커버리지 판정 결과 출력.

    S9: 산출 범위(메서드 필터 적용 여부)를 명시하고, INSTRUCTION과 BRANCH를 병기한다.
    메서드 필터가 적용된 경우 클래스 전체 수치도 함께 출력해 오표기를 막는다.
    """
    print()
    print("=" * 72)
    print("  Coverage Analysis")
    print("=" * 72)

    filtered_any = any(r.get("method_filter") for r in results)
    scope_label = ("메서드 필터 적용 (엔드포인트가 호출하는 메서드만 합산)"
                   if filtered_any else "클래스 전체 (필터 미적용)")
    print(f"\n  산출 범위: {scope_label}")
    print(f"  판정 지표: INSTRUCTION (threshold: {threshold:.0f}%) — BRANCH는 참고 병기")
    print("  " + "─" * 66)
    print(f"  {'Class':<32} {'INSTR':>13} {'%':>6}  {'BRANCH':>11} {'%':>6}  Status")
    print("  " + "─" * 66)

    pass_count = 0
    fail_count = 0

    for r in results:
        pct = _pct(r["covered"], r["total"])
        br_pct = _pct(r["branch_covered"], r["branch_total"])
        status = "✅ PASS" if pct >= threshold else "❌ FAIL"
        if pct >= threshold:
            pass_count += 1
        else:
            fail_count += 1
        instr = f"{r['covered']}/{r['total']}"
        if r.get("branch_total", 0) > 0:
            branch = f"{r['branch_covered']}/{r['branch_total']}"
            br_txt = f"{br_pct:>5.1f}%"
        else:
            branch = "분기 없음"
            br_txt = "     -"
        print(f"  {r['class']:<32} {instr:>13} {pct:>5.1f}%  {branch:>11} {br_txt}  {status}")
        if r.get("method_filter"):
            print(f"      ↳ 대상 메서드: {', '.join(r['filtered_methods'])}")

    # C2/C3: 보고서에 그대로 옮겨 적을 1줄 요약 — metric type을 명시하고
    #        클래스 BRANCH를 **항상** 병기한다 (필터 적용 여부와 무관).
    print("\n  📋 보고용 요약 (metric type 명시 — 이 문장을 그대로 옮겨 적을 것)")
    print("  " + "─" * 66)
    for r in results:
        print(f"   • {r['class']} 클래스 전체: {_metric_summary(r)}")
        if r.get("method_filter"):
            print(f"     └ 메서드 필터({', '.join(r['filtered_methods'])}) 기준: "
                  f"INSTRUCTION {r['covered']}/{r['total']} "
                  f"({_pct(r['covered'], r['total']):.1f}%), "
                  f"BRANCH {_ratio(r['branch_covered'], r['branch_total'])}")

    has_methods = any(r["methods"] for r in results)
    if has_methods:
        print(f"\n  Method Coverage (missed > 0) — 아래 %는 모두 INSTRUCTION 기준")
        print("  " + "─" * 66)
        for r in results:
            if r["methods"]:
                print(f"  {r['class']}:")
                for m in r["methods"]:
                    pct = _pct(m["covered"], m["total"])
                    br = (f"  BRANCH {m['branch_covered']}/{m['branch_total']} "
                          f"({_pct(m['branch_covered'], m['branch_total']):.1f}%)"
                          if m["branch_total"] else "  BRANCH 분기 없음")
                    print(f"    {m['name']:<30} INSTRUCTION {m['covered']:>4}/{m['total']:<5} "
                          f"{pct:>5.1f}%  (missed={m['missed']}){br}")
        print("\n  ⚠️  메서드별 %는 **INSTRUCTION** 값입니다. JaCoCo의 METHOD 카운터"
              "(메서드 실행 여부)와는")
        print("      전혀 다른 지표이므로, 보고서에 '메서드 커버리지 NN%'라고만 쓰지 마세요 —")
        print("      위 '보고용 요약'의 METHOD 값을 함께 적으세요.")

    # 분기 0개 + 100% 커버 항목의 tautology 경고 (판정·종료 코드에는 영향 없음)
    print_tautology_warnings(results)

    total_classes = pass_count + fail_count
    print(f"\n  Overall: {pass_count}/{total_classes} PASS, {fail_count}/{total_classes} FAIL")
    if filtered_any:
        print("\n  ⚠️  위 수치는 **메서드 필터 기준**입니다. 보고서에 '대상 클래스 커버리지'로")
        print("      옮겨 적지 마세요 — 클래스 전체 수치는 각 행의 '클래스 전체(참고)' 값입니다.")
    if any(r["branch_total"] and _pct(r["branch_covered"], r["branch_total"]) < threshold
           for r in results):
        print("  ⚠️  BRANCH 커버리지가 임계값 미만인 클래스가 있습니다. LINE/INSTRUCTION만 높고")
        print("      BRANCH가 낮으면 조건 분기가 한쪽만 실행된 것이므로 케이스를 보강하세요.")
    print("=" * 72)

    return fail_count == 0


def print_tautology_warnings(results: list[dict]):
    """분기 0개 + 100% 커버 항목에 tautology 경고를 출력한다.

    이 경고는 PASS/FAIL 판정과 종료 코드에 영향을 주지 않는다(기존 게이트 비파괴).
    """
    taut_methods = []
    for r in results:
        for m in r.get("all_methods", []):
            if is_tautological(m):
                taut_methods.append((r["class"], m))
    taut_classes = [r for r in results if is_tautological(r)]

    if not taut_methods and not taut_classes:
        return

    print("\n  ⚠️  커버리지 한계 경고 — TAUTOLOGY")
    print("  " + "─" * 66)
    print("  아래 항목은 조건 분기가 0개입니다. 분기가 없으면 happy path 1건만으로")
    print("  커버리지가 100%가 되며, '70% 이상' 게이트는 항상 참인 명제가 됩니다.")
    print("  즉 이 항목들의 100%는 테스트 충분성에 대해 아무 정보도 주지 않습니다.")
    print("  (실제 사례: 커버리지 100%인데 이벤트 발행을 제거해도 전 테스트 통과)")
    print()
    for cls_name, m in taut_methods:
        print(f"   • {cls_name}.{m['name']}  INSTR {m['covered']}/{m['total']} 100% / 분기 0개")
    for r in taut_classes:
        if not any(c == r["class"] for c, _ in taut_methods):
            print(f"   • {r['class']} (클래스 전체)  INSTR {r['covered']}/{r['total']} 100% / 분기 0개")
    print()
    print("  → 다음 단계(필수): assess-mutation 스킬로 뮤테이션 검증을 수행하세요.")
    print("     python3 \"$CLAUDE_PLUGIN_ROOT\"/skills/assess-mutation/cli.py plan \\")
    print("       --file <대상 Java 파일> --method <메서드명>")


# ─────────────────────────────────────────────
# C1: 미커버 3분류 (범위 밖 / 도달 불가 / 도달 가능하나 미작성)
# ─────────────────────────────────────────────

UNCOVERED_CATEGORIES = ("OUT_OF_SCOPE", "UNREACHABLE", "MISSING_TEST")

_CATEGORY_CRITERIA = """\
  분류 기준 (셋 중 정확히 하나를 고르고 근거를 적는다 — '미분류' 금지)
  ──────────────────────────────────────────────────────────────────
  [OUT_OF_SCOPE]  범위 밖
      이 엔드포인트의 호출 경로에 아예 없는 코드(다른 핸들러/다른 엔드포인트 전용).
      근거 = 그 코드를 실행시키는 엔드포인트 이름. dependency-map 산출물로 확인 가능.
  [UNREACHABLE]   도달 불가
      호출 경로에는 있으나 HTTP 표면의 **어떤 입력으로도** 실행시킬 수 없다.
      근거 = 왜 불가한지(방어적 분기, 상위 계층이 이미 차단, 도달에 내부 상태 조작 필요 등).
      ⚠️ 이것은 기본값이 아니다. "만들기 어렵다"는 도달 불가가 아니라 MISSING_TEST다.
         실제로 도달 가능한 catch 블록을 '블랙박스로 도달 불가'로 잘못 분류해 보강을
         생략한 결과, 7 instruction만 채우면 FAIL(68.8%)이 PASS(71.8%)로 뒤집히는
         사례가 있었다. 판정 전에 "이 분기를 타는 요청 입력이 정말 없는가"를 한 번 더 물어라.
  [MISSING_TEST]  도달 가능하나 미작성
      요청 입력으로 실행시킬 수 있는데 케이스를 아직 안 썼다.
      근거 = 어떤 요청(본문/헤더/시드 데이터)으로 도달시킬 수 있는지."""


def print_uncovered_classification_slot(results: list[dict]):
    """미커버 지점을 3분류로 강제하는 리포트 슬롯을 출력한다.

    자동 분류는 소스 의미론을 알아야 하므로 하지 않는다. 대신 (a) 분류 기준을 못 박고,
    (b) 채워야 할 표를 만들어 주고, (c) `--classification` 으로 채운 결과를 기계 검증한다.
    """
    targets = [r for r in results if r["missed"] > 0]
    if not targets:
        return
    print("\n  🧭 미커버 분류 슬롯 (C1 — 보강 생략 전에 반드시 채울 것)")
    print("  " + "─" * 66)
    print(_CATEGORY_CRITERIA)
    print()
    print("  아래 표를 채워 파일로 저장하고 `--classification <파일>` 로 재실행하면")
    print("  누락·미분류를 기계가 검증한다. 형식: `Class#method = CATEGORY : 근거`")
    print()
    for r in targets:
        uncovered_methods = [m["name"] for m in r["methods"]] or ["(클래스 전체)"]
        for name in uncovered_methods:
            print(f"  {r['class']}#{name} = <OUT_OF_SCOPE|UNREACHABLE|MISSING_TEST> : <근거>")


def parse_classification(path: Path) -> tuple:
    """분류 파일을 파싱한다. 반환: (entries, format_errors)

    entries: list[dict(class, method, category, rationale)]
    """
    entries = []
    errors = []
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("//"):
            continue
        if "=" not in line:
            errors.append(f"{path.name}:{lineno} 형식 오류 — `Class#method = CATEGORY : 근거` 가 아님: {line}")
            continue
        target, rest = line.split("=", 1)
        if ":" in rest:
            category, rationale = rest.split(":", 1)
        else:
            category, rationale = rest, ""
        category = category.strip().upper()
        rationale = rationale.strip()
        cls_name, _, method_name = target.strip().partition("#")
        if category not in UNCOVERED_CATEGORIES:
            errors.append(
                f"{path.name}:{lineno} 알 수 없는 분류 `{category}` — "
                f"{'/'.join(UNCOVERED_CATEGORIES)} 중 하나여야 한다")
            continue
        if len(rationale) < 8:
            errors.append(
                f"{path.name}:{lineno} `{target.strip()}` ({category}) 의 근거가 비었거나 "
                f"너무 짧다 — 왜 그 분류인지 한 문장으로 적어라")
            continue
        entries.append({"class": cls_name.strip(), "method": method_name.strip(),
                        "category": category, "rationale": rationale})
    return entries, errors


def validate_classification(results: list[dict], entries: list, errors: list) -> list:
    """미커버가 있는 모든 클래스가 분류되었는지 검증한다. 문제 목록을 반환."""
    problems = list(errors)
    classified = {}
    for e in entries:
        classified.setdefault(e["class"], []).append(e)

    for r in results:
        if r["missed"] <= 0:
            continue
        matched = [e for cls, items in classified.items() if cls in r["class"]
                   or r["class"] in cls for e in items]
        if not matched:
            problems.append(
                f"{r['class']}: 미커버 {r['missed']} instruction 이 있는데 분류가 없다 — "
                f"{'/'.join(UNCOVERED_CATEGORIES)} 중 하나로 분류하고 근거를 적어라")
            continue
        if all(e["category"] == "UNREACHABLE" for e in matched):
            problems.append(
                f"{r['class']}: 미커버 전체를 UNREACHABLE 로 분류했다 — 도달 불가는 기본값이 "
                f"아니다. 각 항목이 정말 어떤 HTTP 입력으로도 실행되지 않는지 재확인하라 "
                f"(도달 가능한 지점을 도달 불가로 오분류하면 보강 없이 FAIL이 굳는다)")
    return problems


def print_uncovered_lines(results: list[dict], report_dir: Path, max_lines: int = 100):
    """미커버 라인 상세 출력"""
    for r in results:
        html_path = find_html_report(report_dir, r["full_name"])
        if not html_path:
            print(f"\n  ⚠️  HTML 리포트 없음: {r['class']}")
            continue

        lines = parse_uncovered_lines(html_path)
        if not lines:
            print(f"\n  ✅ {r['class']}: 미커버 라인 없음")
            continue

        print(f"\n  Uncovered Lines: {r['class']} ({len(lines)} lines)")
        print("  " + "─" * 54)
        for i, (cls, text) in enumerate(lines):
            if i >= max_lines:
                print(f"  ... ({len(lines) - max_lines} more lines)")
                break
            marker = "NC" if cls == "nc" else "PC"
            display = text[:100] + "..." if len(text) > 100 else text
            print(f"  [{marker}] {display}")

    print()


# ─────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="JaCoCo 커버리지 리포트 분석")
    parser.add_argument("--classes", required=True,
                        help="분석 대상 클래스명 (쉼표 구분, 단순 클래스명)")
    parser.add_argument("--dependency-map", default=None,
                        help="dependency-map 산출물 경로 (.md). "
                             "지정 시 산출물에서 클래스→메서드 매핑을 자동 추출하여 "
                             "해당 엔드포인트가 호출하는 메서드만으로 커버리지를 측정")
    parser.add_argument("--uncovered", action="store_true",
                        help="미커버 라인 상세 분석 출력")
    parser.add_argument("--threshold", type=float, default=70.0,
                        help="PASS/FAIL 판정 임계값 %% (기본: 70)")
    parser.add_argument("--report-dir", default="",
                        help="리포트 디렉토리 (미지정 시 빌드 시스템에 따라 자동 감지)")
    parser.add_argument("--max-lines", type=int, default=100,
                        help="미커버 라인 최대 출력 수 (기본: 100)")
    parser.add_argument("--classification", default=None,
                        help="미커버 3분류 파일(C1). 각 줄 `Class#method = "
                             "OUT_OF_SCOPE|UNREACHABLE|MISSING_TEST : 근거`. "
                             "지정하면 미커버가 있는 클래스가 빠짐없이 분류되었는지 검증하고, "
                             "미분류/근거 누락이 있으면 exit 1")

    args = parser.parse_args()

    # report-dir 자동 감지
    if args.report_dir:
        report_dir = Path(args.report_dir)
    else:
        # Gradle 경로 먼저 확인, 없으면 Maven 경로
        gradle_dir = Path("build/reports/server-coverage")
        maven_dir = Path("target/site/server-coverage")
        if (gradle_dir / "server-coverage.xml").exists():
            report_dir = gradle_dir
        elif (maven_dir / "server-coverage.xml").exists():
            report_dir = maven_dir
        else:
            report_dir = maven_dir  # fallback

    xml_path = report_dir / "server-coverage.xml"

    if not xml_path.exists():
        print(f"❌ XML 리포트 없음: {xml_path}")
        print("   server-coverage 스킬로 먼저 리포트를 생성하세요.")
        sys.exit(1)

    target_classes = [c.strip() for c in args.classes.split(",") if c.strip()]

    # dependency-map 산출물에서 메서드 필터 자동 추출
    method_filter = None
    if args.dependency_map:
        dt_path = Path(args.dependency_map)
        if not dt_path.exists():
            print(f"⚠️  dependency-map 산출물 없음: {dt_path}")
            sys.exit(1)
        method_filter = parse_dependency_tree(dt_path)
        print(f"  📋 dependency-map 메서드 필터:")
        for cls, methods in method_filter.items():
            print(f"     {cls}: {', '.join(methods)}")
        print()

    # 1. 클래스/메서드별 커버리지 파싱
    results = parse_class_coverage(xml_path, target_classes, method_filter)

    if not results:
        print(f"⚠️  타겟 클래스를 찾을 수 없습니다: {target_classes}")
        print("   XML 리포트의 클래스명을 확인하세요.")
        sys.exit(1)

    # 2. 커버리지 판정 출력
    all_pass = print_coverage_report(results, args.threshold)

    # 3. 미커버 라인 분석 (요청 시)
    if args.uncovered:
        print_uncovered_lines(results, report_dir, args.max_lines)
        print_uncovered_classification_slot(results)

    # 4. 미커버 3분류 검증 (C1) — 파일이 주어졌을 때만
    classification_ok = True
    if args.classification:
        cpath = Path(args.classification)
        if not cpath.exists():
            print(f"\n❌ 분류 파일 없음: {cpath}")
            classification_ok = False
        else:
            entries, errors = parse_classification(cpath)
            problems = validate_classification(results, entries, errors)
            print("\n  🧭 미커버 분류 검증 (C1)")
            print("  " + "─" * 66)
            if problems:
                for p in problems:
                    print(f"   ❌ {p}")
                classification_ok = False
            else:
                counts = {}
                for e in entries:
                    counts[e["category"]] = counts.get(e["category"], 0) + 1
                summary = ", ".join(f"{k} {v}건" for k, v in sorted(counts.items()))
                print(f"   ✅ 미커버 지점이 모두 분류되었습니다 ({summary or '분류 대상 없음'})")

    # exit code: 0=all pass, 1=some fail
    sys.exit(0 if (all_pass and classification_ok) else 1)


if __name__ == "__main__":
    main()
