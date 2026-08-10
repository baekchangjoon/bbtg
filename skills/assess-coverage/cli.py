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

def _counter(element, counter_type: str) -> tuple:
    """element에서 지정 counter의 (missed, covered) 반환. 없으면 (0, 0)."""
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
                    "method_filter": True,
                    "filtered_methods": [m["name"] for m in filtered],
                })
            else:
                entry.update({
                    "scope": "class",
                    "missed": cls_missed,
                    "covered": cls_covered,
                    "total": cls_missed + cls_covered,
                    "branch_missed": cls_br_missed,
                    "branch_covered": cls_br_covered,
                    "branch_total": cls_br_missed + cls_br_covered,
                    "methods": [m for m in all_methods if m["missed"] > 0],
                    "method_filter": False,
                })
            results.append(entry)

    return results


def _parse_all_methods(cls_element) -> list[dict]:
    """클래스 내 모든 메서드의 INSTRUCTION/BRANCH 커버리지 추출"""
    methods = []
    for method in cls_element.findall("method"):
        name = method.get("name")
        missed, covered = _counter(method, "INSTRUCTION")
        br_missed, br_covered = _counter(method, "BRANCH")
        if missed == 0 and covered == 0:
            continue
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

def _pct(covered: int, total: int) -> float:
    return covered / total * 100 if total > 0 else 0.0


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
        branch = (f"{r['branch_covered']}/{r['branch_total']}"
                  if r["branch_total"] else "-")
        br_txt = f"{br_pct:>5.1f}%" if r["branch_total"] else "     -"
        print(f"  {r['class']:<32} {instr:>13} {pct:>5.1f}%  {branch:>11} {br_txt}  {status}")
        if r.get("method_filter"):
            print(f"      ↳ 대상 메서드: {', '.join(r['filtered_methods'])}")
            cls_pct = _pct(r["class_covered"], r["class_total"])
            cls_br_pct = _pct(r["class_branch_covered"], r["class_branch_total"])
            cls_br = (f"{r['class_branch_covered']}/{r['class_branch_total']} "
                      f"({cls_br_pct:.1f}%)" if r["class_branch_total"] else "-")
            print(f"      ↳ 클래스 전체(참고): INSTRUCTION "
                  f"{r['class_covered']}/{r['class_total']} ({cls_pct:.1f}%), BRANCH {cls_br}")

    has_methods = any(r["methods"] for r in results)
    if has_methods:
        print(f"\n  Method Coverage (missed > 0)")
        print("  " + "─" * 66)
        for r in results:
            if r["methods"]:
                print(f"  {r['class']}:")
                for m in r["methods"]:
                    pct = _pct(m["covered"], m["total"])
                    br = (f"  BRANCH {m['branch_covered']}/{m['branch_total']} "
                          f"({_pct(m['branch_covered'], m['branch_total']):.1f}%)"
                          if m["branch_total"] else "")
                    print(f"    {m['name']:<30} {m['covered']:>4}/{m['total']:<5} "
                          f"{pct:>5.1f}%  (missed={m['missed']}){br}")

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

    # exit code: 0=all pass, 1=some fail
    sys.exit(0 if all_pass else 1)


if __name__ == "__main__":
    main()
