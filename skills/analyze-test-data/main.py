#!/usr/bin/env python3
"""
main.py — analyze-test-data entry point

Orchestrator that delegates to the appropriate analyzer based on file type:
  - .java files  -> analyze_entity.py
  - .xml  files  -> analyze_mybatis_mapper.py
  - directories  -> scans for both .java and .xml files
  - --controller -> reads dependency-tree artifact, finds related Mapper XMLs, analyzes them

Usage:
    python3 main.py --file <FILE>                      # single file (auto-detect type)
    python3 main.py --file <DIRECTORY> --scan           # scan directory for all relevant files
    python3 main.py --controller <CONTROLLER.java>      # auto-find Mapper XMLs from dependency-tree
    python3 main.py --file <FILE> --format json         # pass format through
"""
from __future__ import annotations


import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent
ENTITY_SCRIPT = SKILL_DIR / "analyze_entity.py"
MYBATIS_SCRIPT = SKILL_DIR / "analyze_mybatis_mapper.py"

# Default locations (can be overridden)
DEFAULT_ARTIFACT_DIR = ".bbtg/artifacts/dependency-tree"
DEFAULT_MAPPER_DIR = "src/main/resources/mapper"


def _build_cmd(script: Path, target: str, extra_args: list) -> list:
    """Build the subprocess command list."""
    return [sys.executable, str(script), target] + extra_args


def _run(cmd: list) -> subprocess.CompletedProcess:
    """Run a subprocess and return the result.
    Sets PYTHONPATH to include the skills directory for shared_lib access."""
    env = os.environ.copy()
    skills_dir = str(SKILL_DIR.parent)  # skills/
    env["PYTHONPATH"] = skills_dir + ":" + env.get("PYTHONPATH", "")
    return subprocess.run(cmd, capture_output=True, text=True, env=env)


def _detect_file_type(filepath: str) -> str:
    """Return 'java', 'xml', or 'unknown' based on extension."""
    ext = os.path.splitext(filepath)[1].lower()
    if ext == ".java":
        return "java"
    elif ext == ".xml":
        return "xml"
    return "unknown"


# ---------------------------------------------------------------------------
# --controller mode: dependency-tree → Mapper XML auto-discovery
# ---------------------------------------------------------------------------

def _parse_dependency_tree(artifact_path: str) -> dict:
    """Parse dependency-tree markdown artifact to extract Mapper info.

    Returns:
        {
            "mappers": [
                {"class": "B2CMapper", "method": "getCheckCoupon"},
                {"class": "IssueLedgerMapper", "method": "updateIssueLedgerEnableYn"},
            ],
            "tables": ["COUPON_LEDGER", "COUPON_ISSUE", "GIFT_NO_INFO"],
            "interceptor_mappers": [
                {"class": "OpenApiMapper", "method": "getOpenApiAuth"},
            ]
        }
    """
    with open(artifact_path, 'r', encoding='utf-8') as f:
        content = f.read()

    mappers = []
    interceptor_mappers = []
    repositories = []
    interceptor_repositories = []
    tables = set()

    # Extract [Mapper] lines: └── [Mapper] B2CMapper.getCheckCoupon
    mapper_pattern = re.compile(r'\[Mapper\]\s+(\w+)\.(\w+)')
    # Extract [Repository] lines: └── [Repository] UserRepository.findByUserId
    repo_pattern = re.compile(r'\[Repository\]\s+(\w+)\.(\w+)')
    # Extract [Table] lines: └── [Table] COUPON_LEDGER (col1, col2, ...)
    table_pattern = re.compile(r'\[Table\]\s+([A-Z][A-Z0-9_]*)')

    # Split into sections
    interceptor_section = ""
    dependency_section = ""

    interceptor_match = re.search(
        r'## 인터셉터/필터 DB 의존성.*?(?=##|\Z)', content, re.DOTALL
    )
    if interceptor_match:
        interceptor_section = interceptor_match.group(0)

    dep_match = re.search(r'## 의존성 트리.*?(?=## DB 테이블|\Z)', content, re.DOTALL)
    if dep_match:
        dependency_section = dep_match.group(0)

    # Parse dependency tree section
    for m in mapper_pattern.finditer(dependency_section):
        mappers.append({"class": m.group(1), "method": m.group(2)})
    for m in repo_pattern.finditer(dependency_section):
        repositories.append({"class": m.group(1), "method": m.group(2)})
    for m in table_pattern.finditer(dependency_section):
        tables.add(m.group(1))

    # Parse interceptor section
    for m in mapper_pattern.finditer(interceptor_section):
        interceptor_mappers.append({"class": m.group(1), "method": m.group(2)})
    for m in repo_pattern.finditer(interceptor_section):
        interceptor_repositories.append({"class": m.group(1), "method": m.group(2)})
    for m in table_pattern.finditer(interceptor_section):
        tables.add(m.group(1))

    return {
        "mappers": mappers,
        "tables": sorted(tables),
        "interceptor_mappers": interceptor_mappers,
        "repositories": repositories,
        "interceptor_repositories": interceptor_repositories,
    }


def _find_mapper_xml(mapper_class: str, mapper_dir: str) -> str:
    """Find the MyBatis XML file for a given Mapper class name.

    Searches by namespace matching in XML files.
    """
    mapper_dir_path = Path(mapper_dir)
    if not mapper_dir_path.exists():
        return ""

    for xml_file in mapper_dir_path.rglob("*.xml"):
        try:
            with open(xml_file, 'r', encoding='utf-8') as f:
                head = f.read(2000)  # Read enough to find namespace
            ns_match = re.search(r'namespace\s*=\s*["\']([^"\']+)["\']', head)
            if ns_match:
                ns = ns_match.group(1)
                if ns.endswith(f".{mapper_class}"):
                    return str(xml_file)
        except Exception:
            continue

    return ""


def _find_entity_from_repository(repo_class: str, src_root: str) -> str:
    """Find JPA Entity file from Repository class name.

    Strategy:
    1. Find the Repository .java file
    2. Extract the entity type from extends JpaRepository<Entity, ID>
    3. Find the Entity .java file
    """
    src_root_path = Path(src_root)
    if not src_root_path.exists():
        return ""

    # Find Repository file
    for java_file in src_root_path.rglob(f"{repo_class}.java"):
        try:
            content = java_file.read_text(encoding="utf-8")
        except Exception:
            continue

        # Check it's a Repository
        if not re.search(r'extends\s+(?:JpaRepository|CrudRepository|PagingAndSortingRepository)', content):
            continue

        # Extract entity type from generic: extends JpaRepository<UserEntity, Long>
        generic_match = re.search(
            r'extends\s+\w+Repository\s*<\s*(\w+)\s*,', content
        )
        if not generic_match:
            continue

        entity_name = generic_match.group(1)

        # Find entity file
        for entity_file in src_root_path.rglob(f"{entity_name}.java"):
            try:
                entity_content = entity_file.read_text(encoding="utf-8")
            except Exception:
                continue
            if "@Entity" in entity_content:
                return str(entity_file)

    return ""


def run_controller_mode(controller_file: str, project_root: str, extra_args: list, method_filter: str = None):
    """Auto-discover Mapper XMLs from dependency-tree artifact and analyze them.

    Steps:
    1. Read dependency-tree artifact for the controller
    2. Extract Mapper class names and methods
    3. Find corresponding XML files
    4. Run analyze_mybatis_mapper.py on each XML
    5. Combine results
    """
    controller_name = Path(controller_file).stem  # e.g. CouponEnablerAPICallController

    # Find dependency-tree artifact (method-specific or controller-wide)
    artifact_dir = os.path.join(project_root, DEFAULT_ARTIFACT_DIR)
    if method_filter:
        artifact_path = os.path.join(artifact_dir, f"{controller_name}_{method_filter}.md")
        if not os.path.exists(artifact_path):
            # Fallback to controller-wide artifact
            artifact_path = os.path.join(artifact_dir, f"{controller_name}.md")
    else:
        artifact_path = os.path.join(artifact_dir, f"{controller_name}.md")

    if not os.path.exists(artifact_path):
        print(f"[analyze-test-data] dependency-tree artifact not found: {artifact_path}",
              file=sys.stderr)
        print(f"[analyze-test-data] Run dependency-tree skill first:", file=sys.stderr)
        cmd_suffix = f" --method {method_filter}" if method_filter else ""
        print(f"  python3 skills/dependency-tree/main.py --file {controller_file}{cmd_suffix}",
              file=sys.stderr)
        sys.exit(1)

    # Parse artifact
    dep_info = _parse_dependency_tree(artifact_path)
    print(f"[analyze-test-data] Parsed dependency-tree for {controller_name}", file=sys.stderr)
    print(f"  Mappers: {[m['class'] + '.' + m['method'] for m in dep_info['mappers']]}",
          file=sys.stderr)
    print(f"  Repositories: {[r['class'] + '.' + r['method'] for r in dep_info['repositories']]}",
          file=sys.stderr)
    print(f"  Interceptor Mappers: {[m['class'] + '.' + m['method'] for m in dep_info['interceptor_mappers']]}",
          file=sys.stderr)
    print(f"  Interceptor Repositories: {[r['class'] + '.' + r['method'] for r in dep_info['interceptor_repositories']]}",
          file=sys.stderr)
    print(f"  Tables: {dep_info['tables']}", file=sys.stderr)

    # --- MyBatis Mapper XML analysis ---
    mapper_dir = os.path.join(project_root, DEFAULT_MAPPER_DIR)
    all_mappers = dep_info["mappers"] + dep_info["interceptor_mappers"]

    # Deduplicate by class name
    seen_classes = set()
    unique_xmls = []
    for mapper in all_mappers:
        cls = mapper["class"]
        if cls in seen_classes:
            continue
        seen_classes.add(cls)
        xml_path = _find_mapper_xml(cls, mapper_dir)
        if xml_path:
            unique_xmls.append({
                "class": cls,
                "xml_path": xml_path,
                "methods": [m["method"] for m in all_mappers if m["class"] == cls],
            })
            print(f"  Found XML: {cls} → {xml_path}", file=sys.stderr)
        else:
            print(f"  [WARN] XML not found for: {cls}", file=sys.stderr)

    if not unique_xmls:
        print("[analyze-test-data] No Mapper XML files found", file=sys.stderr)

    # Run analyze_mybatis_mapper.py on each XML
    all_outputs = []
    has_error = False

    for xml_info in unique_xmls:
        xml_path = xml_info["xml_path"]
        methods = xml_info["methods"]
        print(f"\n[analyze-test-data] Analyzing MyBatis {xml_info['class']} "
              f"(methods: {methods})", file=sys.stderr)

        cmd = _build_cmd(MYBATIS_SCRIPT, xml_path, ["--format", "json"] + extra_args)
        result = _run(cmd)

        if result.stderr:
            print(result.stderr, end="", file=sys.stderr)

        if result.returncode != 0:
            has_error = True
            continue

        if result.stdout.strip():
            try:
                parsed = json.loads(result.stdout)
                # Tag with source info
                if isinstance(parsed, dict):
                    parsed["_source_mapper"] = xml_info["class"]
                    parsed["_source_methods"] = methods
                    parsed["_source_xml"] = xml_path
                    parsed["_source_type"] = "mybatis"
                elif isinstance(parsed, list):
                    for item in parsed:
                        if isinstance(item, dict):
                            item["_source_mapper"] = xml_info["class"]
                            item["_source_methods"] = methods
                            item["_source_type"] = "mybatis"
                all_outputs.append(parsed)
            except json.JSONDecodeError:
                # Non-JSON output, include as-is
                all_outputs.append({"_raw_output": result.stdout, "_source_xml": xml_path})

    # --- JPA Repository → Entity analysis ---
    all_repositories = dep_info["repositories"] + dep_info["interceptor_repositories"]
    src_root = os.path.join(project_root, "src", "main", "java")
    entity_analyses = []

    seen_repos = set()
    for repo in all_repositories:
        cls = repo["class"]
        if cls in seen_repos:
            continue
        seen_repos.add(cls)

        entity_file = _find_entity_from_repository(cls, src_root)
        if entity_file:
            print(f"\n[analyze-test-data] Analyzing JPA Entity for {cls} → {entity_file}",
                  file=sys.stderr)

            cmd = _build_cmd(ENTITY_SCRIPT, entity_file, ["--format", "json"] + extra_args)
            result = _run(cmd)

            if result.stderr:
                print(result.stderr, end="", file=sys.stderr)

            if result.returncode != 0:
                has_error = True
                continue

            if result.stdout.strip():
                try:
                    parsed = json.loads(result.stdout)
                    if isinstance(parsed, dict):
                        parsed["_source_repository"] = cls
                        parsed["_source_entity"] = entity_file
                        parsed["_source_type"] = "jpa"
                    elif isinstance(parsed, list):
                        for item in parsed:
                            if isinstance(item, dict):
                                item["_source_repository"] = cls
                                item["_source_type"] = "jpa"
                    entity_analyses.append(parsed)
                except json.JSONDecodeError:
                    entity_analyses.append({"_raw_output": result.stdout, "_source_entity": entity_file})
        else:
            print(f"  [WARN] Entity not found for Repository: {cls}", file=sys.stderr)

    if not unique_xmls and not entity_analyses:
        print("[analyze-test-data] No Mapper XMLs or JPA Entities found", file=sys.stderr)
        sys.exit(1)

    # Combined output
    output = {
        "controller": controller_name,
        "dependency_tree_artifact": artifact_path,
        "tables_involved": dep_info["tables"],
        "mapper_analyses": all_outputs,
        "entity_analyses": entity_analyses,
        "mappers_analyzed": [x["class"] for x in unique_xmls],
        "repositories_analyzed": sorted(seen_repos),
        "methods_traced": {
            m["class"]: [mm["method"] for mm in all_mappers if mm["class"] == m["class"]]
            for m in all_mappers
        },
    }

    print(json.dumps(output, indent=2, ensure_ascii=False))

    if has_error:
        sys.exit(1)


def run_single_file(filepath: str, extra_args: list):
    """Delegate a single file to the appropriate analyzer."""
    ftype = _detect_file_type(filepath)
    if ftype == "java":
        script = ENTITY_SCRIPT
    elif ftype == "xml":
        script = MYBATIS_SCRIPT
    else:
        print(f"[analyze-test-data] Unsupported file type: {filepath}", file=sys.stderr)
        print(f"[analyze-test-data] Supported extensions: .java, .xml", file=sys.stderr)
        sys.exit(1)

    cmd = _build_cmd(script, filepath, extra_args)
    result = _run(cmd)

    if result.stdout:
        print(result.stdout, end="")
    if result.stderr:
        print(result.stderr, end="", file=sys.stderr)
    sys.exit(result.returncode)


def run_scan(directory: str, extra_args: list):
    """Scan a directory — delegate to both analyzers with --scan flag."""
    cmd = _build_cmd(ENTITY_SCRIPT, directory, ["--scan"] + extra_args)
    result = _run(cmd)

    if result.stdout:
        print(result.stdout, end="")
    if result.stderr:
        print(result.stderr, end="", file=sys.stderr)

    if not result.stdout.strip():
        cmd2 = _build_cmd(MYBATIS_SCRIPT, directory, ["--scan"] + extra_args)
        result2 = _run(cmd2)
        if result2.stdout:
            print(result2.stdout, end="")
        if result2.stderr:
            print(result2.stderr, end="", file=sys.stderr)
        sys.exit(result2.returncode)

    sys.exit(result.returncode)


def main():
    parser = argparse.ArgumentParser(
        description="Analyze test data dependencies from JPA Entity, MyBatis Mapper, or Controller.",
        epilog=(
            "Modes:\n"
            "  --file <FILE>          Single .java or .xml file analysis\n"
            "  --scan <DIR>           Scan directory for all relevant files\n"
            "  --controller <FILE>    Auto-discover Mapper XMLs from dependency-tree artifact\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--file",
        required=False,
        help="Path to a .java or .xml file, or a directory to scan.",
    )
    parser.add_argument(
        "--controller",
        required=False,
        help="Path to Controller .java file. Reads dependency-tree artifact to auto-discover Mapper XMLs.",
    )
    parser.add_argument(
        "--project-root",
        default=".",
        help="Project root directory (default: current directory).",
    )
    parser.add_argument(
        "--scan",
        nargs="?",
        const=True,
        default=None,
        help="Scan a directory for all relevant files. Optionally provide a directory path.",
    )
    parser.add_argument(
        "--method",
        required=False,
        help="Filter to a single handler method (used with --controller mode).",
    )
    parser.add_argument(
        "--format",
        choices=["json", "sql", "markdown"],
        default=None,
        help="Output format (default: markdown).",
    )

    args, remaining = parser.parse_known_args()

    # Build extra args to forward
    extra_args = list(remaining)
    if args.format:
        extra_args.extend(["--format", args.format])

    # --controller mode
    if args.controller:
        controller_path = os.path.abspath(args.controller)
        if not os.path.exists(controller_path):
            print(f"[analyze-test-data] Controller file not found: {controller_path}",
                  file=sys.stderr)
            sys.exit(1)
        project_root = os.path.abspath(args.project_root)
        run_controller_mode(controller_path, project_root, extra_args, method_filter=args.method)
        return

    # Determine the target path and mode
    scan_mode = args.scan is not None
    target = args.file

    # --scan can optionally carry the directory path
    if isinstance(args.scan, str):
        target = args.scan
        scan_mode = True

    if not target:
        if remaining and not remaining[0].startswith("-"):
            target = remaining.pop(0)
            extra_args = remaining
            if args.format:
                extra_args.extend(["--format", args.format])
        else:
            parser.print_help()
            sys.exit(1)

    # Resolve path
    target = os.path.abspath(target)

    if not os.path.exists(target):
        print(f"[analyze-test-data] Path not found: {target}", file=sys.stderr)
        sys.exit(1)

    # Directory or scan mode
    if os.path.isdir(target) or scan_mode:
        if os.path.isfile(target) and scan_mode:
            target = os.path.dirname(target)
        run_scan(target, extra_args)
    else:
        run_single_file(target, extra_args)


if __name__ == "__main__":
    main()
