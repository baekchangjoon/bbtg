#!/usr/bin/env python3
"""
cli.py — derive-test-data entry point

Orchestrator that delegates to the appropriate analyzer based on file type:
  - .java files  -> entity_inspector.py
  - .xml  files  -> mapper_inspector.py
  - directories  -> scans for both .java and .xml files
  - --controller -> reads dependency-map artifact, finds related Mapper XMLs, analyzes them

Usage:
    python3 cli.py --file <FILE>                      # single file (auto-detect type)
    python3 cli.py --file <DIRECTORY> --scan           # scan directory for all relevant files
    python3 cli.py --controller <CONTROLLER.java>      # auto-find Mapper XMLs from dependency-map
    python3 cli.py --file <FILE> --format json         # pass format through
"""
from __future__ import annotations


import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent
ENTITY_SCRIPT = SKILL_DIR / "entity_inspector.py"
MYBATIS_SCRIPT = SKILL_DIR / "mapper_inspector.py"

# ddl_parser 임포트 (selftest처럼 파일 경로로 로드되는 경우를 위해 skill 디렉토리를 path에 추가)
sys.path.insert(0, str(SKILL_DIR))
sys.path.insert(0, str(SKILL_DIR.parent))
from ddl_parser import discover_ddl_paths, load_ddl_files  # noqa: E402
from common_lib.entry_point import dbjob_file_stem, listener_file_stem, quartz_file_stem, scheduled_file_stem  # noqa: E402  (inspect-batch 와 같은 file_stem 단일 정의)
from common_lib.entry_point import EXECUTOR_SELECTOR_RE, QUARTZ_SCHED_SELECTOR_RE, find_batch_map  # noqa: E402  (4b 선택자 — 저장 file_stem 조회)
from common_lib import build_cli  # noqa: E402  (4d R-12·P-11: --layout / runtime.json 인식은 build_cli 하나)
from common_lib.entry_point import CRON_SELECTOR_ERROR, CRON_SELECTOR_RE  # noqa: E402  (4c 선택자 cron <main FQN>#<method>@<k>)

# Default locations (can be overridden)
DEFAULT_ARTIFACT_DIR = ".bbtg/artifacts/dependency-map"
DEFAULT_MAPPER_DIR = "src/main/resources/mapper"
OUTPUT_ARTIFACT_DIR = ".bbtg/artifacts/test-data"


def _layout_dirs(project_root: str, layout) -> tuple:
    """(매퍼 디렉터리 목록, 소스 루트 목록). 레이아웃이 없으면 지금 기본값 하나씩 — `<resource_root>/mapper`·`<source_root>` 는 모듈 루트 기준."""
    if layout is None:
        return [os.path.join(project_root, DEFAULT_MAPPER_DIR)], [os.path.join(project_root, "src", "main", "java")]
    mappers, sources = [], []
    for module in layout.modules:
        base = module.root(layout.root)
        mappers.extend(str(base / rr / "mapper") for rr in module.resource_roots)
        sources.extend(str(base / sr) for sr in module.source_roots)
    return mappers, sources


def _save_output_artifact(content: str, project_root: str, name: str, fmt: str = None):
    """분석 결과를 .bbtg/artifacts/test-data/ 하위에 저장한다."""
    ext = {"json": "json", "sql": "sql"}.get(fmt or "", "md")
    artifact_dir = Path(project_root) / OUTPUT_ARTIFACT_DIR
    artifact_dir.mkdir(parents=True, exist_ok=True)
    path = artifact_dir / f"{name}.{ext}"
    path.write_text(content, encoding="utf-8")
    print(f"\n[Artifact saved] {path}", file=sys.stderr)


def _resolve_ddl_paths(ddl_args, project_root: str) -> list:
    """--ddl-path 인자(파일/디렉토리)를 .sql 파일 목록으로 확장.
    미지정 시 project_root의 표준 위치(.bbtg/references/, db/, docker/init-db/)에서 자동 탐색."""
    if not ddl_args:
        return discover_ddl_paths(project_root)
    paths = []
    for raw in ddl_args:
        ap = os.path.abspath(raw)
        if os.path.isdir(ap):
            paths.extend(sorted(str(f) for f in Path(ap).glob("*.sql")))
        elif os.path.exists(ap):
            paths.append(ap)
        else:
            print(f"[derive-test-data] WARN: DDL path not found: {raw}", file=sys.stderr)
    return paths


def _build_cmd(script: Path, target: str, extra_args: list) -> list:
    """Build the subprocess command list."""
    return [sys.executable, str(script), target] + extra_args


def _run(cmd: list) -> subprocess.CompletedProcess:
    """Run a subprocess and return the result.
    Sets PYTHONPATH to include the skills directory for common_lib access."""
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
# --controller mode: dependency-map → Mapper XML auto-discovery
# ---------------------------------------------------------------------------

def _parse_dependency_tree(artifact_path: str) -> dict:
    """Parse dependency-map markdown artifact to extract Mapper info.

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

    # dependency-map은 DAO를 [Mapper]/[Repository]/[Dao] 라벨로 표기한다. 다만 DAO가
    # 컨트롤러/서비스에 **직접 주입**된 경우 트리에는 [DI]/[Call] 라벨로 찍힐 수 있다.
    # 두 스킬의 계약을 맞추기 위해(S1) 라벨과 클래스명 접미사를 모두 인식한다.
    # (인식 실패 시 JPA 프로젝트에서 DAO 0건 → exit 1로 파이프라인이 중단됐음)
    #
    # Extract [Mapper] lines: └── [Mapper] B2CMapper.getCheckCoupon
    mapper_patterns = [
        re.compile(r'\[Mapper\]\s+(\w+)\.(\w+)'),
        re.compile(r'\[(?:DI|Call)\]\s+(\w*Mapper)\.(\w+)'),
    ]
    # Extract [Repository] lines: └── [Repository] UserRepository.findByUserId
    repo_patterns = [
        re.compile(r'\[(?:Repository|Dao|DAO)\]\s+(\w+)\.(\w+)'),
        re.compile(r'\[(?:DI|Call)\]\s+(\w*(?:Repository|Dao|DAO))\.(\w+)'),
    ]
    # Extract [Table] lines: └── [Table] COUPON_LEDGER (col1, col2, ...)
    table_pattern = re.compile(r'\[Table\]\s+([A-Z][A-Z0-9_]*)')

    def _collect(patterns, section):
        found = []
        seen = set()
        for pat in patterns:
            for m in pat.finditer(section):
                key = (m.group(1), m.group(2))
                if key in seen:
                    continue
                seen.add(key)
                found.append({"class": m.group(1), "method": m.group(2)})
        return found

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
    mappers = _collect(mapper_patterns, dependency_section)
    repositories = _collect(repo_patterns, dependency_section)
    for m in table_pattern.finditer(dependency_section):
        tables.add(m.group(1))

    # Parse interceptor section
    interceptor_mappers = _collect(mapper_patterns, interceptor_section)
    interceptor_repositories = _collect(repo_patterns, interceptor_section)
    for m in table_pattern.finditer(interceptor_section):
        tables.add(m.group(1))

    # 라벨 오분류 보정: [Mapper] 라벨이지만 클래스명이 Repository/Dao인 경우 (반대도 동일)
    def _rebalance(mapper_list, repo_list):
        moved_to_repo = [x for x in mapper_list
                         if x["class"].endswith(("Repository", "Dao", "DAO"))]
        moved_to_mapper = [x for x in repo_list if x["class"].endswith("Mapper")]
        mapper_list = [x for x in mapper_list if x not in moved_to_repo] + moved_to_mapper
        repo_list = [x for x in repo_list if x not in moved_to_mapper] + moved_to_repo
        return mapper_list, repo_list

    mappers, repositories = _rebalance(mappers, repositories)
    interceptor_mappers, interceptor_repositories = _rebalance(
        interceptor_mappers, interceptor_repositories)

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


def ddl_only_table_entries(tables: list, covered: set, ddl_sources: list) -> list:
    """Mapper/Entity 로 해석되지 않은 테이블(배치 Reader/Writer 의 JdbcTemplate 등)을 DDL 만으로 채운다.

    tables: dependency-map 의 테이블명, covered: 이미 분석된 테이블명(대문자), ddl_sources: DDL 파일 경로.
    """
    if not ddl_sources:
        return []
    ddl_tables = load_ddl_files(ddl_sources)
    entries = []
    for tbl in tables:
        spec = ddl_tables.get(tbl.lower())
        if tbl.upper() in covered or spec is None:
            continue
        entries.append({
            "table_name": spec["name"],
            "_source_type": "ddl",
            "columns": [{"db_column": str(c["db_column"]).upper(), "db_type": c["db_type"],
                         "java_type": c.get("java_type", ""), "is_pk": c["is_pk"],
                         "is_nullable": c["is_nullable"], "type_source": "ddl"}
                        for c in spec["columns"].values()],
        })
    return entries


def run_controller_mode(controller_file: str, project_root: str, extra_args: list, method_filter: str = None,
                        save_artifact: bool = False, ddl_args: list = None, artifact_path: str = None,
                        extra_output: dict = None, layout=None):
    """Auto-discover Mapper XMLs from dependency-map artifact and analyze them.

    Steps:
    1. Read dependency-map artifact for the controller
    2. Extract Mapper class names and methods
    3. Find corresponding XML files
    4. Run mapper_inspector.py on each XML
    5. Combine results
    """
    # --dependency-map 로 산출물 경로가 직접 주어지면(배치 Job 등) 파일명 유도를 건너뛴다
    via_dependency_map = artifact_path is not None          # batch 경로 — HTTP 기본 경로와 코드 경로를 분리한다 (spec §3.1/G5)
    controller_name = Path(artifact_path).stem if artifact_path else Path(controller_file).stem

    # Find dependency-map artifact (method-specific or controller-wide)
    artifact_dir = os.path.join(project_root, DEFAULT_ARTIFACT_DIR)
    if artifact_path:
        pass
    elif method_filter:
        artifact_path = os.path.join(artifact_dir, f"{controller_name}_{method_filter}.md")
        if not os.path.exists(artifact_path):
            # Fallback to controller-wide artifact
            artifact_path = os.path.join(artifact_dir, f"{controller_name}.md")
    else:
        artifact_path = os.path.join(artifact_dir, f"{controller_name}.md")

    if not os.path.exists(artifact_path):
        print(f"[derive-test-data] dependency-map artifact not found: {artifact_path}",
              file=sys.stderr)
        print(f"[derive-test-data] Run dependency-map skill first:", file=sys.stderr)
        cmd_suffix = f" --method {method_filter}" if method_filter else ""
        print(f"  python3 skills/dependency-map/cli.py --file {controller_file}{cmd_suffix}",
              file=sys.stderr)
        sys.exit(1)

    # Parse artifact
    dep_info = _parse_dependency_tree(artifact_path)
    print(f"[derive-test-data] Parsed dependency-map for {controller_name}", file=sys.stderr)
    print(f"  Mappers: {[m['class'] + '.' + m['method'] for m in dep_info['mappers']]}",
          file=sys.stderr)
    print(f"  Repositories: {[r['class'] + '.' + r['method'] for r in dep_info['repositories']]}",
          file=sys.stderr)
    print(f"  Interceptor Mappers: {[m['class'] + '.' + m['method'] for m in dep_info['interceptor_mappers']]}",
          file=sys.stderr)
    print(f"  Interceptor Repositories: {[r['class'] + '.' + r['method'] for r in dep_info['interceptor_repositories']]}",
          file=sys.stderr)
    print(f"  Tables: {dep_info['tables']}", file=sys.stderr)

    # --- DDL 탐색: 있으면 MyBatis 추정 타입을 DDL 기준으로 교정 ---
    ddl_sources = _resolve_ddl_paths(ddl_args, project_root)
    if ddl_sources:
        print(f"  DDL sources: {ddl_sources}", file=sys.stderr)
    else:
        print("  DDL sources: (none) — 컬럼 타입/PK는 추정값(type_source: inferred)",
              file=sys.stderr)
    ddl_fwd_args = []
    for ddl_path in ddl_sources:
        ddl_fwd_args.extend(["--ddl-path", ddl_path])

    # --- MyBatis Mapper XML analysis ---
    mapper_dirs, src_roots = _layout_dirs(project_root, layout)
    all_mappers = dep_info["mappers"] + dep_info["interceptor_mappers"]

    # Deduplicate by class name
    seen_classes = set()
    unique_xmls = []
    for mapper in all_mappers:
        cls = mapper["class"]
        if cls in seen_classes:
            continue
        seen_classes.add(cls)
        xml_path = ""
        for mapper_dir in mapper_dirs:
            xml_path = _find_mapper_xml(cls, mapper_dir)
            if xml_path:
                break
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
        print("[derive-test-data] No Mapper XML files found", file=sys.stderr)

    # Run mapper_inspector.py on each XML
    all_outputs = []
    has_error = False

    for xml_info in unique_xmls:
        xml_path = xml_info["xml_path"]
        methods = xml_info["methods"]
        print(f"\n[derive-test-data] Analyzing MyBatis {xml_info['class']} "
              f"(methods: {methods})", file=sys.stderr)

        cmd = _build_cmd(MYBATIS_SCRIPT, xml_path,
                         ["--format", "json"] + ddl_fwd_args + extra_args)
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
    entity_analyses = []

    seen_repos = set()
    for repo in all_repositories:
        cls = repo["class"]
        if cls in seen_repos:
            continue
        seen_repos.add(cls)

        entity_file = ""
        for src_root in src_roots:
            entity_file = _find_entity_from_repository(cls, src_root)
            if entity_file:
                break
        if entity_file:
            print(f"\n[derive-test-data] Analyzing JPA Entity for {cls} → {entity_file}",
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

    # DAO가 0건이라고 해서 exit 1로 파이프라인을 끊지 않는다 (S1).
    # 라벨 계약 불일치·DAO 미사용 API 모두 정상적인 "분석 결과 없음"이므로,
    # 경고와 함께 유효한 JSON을 반환하고 종료 코드는 실제 실행 오류일 때만 1로 둔다.
    warnings = []
    if not unique_xmls and not entity_analyses:
        msg = ("No Mapper XMLs or JPA Entities resolved from the dependency-map artifact. "
               "DAO를 쓰지 않는 API이거나, dependency-map 산출물에 DAO 라인이 없습니다 "
               f"(parsed mappers={len(dep_info['mappers'])}, "
               f"repositories={len(dep_info['repositories'])}).")
        print(f"[derive-test-data] WARNING: {msg}", file=sys.stderr)
        warnings.append(msg)

    # DDL 전용 테이블 보강: dependency-map 에는 있으나 Mapper/Entity 로 해석되지 않은 테이블
    covered = set()
    for out in all_outputs + entity_analyses:
        for it in (out if isinstance(out, list) else [out]):
            if isinstance(it, dict) and it.get("table_name"):
                covered.add(str(it["table_name"]).upper())
    if via_dependency_map:                                   # DDL 전용 테이블 보강은 batch(--dependency-map) 경로에서만
        all_outputs.extend(ddl_only_table_entries(dep_info["tables"], covered, ddl_sources))

    # Combined output
    output = {
        "controller": controller_name,
        "dependency_tree_artifact": artifact_path,
        "warnings": warnings,
        "ddl_sources": ddl_sources,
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

    if layout is not None:                                   # 4d: 레이아웃을 쓴 경우에만 근거를 남긴다 (없으면 출력 바이트 불변)
        output["layout"] = {"modules": [m.path for m in layout.modules], "source_roots": src_roots, "mapper_dirs": mapper_dirs}
    if extra_output:
        output.update(extra_output)
    output_json = json.dumps(output, indent=2, ensure_ascii=False)
    print(output_json)

    if save_artifact:
        name = f"{controller_name}_{method_filter}" if method_filter else controller_name
        _save_output_artifact(output_json, project_root, name, "json")

    if has_error:
        sys.exit(1)


def run_single_file(filepath: str, extra_args: list, save_artifact: bool = False,
                    project_root: str = ".", fmt: str = None, ddl_args: list = None):
    """Delegate a single file to the appropriate analyzer."""
    ftype = _detect_file_type(filepath)
    if ftype == "java":
        script = ENTITY_SCRIPT
    elif ftype == "xml":
        script = MYBATIS_SCRIPT
        if ddl_args:
            fwd = []
            for ddl_path in _resolve_ddl_paths(ddl_args, project_root):
                fwd.extend(["--ddl-path", ddl_path])
            extra_args = fwd + extra_args
    else:
        print(f"[derive-test-data] Unsupported file type: {filepath}", file=sys.stderr)
        print(f"[derive-test-data] Supported extensions: .java, .xml", file=sys.stderr)
        sys.exit(1)

    cmd = _build_cmd(script, filepath, extra_args)
    result = _run(cmd)

    if result.stdout:
        print(result.stdout, end="")
    if result.stderr:
        print(result.stderr, end="", file=sys.stderr)
    if save_artifact and result.returncode == 0 and result.stdout.strip():
        _save_output_artifact(result.stdout, project_root, Path(filepath).stem, fmt)
    sys.exit(result.returncode)


def run_scan(directory: str, extra_args: list, save_artifact: bool = False,
             project_root: str = ".", fmt: str = None):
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
        if save_artifact and result2.returncode == 0 and result2.stdout.strip():
            _save_output_artifact(result2.stdout, project_root, f"{Path(directory).name}_scan", fmt)
        sys.exit(result2.returncode)

    if save_artifact:
        _save_output_artifact(result.stdout, project_root, f"{Path(directory).name}_scan", fmt)
    sys.exit(result.returncode)


_ENTRY_ARG_RE = re.compile(r"^(batch|runner|scheduled|resident|quartz|listener|dbjob|executor|cron)\s+(\S+)$")
_ENTRY_FORMS = ('"batch <jobName>" | "runner <ClassName>" | "scheduled <FQN#method>" | "quartz <group.name>" | "quartz <SCHED_NAME>/<group>.<name>" | '
                '"listener <FQN#method>" | "dbjob <lib>:<id>" | "executor <FQN>#<method>@<k>" | "cron <main FQN>#<method>@<k>"')
_INSPECT_FLAG = {"cron": "cron-main"}      # 선택자 kind → inspect-batch 옵션 (그 밖은 같은 이름)


def parse_entry_arg(entry: str) -> tuple:
    """--entry "<kind> <name>" → (kind, name). scheduled 는 FQN#method, quartz 는 group.name 형식을 검증한다."""
    m = _ENTRY_ARG_RE.match((entry or "").strip())
    if not m:
        raise ValueError("--entry 형식: " + _ENTRY_FORMS)
    kind, name = m.group(1), m.group(2)
    if kind in ("scheduled", "resident", "listener") and not re.match(r"^[\w.$]+#\w+$", name):
        raise ValueError('--entry 형식: "%s <FQN#method>" (예: %s com.example.SettleScheduler#settleDaily)' % (kind, kind))
    if kind == "dbjob" and not re.match(r"^[a-z0-9_]+:[\w.:-]+$", name):
        raise ValueError('--entry 형식: "dbjob <lib>:<id>" (예: dbjob jobrunr:settle-daily)')
    if kind == "quartz" and not (re.match(r"^[\w-]+\.[\w.-]+$", name) or QUARTZ_SCHED_SELECTOR_RE.match(name)):
        raise ValueError('--entry 형식: "quartz <group.name>" | "quartz <SCHED_NAME>/<group>.<name>" (예: quartz settle.nightly, quartz schedA/report.dailyReport)')
    if kind == "executor" and not EXECUTOR_SELECTOR_RE.match(name):
        raise ValueError('--entry 형식: "executor <FQN>#<method>@<k>" (예: executor com.example.jx.Main#main@3)')
    if kind == "cron" and not CRON_SELECTOR_RE.match(name):
        raise ValueError(CRON_SELECTOR_ERROR)
    return kind, name


def _stored_selector(kind: str, name: str) -> bool:
    """4b 선택자(executor·SCHED 접두 quartz)·4c cron 은 파일 이름을 유도하지 않고 batch-map 저장값을 읽는다 (spec §11.1)."""
    return kind in ("executor", "cron") or (kind == "quartz" and "/" in name)


def entry_stem(kind: str, name: str, project_root: str) -> str:
    """산출물 file_stem. 4b 선택자는 `.bbtg/artifacts/batch-map` 의 저장 file_stem, 그 밖은 inspect-batch 와 같은 유도 규칙."""
    if not _stored_selector(kind, name):
        return entry_artifact_stem(kind, name)
    found = find_batch_map(Path(project_root) / ".bbtg" / "artifacts" / "batch-map", name)
    stem = (found[1].get("file_stem") or found[0].stem) if found else None
    if not stem:
        raise ValueError("batch-map 을 찾을 수 없습니다: %s %s (먼저 inspect-batch --%s \"%s\" 를 실행하세요 — 파일 이름은 batch-map 의 file_stem 을 씁니다)"
                         % (kind, name, _INSPECT_FLAG.get(kind, kind), name))
    return stem


def entry_artifact_stem(kind: str, name: str) -> str:
    """inspect-batch 가 저장하는 file_stem 규칙으로 dependency-map 산출물 파일명을 유도한다 (scheduled/quartz)."""
    if kind in ("scheduled", "resident"):
        cls, method = name.rsplit("#", 1)
        return scheduled_file_stem(cls, method)
    if kind == "listener":
        cls, method = name.rsplit("#", 1)
        return listener_file_stem(cls, method)
    if kind == "quartz":
        group, job = name.split(".", 1)
        return quartz_file_stem(group, job)
    if kind == "dbjob":
        lib, job_id = name.split(":", 1)
        return dbjob_file_stem(lib, job_id)
    return re.sub(r"[^A-Za-z0-9_.-]", "_", name)


def resident_observe_guidance(entry: str, project_root: str) -> dict:
    """상주형(F6a) 관측 대상 테이블의 기준 데이터 규칙 (spec §5.2): 기동 직전 기준값과 비교하므로 setup 은 대상 조건을 만족하지 않는 상태로 둔다."""
    kind, name = parse_entry_arg(entry)
    stem = entry_stem(kind, name, project_root)
    path = Path(project_root) / ".bbtg" / "artifacts" / "batch-map" / (stem + ".json")
    target = {}
    if path.is_file():
        try:
            target = (json.loads(path.read_text(encoding="utf-8")).get("observe") or {}).get("target") or {}
        except (OSError, ValueError):
            target = {}
    if target.get("kind") == "db_write" and "update" in (target.get("access") or ""):
        cond = ("'%s' 를 만족하지 않게" % target["predicate"]) if target.get("predicate") else "갱신 후 상태가 아닌 값으로"
        rule = "%s 에 갱신 대상 행을 setup 으로 넣되 %s 둔다 (효과 = 갱신된 행 수 증가)" % (target.get("table"), cond)
    elif target.get("kind") == "db_write":
        rule = "%s 는 비워 두거나 기준 행만 둔다 (효과 = INSERT 행 수 증가, 기동 직전 기준값과 비교)" % target.get("table")
    else:
        rule = "WireMock /t/<tid>/ 스텁만 등록한다 (효과 = 요청 수 증가)"
    return {"entry": name, "batch_map": str(path), "target": target, "rule": rule}


def listener_correlation_guidance(entry: str, project_root: str) -> dict:
    """listener·dbjob 진입점의 상관 필드 값 규칙 (spec §2.4, REQ-251b / REQ-366b).

    batch-map(.bbtg/artifacts/batch-map/<file_stem>.json)의 correlation 을 읽어 setup/페이로드 값 규칙을 만든다.
    문자열 상관 필드는 "${TID}-<n>", 숫자 필드는 ListenerEnv.numericId(tid, n) 로 만든다.
    """
    kind, name = parse_entry_arg(entry)
    if kind not in ("listener", "dbjob"):
        return {}
    stem = entry_artifact_stem(kind, name)
    path = Path(project_root) / ".bbtg" / "artifacts" / "batch-map" / (stem + ".json")
    guidance = {"entry": name, "batch_map": str(path), "value_pattern": "${TID}-<n>",
                "example": "${TID}-1", "numeric_function": "ListenerEnv.numericId(tid, n)"}
    corr = {}
    if path.is_file():
        try:
            corr = json.loads(path.read_text(encoding="utf-8")).get("correlation") or {}
        except (ValueError, OSError):
            corr = {}
    else:
        guidance["warning"] = "batch-map 없음 — inspect-batch --%s %s 를 먼저 실행하세요 (상관 필드를 알 수 없음)" % (kind, name)
    mode = corr.get("mode")
    guidance["mode"] = mode
    if mode == "payload_field":
        field = corr.get("field")
        numeric = field in (corr.get("numeric_fields") or [])
        guidance.update({"field": field, "column": corr.get("column"), "numeric": numeric})
        if numeric:
            guidance["instruction"] = ("상관 필드 %s 는 숫자형 — 값은 ListenerEnv.numericId(tid, n) 으로 만든다 "
                                       "(setup SQL·페이로드 모두 같은 n 사용)" % field)
        else:
            guidance["instruction"] = ('상관 필드 %s 값은 "${TID}-<n>" (예: "${TID}-1") — setup SQL·페이로드·teardown 의 tid 범위 DELETE 가 같은 값을 쓴다'
                                       % field)
    elif mode == "instance_id":
        guidance.update({"field": corr.get("field"), "column": corr.get("column")})
        guidance["instruction"] = ('상관은 taskInstance id(= tid) — 인스턴스 이름은 "<tid>-<n>" (예: "${TID}-1") 으로 만들고, '
                                   'setup SQL·insertOneTime 인스턴스·teardown 의 tid 범위 DELETE 가 같은 값을 쓴다')
    elif mode == "none":
        guidance["instruction"] = "상관 필드 없음(집계형) — 격리 모드(isolated_instance|serialized)의 데이터 규칙을 따른다 (tid 값 생성 불필요)"
    elif mode in ("header", "key"):
        guidance["instruction"] = "상관은 %s 로 전달 — 페이로드 값은 임의, bbtg-tid 로 구분" % mode
    return guidance


CRON_FALLBACK_NOTE = "dependency-map 산출물 없음 — batch-map parallel_safety.tables 로 [Table] 노드를 만들었다 (cron_main: 직접 JDBC 라 호출 트리 정보가 적다)"


def cron_fallback_dependency_map(entry: str, project_root: str, out_dir) -> str:
    """4c cron 선택자: dependency-map 산출물이 없으면 batch-map 의 parallel_safety.tables(대상 엔트리 것만, 동거 제외)로
    dependency-map 형식의 [Table] 노드 문서를 out_dir/<file_stem>.md 로 만든다. batch-map 이 없으면 ValueError(inspect-batch 안내)."""
    kind, name = parse_entry_arg(entry)
    stem = entry_stem(kind, name, project_root)
    bm_path = Path(project_root) / ".bbtg" / "artifacts" / "batch-map" / (stem + ".json")
    try:
        bm = json.loads(bm_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ValueError("batch-map 을 읽을 수 없습니다: %s (먼저 inspect-batch --cron-main \"%s\" 를 실행하세요)" % (bm_path, name))
    tabs = [t for t in (bm.get("parallel_safety") or {}).get("tables") or [] if t.get("name")]
    if not tabs:
        raise ValueError("dependency-map 산출물이 없고 batch-map %s 에 parallel_safety.tables 도 없습니다 — "
                         "dependency-map 을 먼저 실행하거나(--entry-kind scheduled|batch --batch-map %s) inspect-batch --cron-main \"%s\" 를 다시 실행하세요"
                         % (bm_path, bm_path, name))
    lines = ["# %s Dependency Tree" % name, "", "## 의존성 트리", "", "**[CronMain] 접근 테이블 (batch-map parallel_safety)**", "", "```", "[CronMain] %s" % name]
    for i, t in enumerate(tabs):
        lines.append("%s [Table] %s  # %s" % ("└──" if i == len(tabs) - 1 else "├──", str(t["name"]).upper(), (t.get("access") or "").upper()))
    lines += ["```", ""]
    path = Path(out_dir) / (stem + ".md")
    path.write_text("\n".join(lines), encoding="utf-8")
    return str(path)


def resolve_entry_artifact(entry: str, project_root: str) -> str:
    """--entry 로부터 `{project-root}/.bbtg/artifacts/dependency-map/<stem>.md` 경로를 찾는다. 없으면 ValueError."""
    kind, name = parse_entry_arg(entry)
    path = Path(project_root) / ".bbtg" / "artifacts" / "dependency-map" / (entry_stem(kind, name, project_root) + ".md")
    if not path.is_file():
        raise ValueError("dependency-map 산출물을 찾을 수 없습니다: %s (--dependency-map 으로 직접 지정하거나 "
                         "먼저 dependency-map 을 실행하세요)" % path)
    return str(path)


def main():
    parser = argparse.ArgumentParser(
        description="Analyze test data dependencies from JPA Entity, MyBatis Mapper, or Controller.",
        epilog=(
            "Modes:\n"
            "  --file <FILE>          Single .java or .xml file analysis\n"
            "  --scan <DIR>           Scan directory for all relevant files\n"
            "  --controller <FILE>    Auto-discover Mapper XMLs from dependency-map artifact\n"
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
        help="Path to Controller .java file. Reads dependency-map artifact to auto-discover Mapper XMLs.",
    )
    parser.add_argument(
        "--dependency-map",
        required=False,
        help="dependency-map 산출물(.md) 경로를 직접 지정 (배치 Job 등 Controller 파일명으로 유도할 수 없는 경우).",
    )
    parser.add_argument(
        "--entry",
        required=False,
        help='배치/스케줄 진입점 (예: "scheduled com.example.SettleScheduler#settleDaily", "quartz settle.nightly", '
             '"batch settlementJob", "runner PurgeRunner", "executor com.example.jx.Main#main@3", "quartz schedA/report.dailyReport", "cron com.example.cu.ReportMain#settle@2"). --dependency-map 미지정 시 '
             '{project-root}/.bbtg/artifacts/dependency-map/ 에서 산출물을 찾는다.',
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
    parser.add_argument(
        "--ddl-path",
        action="append",
        default=None,
        help="DDL(.sql) 파일 또는 디렉토리 경로 (반복 지정 가능). "
             "미지정 시 project-root의 .bbtg/references/, db/, docker/init-db/에서 자동 탐색.",
    )
    build_cli.add_layout_arg(parser)
    parser.add_argument(
        "--save-artifact",
        action="store_true",
        help="분석 결과를 {project-root}/.bbtg/artifacts/test-data/ 하위에 파일로 저장.",
    )

    args, remaining = parser.parse_known_args()

    # Build extra args to forward
    extra_args = list(remaining)
    if args.format:
        extra_args.extend(["--format", args.format])

    try:
        layout = build_cli.layout_from_args(os.path.abspath(args.project_root), args)
    except ValueError as exc:
        parser.error(str(exc))
    entry_extra = None
    cron_fallback = False
    if args.entry:
        try:
            entry_kind_name = parse_entry_arg(args.entry)
            if entry_kind_name[0] in ("listener", "dbjob"):
                entry_extra = {"%s_correlation" % entry_kind_name[0]: listener_correlation_guidance(args.entry, os.path.abspath(args.project_root))}
            if entry_kind_name[0] in ("resident", "executor") or _stored_selector(*entry_kind_name):    # 4b: 상주형 관측 대상 규칙 (4c cron 포함)
                entry_extra = {"resident_observe": resident_observe_guidance(args.entry, os.path.abspath(args.project_root))}
            if not args.dependency_map:
                try:
                    args.dependency_map = resolve_entry_artifact(args.entry, os.path.abspath(args.project_root))
                except ValueError:
                    if entry_kind_name[0] != "cron":
                        raise
                    cron_fallback = True            # 4c: batch-map 테이블로 대신한다 (아래 임시 문서)
        except ValueError as exc:
            parser.error(str(exc))

    if cron_fallback:
        with tempfile.TemporaryDirectory() as tmp_dir:
            try:
                fallback_path = cron_fallback_dependency_map(args.entry, os.path.abspath(args.project_root), tmp_dir)
            except ValueError as exc:
                parser.error(str(exc))
            print("[derive-test-data] " + CRON_FALLBACK_NOTE, file=sys.stderr)
            run_controller_mode(controller_file="", project_root=os.path.abspath(args.project_root),
                                extra_args=extra_args, save_artifact=args.save_artifact, ddl_args=args.ddl_path,
                                artifact_path=fallback_path, extra_output=dict(entry_extra or {}, dependency_map_fallback=CRON_FALLBACK_NOTE), layout=layout)
        return

    # --dependency-map mode (배치 등: 산출물 경로 직접 지정)
    if args.dependency_map:
        dep_map_path = os.path.abspath(args.dependency_map)
        run_controller_mode(controller_file="", project_root=os.path.abspath(args.project_root),
                            extra_args=extra_args, save_artifact=args.save_artifact,
                            ddl_args=args.ddl_path, artifact_path=dep_map_path, extra_output=entry_extra, layout=layout)
        return

    # --controller mode
    if args.controller:
        controller_path = os.path.abspath(args.controller)
        if not os.path.exists(controller_path):
            print(f"[derive-test-data] Controller file not found: {controller_path}",
                  file=sys.stderr)
            sys.exit(1)
        project_root = os.path.abspath(args.project_root)
        run_controller_mode(controller_path, project_root, extra_args, method_filter=args.method,
                            save_artifact=args.save_artifact, ddl_args=args.ddl_path, layout=layout)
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
        print(f"[derive-test-data] Path not found: {target}", file=sys.stderr)
        sys.exit(1)

    # Directory or scan mode
    project_root = os.path.abspath(args.project_root)
    if os.path.isdir(target) or scan_mode:
        if os.path.isfile(target) and scan_mode:
            target = os.path.dirname(target)
        run_scan(target, extra_args, save_artifact=args.save_artifact,
                 project_root=project_root, fmt=args.format)
    else:
        run_single_file(target, extra_args, save_artifact=args.save_artifact,
                        project_root=project_root, fmt=args.format, ddl_args=args.ddl_path)


if __name__ == "__main__":
    main()
