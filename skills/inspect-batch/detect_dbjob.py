#!/usr/bin/env python3
"""DB 저장 잡(JobRunr recurring / db-scheduler task) 진입점 정적 탐지 — 1부 (spec §4.3·§6.1, REQ-306·307·311~316·399·400).

탐지·버전 결정·설정 해석·데이터 인코딩·`--list` 행까지만 맡는다. 격리 모드·트리거 경로/모드·동거·재기동 판정은
`dbjob_judge.py`(Task 7)가 채운다 — 이 파일이 같은 디렉터리의 `dbjob_judge.judge(entry, ctx)` 를 발견하면 호출한다.

버전별 사실(테이블·프로퍼티 키·상태 값·trigger.kind 리터럴)은 어댑터(`common_lib/dbjob_adapters/`)에만 있다.
이 파일의 판정 흐름에는 그런 리터럴을 쓰지 않는다(격리 lint, REQ-303). 분기는 어댑터가 돌려주는 값으로만 한다.
"""
from __future__ import annotations

import dataclasses
import importlib.util
import json
import os
import re
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common_lib import entry_point  # noqa: E402
from common_lib.dbjob_adapters import base, registry  # noqa: E402

LAST_WARNINGS: list = []

STARTUP_REL = Path(".bbtg") / "artifacts" / "test-env" / "dbjob-startup.json"
STARTUP_REQUIRED = ("startup_seconds", "recommended_allowance_seconds", "grant_ok", "tables_ok", "injection_ok", "injection_json_ok",
                    "injection_loader_ok", "injection_override_ok", "loader_path", "launcher_class", "libs")

_JDK_TYPES = {
    "java.lang": ("String", "Integer", "Long", "Short", "Byte", "Double", "Float", "Boolean", "Character", "Void", "Number", "Object"),
    "java.math": ("BigDecimal", "BigInteger"),
    "java.util": ("UUID", "Map", "List", "Set", "Collection", "HashMap", "LinkedHashMap", "TreeMap", "ArrayList", "LinkedList", "HashSet",
                  "LinkedHashSet", "TreeSet", "Date"),
    "java.time": ("Instant", "LocalDate", "LocalDateTime", "LocalTime", "OffsetDateTime", "ZonedDateTime", "Duration", "Period"),
}
_JDK_FQN = {simple: pkg + "." + simple for pkg, names in _JDK_TYPES.items() for simple in names}
_CALL = re.compile(r"^(?:return\s+)?([A-Za-z_]\w*)\s*\.\s*([A-Za-z_]\w*)\s*\(")


# ─── 빌드 파일: 버전·Boot 메이저 ────────────────────────────────────────────────

def _strip_xml_comments(text: str) -> str:
    return re.sub(r"<!--.*?-->", "", text or "", flags=re.S)


def _resolve_pom_value(value: str, text: str, depth: int = 0):
    """`${prop}` → `<properties>` 의 값(재귀 3단계). 못 찾으면 None."""
    value = (value or "").strip()
    m = re.fullmatch(r"\$\{([^}]+)\}", value)
    if not m:
        return value or None
    if depth > 3:
        return None
    prop = re.search(r"<%s>\s*([^<]+?)\s*</%s>" % (re.escape(m.group(1)), re.escape(m.group(1))), text)
    return _resolve_pom_value(prop.group(1), text, depth + 1) if prop else None


def _xml_tag(block: str, tag: str):
    m = re.search(r"<%s>\s*([^<]*?)\s*</%s>" % (tag, tag), block)
    return m.group(1) if m else None


def _pom_version(text: str, group: str, artifact: str):
    for block in re.findall(r"<dependency>(.*?)</dependency>", text, re.S):
        if _xml_tag(block, "groupId") == group and _xml_tag(block, "artifactId") == artifact and _xml_tag(block, "version"):
            resolved = _resolve_pom_value(_xml_tag(block, "version"), text)
            if resolved:
                return resolved
    return None


def _pom_bom_version(text: str, groups: set):
    """`<dependencyManagement>` 의 `<scope>import</scope>` BOM(같은 groupId, artifactId 가 bom 으로 끝남)의 버전."""
    for block in re.findall(r"<dependency>(.*?)</dependency>", text, re.S):
        if _xml_tag(block, "scope") == "import" and _xml_tag(block, "groupId") in groups and (_xml_tag(block, "artifactId") or "").endswith("bom"):
            resolved = _resolve_pom_value(_xml_tag(block, "version"), text)
            if resolved:
                return resolved
    return None


def _gradle_var(name: str, text: str, root):
    m = re.search(r"""(?m)^\s*(?:def\s+|val\s+|ext\.|set\(["']?)?%s["']?\s*[=,]\s*["']([^"']+)["']""" % re.escape(name), text)
    if m:
        return m.group(1)
    props = Path(root) / "gradle.properties" if root else None
    if props and props.exists():
        pm = re.search(r"(?m)^\s*%s\s*=\s*(\S+)" % re.escape(name), props.read_text(encoding="utf-8", errors="replace"))
        if pm:
            return pm.group(1)
    return None


def _gradle_version(text: str, root, group: str, artifact: str):
    coord = re.search(r"""["']%s:%s:([^"'\s:@]+)""" % (re.escape(group), re.escape(artifact)), text)
    if coord:
        version = coord.group(1)
        ref = re.fullmatch(r"\$\{?(\w+)\}?", version)
        return (_gradle_var(ref.group(1), text, root) if ref else version)
    mapped = re.search(r"""group\s*[:=]\s*["']%s["']\s*,\s*name\s*[:=]\s*["']%s["']\s*,\s*version\s*[:=]\s*["']([^"']+)["']""" % (re.escape(group), re.escape(artifact)), text)
    return mapped.group(1) if mapped else None


def _catalog_version(root, group: str, artifact: str):
    path = Path(root) / "gradle" / "libs.versions.toml" if root else None
    if not path or not path.exists():
        return None
    text = path.read_text(encoding="utf-8", errors="replace")
    vsec = re.search(r"\[versions\](.*?)(?=^\[|\Z)", text, re.S | re.M)
    versions = dict(re.findall(r"""(?m)^\s*([\w.\-]+)\s*=\s*["']([^"']+)["']""", vsec.group(1) if vsec else ""))
    libs = re.search(r"\[libraries\](.*?)(?=^\[|\Z)", text, re.S | re.M)
    for line in (libs.group(1) if libs else "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        short = re.search(r"""=\s*["']%s:%s:([^"']+)["']""" % (re.escape(group), re.escape(artifact)), line)
        if short:
            return short.group(1)
        module = re.search(r"""module\s*=\s*["']%s:%s["']""" % (re.escape(group), re.escape(artifact)), line) or \
            (re.search(r"""group\s*=\s*["']%s["']""" % re.escape(group), line) and re.search(r"""name\s*=\s*["']%s["']""" % re.escape(artifact), line))
        if not module:
            continue
        ref = re.search(r"""version\.ref\s*=\s*["']([^"']+)["']""", line)
        if ref:
            return versions.get(ref.group(1))
        lit = re.search(r"""version\s*=\s*["']([^"']+)["']""", line)
        if lit:
            return lit.group(1)
    return None


def build_version(build_text, root, artifacts):
    """빌드 파일에서 `artifacts`(`group:artifact` 좌표들)의 버전을 찾는다. pom(직접 값·`${프로퍼티}`·BOM import),
    gradle 좌표 문자열, `gradle/libs.versions.toml` 카탈로그 순. 못 찾으면 None."""
    text = _strip_xml_comments(build_text or "")
    for coord in artifacts or ():
        group, _sep, artifact = coord.partition(":")
        found = _pom_version(text, group, artifact) or _gradle_version(text, root, group, artifact) or _catalog_version(root, group, artifact)
        if found:
            return found
    return _pom_bom_version(text, {c.partition(":")[0] for c in artifacts or ()})


def boot_major(build_text):
    """Spring Boot 메이저 버전(int). 부모 pom·gradle 플러그인·BOM 에서 찾고, 못 찾으면 None."""
    text = _strip_xml_comments(build_text or "")
    candidates = [
        re.search(r"spring-boot-starter-parent</artifactId>\s*<version>([^<]+)", text),
        re.search(r"spring-boot-dependencies</artifactId>\s*<version>([^<]+)", text),
        re.search(r"""['"]org\.springframework\.boot['"]\)?\s*version\s*['"]([^'"]+)['"]""", text),
        re.search(r"spring-boot-gradle-plugin:([\w.\-]+)", text),
    ]
    for m in candidates:
        if not m:
            continue
        value = _resolve_pom_value(m.group(1), text)
        major = re.match(r"(\d+)", value or "")
        if major:
            return int(major.group(1))
    return None


# ─── dbjob-startup.json ───────────────────────────────────────────────────────

def load_startup(root):
    """프로브 산출물. 없으면 None(경고 없음). 손상·필수 필드 누락이면 경고(LAST_WARNINGS) + None — 프로브 없음과 같이 판정한다(REQ-399a)."""
    path = Path(root) / STARTUP_REL
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        LAST_WARNINGS.append("dbjob-startup.json 읽기 실패(%s) — `run-dbjob-tests --probe-startup` 재실행 필요" % exc)
        return None
    missing = [k for k in STARTUP_REQUIRED if not isinstance(data, dict) or k not in data]
    if missing or not isinstance(data.get("libs"), dict):
        LAST_WARNINGS.append("dbjob-startup.json 손상(필수 필드 누락: %s) — `run-dbjob-tests --probe-startup` 재실행 필요" % ", ".join(missing or ["libs"]))
        return None
    if data.get("probe_fatal"):
        LAST_WARNINGS.append("dbjob-startup.json 은 치명 실패 기록(failed_step=%s) — 프로브 없음으로 판정합니다. `run-dbjob-tests --probe-startup` 재실행 필요"
                             % data.get("failed_step"))
        return None
    return data


# ─── 시작 메서드 해석 ──────────────────────────────────────────────────────────

def _find_type_of(ident: str, masked: str):
    """식별자(필드·파라미터)의 선언 타입 단순/한정 이름. 못 찾으면 None."""
    m = re.search(r"\b([A-Z][\w.]*)(?:<[^>;{}()]*>)?\s+%s\b\s*[;=,)]" % re.escape(ident), masked)
    return m.group(1) if m else None


def _lookup_class(type_name: str, classes: list, package: str, src: str):
    simple = type_name.split(".")[-1]
    found = [c for c in classes if c.fqn == type_name] if "." in type_name else []
    found = found or [c for c in classes if c.name == simple]
    if len(found) > 1:
        imported = [c for c in found if re.search(r"\bimport\s+%s\s*;" % re.escape(c.fqn), src)]
        same_pkg = [c for c in found if c.package == package]
        found = imported or same_pkg or found
    return found[0].fqn if found else None


def _single_call(body: str, params: list):
    """람다 본문이 정확히 `receiver.method(...)` 호출 하나면 (receiver, method). 아니면 None."""
    text = (body or "").strip()
    while text.endswith(";"):
        text = text[:-1].rstrip()
    if not text:
        return None
    masked = base.mask_java(text)
    if ";" in masked:
        return None
    m = _CALL.match(text)
    if not m or m.group(1) in params:
        return None
    close = base.match_close(masked, m.end() - 1)
    if text[close + 1:].strip():
        return None
    return m.group(1), m.group(2)


def _start_method(raw: dict, classes: list, universe: list, warnings: list) -> dict:
    start = raw.get("start") or {}
    own_class, own_method = raw.get("class"), raw.get("method")
    out = {"class": own_class, "method": start.get("method") or own_method, "lambda": False}
    kind = start.get("kind")
    if kind != "method":
        target = None
        src_path = raw.get("source_file")
        src = Path(src_path).read_text(encoding="utf-8", errors="replace") if src_path and Path(src_path).exists() else ""
        masked = base.mask_java(src)
        package = own_class.rsplit(".", 1)[0] if own_class and "." in own_class else ""
        call = None
        if kind == "method_ref":
            call = (start.get("target"), start.get("method"))
        elif kind == "lambda":
            call = _single_call(start.get("body"), start.get("params") or [])
        if call and call[0] == "this":
            target = (own_class, call[1])
        elif call:
            type_name = _find_type_of(call[0], masked) or (call[0] if call[0][:1].isupper() else None)
            fqn = _lookup_class(type_name, universe, package, src) if type_name else None
            target = (fqn, call[1]) if fqn else None
        if target:
            out.update({"class": target[0], "method": target[1], "lambda": True})
        else:
            out["method"] = own_method
            warnings.append("시작 메서드 해석 실패(람다 본문이 사용자 빈의 단일 메서드 호출이 아님) — 감싼 메서드 %s 를 시작점으로 사용" % own_method)
    cls = next((c for c in classes if c.fqn == out["class"]), None)
    method = cls.method(out["method"]) if cls and out["method"] else None
    out["signature"] = method["signature"] if method else None
    annots = " ".join(method["annotations"] if method else []) + " " + (cls.annots if cls else "")
    out["async"] = bool(re.search(r"@Async\b", annots))
    out["transactional"] = bool(re.search(r"@Transactional\b", annots))
    return out


# ─── 스케줄·데이터 ────────────────────────────────────────────────────────────

def _schedule(raw: dict, adapter, props, reasons: list):
    rec = raw.get("schedule")
    if not rec:
        return None
    text = rec["raw"]
    if rec.get("externalized"):
        text = "${%s:%s}" % (rec["property"], rec["default"]) if rec.get("default") is not None else "${%s}" % rec["property"]
    resolved, _src, missing = props.expand(text) if ("${" in (text or "") or "#{" in (text or "")) else (text, None, [])
    for key in missing:
        reasons.append("unresolved_property: %s — `--prop` 또는 `--spring-profile`로 지정" % key)
    parsed = adapter.parse_schedule(resolved if resolved is not None else rec["raw"])
    effective = resolved
    if rec.get("externalized") and resolved is not None:
        effective = adapter.target_schedule_override(parsed) or resolved
    if parsed.kind == "disabled":
        reasons.append("schedule_disabled: 대상 스케줄이 '-' (비활성) — 트리거할 수 없음")
    return {"raw": rec["raw"], "resolved": resolved, "effective": effective if effective is not None else rec["raw"],
            "externalized": bool(rec.get("externalized")), "property": rec.get("property"), "default": rec.get("default"),
            "parsed": dataclasses.asdict(parsed), "zone": rec.get("zone") or parsed.zone}


def _data_fqn(simple, data_type, classes: list, package: str):
    if not simple:
        return None
    outer = re.match(r"^([\w.]+)", data_type or "")
    if outer and "." in outer.group(1):
        return outer.group(1)
    if simple in _JDK_FQN:
        return _JDK_FQN[simple]
    found = [c for c in classes if c.name == simple]
    found = [c for c in found if c.package == package] or found
    return found[0].fqn if found else simple


def _data(raw: dict, adapter, universe: list, classes: list, profiles) -> dict:
    encoding = adapter.encoding(raw, classes, profiles)
    package = raw["class"].rsplit(".", 1)[0] if raw.get("class") and "." in raw["class"] else ""
    out = {"encoding": encoding, "class": None, "fields": [], "serializer": None}
    if encoding in ("void", "n/a"):
        return out
    out["class"] = _data_fqn(raw.get("data_class"), raw.get("data_type"), universe, package)
    if raw.get("data_type") and "<" in raw["data_type"]:
        out["type"] = raw["data_type"]
    out["serializer"] = "json" if encoding == "json" else "java"
    return out


# ─── 수집 ─────────────────────────────────────────────────────────────────────

def _judge_module():
    path = Path(__file__).with_name("dbjob_judge.py")
    if not path.exists():
        return None
    if "ib_dbjob_judge" in sys.modules:
        return sys.modules["ib_dbjob_judge"]
    spec = importlib.util.spec_from_file_location("ib_dbjob_judge", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ib_dbjob_judge"] = mod
    spec.loader.exec_module(mod)
    return mod


def _rel(path, root):
    try:
        return os.path.relpath(str(path), str(root))
    except ValueError:
        return str(path)


def _libs():
    return list(dict.fromkeys(c.lib for c in registry.ADAPTERS))


def _select_lib(lib: str, ctx: dict) -> dict:
    """lib 하나의 버전 결정·어댑터 선택. 같은 lib 의 모든 진입점이 공유한다."""
    startup, forced = ctx["startup"], ctx["forced"].get(lib)
    artifacts = []
    for cls in registry.for_lib(lib):
        artifacts += [a for a in cls.artifacts if a not in artifacts]
    probe_version = (((startup or {}).get("libs") or {}).get(lib) or {}).get("version")
    built = build_version(ctx["build"], ctx["root"], artifacts)
    warnings, version, source = [], None, None
    if probe_version:
        version, source = probe_version, "probe"
        if built and built != probe_version:
            warnings.append("빌드 파일 버전 %s 와 jar 실측 %s 불일치 — 실측 우선 (%s)" % (built, probe_version, lib))
    elif built:
        version, source = built, "build"
    sel = registry.select(lib, version, ctx["boot_major"], forced_id=forced, startup=startup)
    warnings += sel["warnings"]
    return {"adapter": sel["adapter"], "reasons": sel["generation_reasons"], "warnings": warnings,
            "version": {"value": version, "source": source, "confirmed": bool(sel["confirmed"])}}


def _universe(src_root) -> list:
    """소스 트리의 모든 클래스·인터페이스·enum·record (한 파일에 여러 개여도, record 도 포함) — 타입 이름 → FQN 해석용.
    파서 인덱스는 파일당 첫 클래스만 주고 record 를 놓치므로 별도로 훑는다."""
    out = []
    for path in sorted(Path(src_root).rglob("*.java")):
        try:
            jf = base.JavaFile(path, path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
        out += [types.SimpleNamespace(name=c[0], fqn=jf.fqn(c), package=jf.package) for c in jf.classes]
    return out


def _context(src_root, parser, root, sched, props, build, profiles, forced_adapters, isolation):
    LAST_WARNINGS.clear()
    return {"classes": None, "universe": None, "parser": parser, "src_root": Path(src_root), "root": Path(root), "sched": sched, "props": props,
            "build": build or "", "profiles": list(profiles or []), "startup": load_startup(root), "boot_major": boot_major(build),
            "forced": dict(forced_adapters or {}), "forced_isolation": isolation}


def _has_candidates(src_root) -> bool:
    """등록 어댑터의 import 접두 신호가 하나라도 소스에 있는가(신호가 없는 어댑터는 항상 후보)."""
    prefixes = []
    for cls in registry.ADAPTERS:
        sig = (cls.signals or {}).get("imports") or []
        if not sig:
            return True
        prefixes += sig
    for path in Path(src_root).rglob("*.java"):
        text = path.read_text(encoding="utf-8", errors="replace")
        if any(p in text for p in prefixes):
            return True
    return False


def _entries(ctx: dict) -> list:
    """모든 등록 어댑터로 탐지해 batch-map 모양(판정 전)의 진입점 목록을 만든다."""
    props, sched = ctx["props"], ctx["sched"]
    out, seen = [], {}
    if not _has_candidates(ctx["src_root"]):             # 후보 소스가 없으면 인덱싱·전체 스캔을 하지 않는다 (비-dbjob 앱 비용 0)
        return out
    ctx["classes"] = classes = sched._index(ctx["src_root"], ctx["parser"])
    ctx["universe"] = _universe(ctx["src_root"])
    raw_by_name, lib_adapters = {}, {}
    for lib in _libs():
        cands = registry.for_lib(lib)
        probe_raw = cands[0]().detect(classes, props, sched)
        if not probe_raw:
            if build_version(ctx["build"], ctx["root"], [a for c in cands for a in c.artifacts]):
                lib_adapters[lib] = _select_lib(lib, ctx)["adapter"]       # 진입점은 없지만 의존이 있는 라이브러리(오버라이드 대상)
            continue
        sel = _select_lib(lib, ctx)
        chosen = registry.by_id(sel["adapter"]) if sel["adapter"] else cands[0]
        adapter = chosen()
        lib_adapters[lib] = adapter.id
        raws = probe_raw if chosen is cands[0] else adapter.detect(classes, props, sched)
        for raw in raws:
            name = "%s:%s" % (raw["lib"], raw["id"])
            if name in seen:
                LAST_WARNINGS.append("%s: 같은 이름의 진입점이 둘 이상 — 첫 번째만 사용 (%s)" % (name, _rel(raw.get("source_file"), ctx["root"])))
                continue
            seen[name] = True
            raw_by_name[name] = raw
            out.append(_build_entry(name, raw, adapter, sel, ctx))
    judge = _judge_module()
    if judge is not None:
        jctx = dict(ctx, entries=out, raw_by_name=raw_by_name, lib_adapters=lib_adapters, cache={})
        target = ctx.get("target_name")
        for entry in out:
            if target is None or entry["name"] == target:        # --dbjob 은 대상 하나만 판정(나머지는 동거 정보로만 쓴다)
                judge.judge(entry, jctx)
    return out


def _build_entry(name: str, raw: dict, adapter, sel: dict, ctx: dict) -> dict:
    classes, root = ctx["classes"], ctx["root"]
    reasons = list(sel["reasons"])
    warnings = list(sel["warnings"])
    if raw.get("unsupported"):
        reasons.append(raw["unsupported"])
    for key in adapter.prop_keys.values():                 # 테이블 접두·이름·데이터소스 등 어댑터 설정 키가 미해석이면 fail-closed
        if ctx["props"].has(key):
            _v, _s, missing = ctx["props"].expand("${%s}" % key)
            reasons += ["unresolved_property: %s — `--prop` 또는 `--spring-profile`로 지정" % m for m in missing]
    schedule = _schedule(raw, adapter, ctx["props"], reasons)
    start = _start_method(raw, classes, ctx["universe"], warnings)
    meta = adapter.meta(ctx["props"])
    probe_lib = ((ctx["startup"] or {}).get("libs") or {}).get(raw["lib"]) or {}
    if probe_lib.get("far_future"):
        meta["far_future"] = probe_lib["far_future"]
    if isinstance(probe_lib.get("column_flags"), dict):
        meta["column_flags"] = dict(probe_lib["column_flags"])
    startup = ctx["startup"] or {}
    reasons = list(dict.fromkeys(reasons))
    return {
        "kind": "db_job", "name": name, "source_file": _rel(raw.get("source_file"), root),
        "file_stem": entry_point.dbjob_file_stem(raw["lib"], raw["id"]), "pascal_name": ctx["sched"]._pascal("%s-%s" % (raw["lib"], raw["id"])),
        "lib": raw["lib"], "adapter": adapter.id, "adapter_java_class": adapter.java_class, "version": dict(sel["version"]),
        "form": raw.get("form"),
        "trigger": {"kind": raw["kind"], "path": None, "mode": None, "schedule": schedule, "overrides": [], "job_retries": raw.get("job_retries")},
        "shared_overrides": [], "shared_schedule_overrides": [],
        "external_isolation": {"mode": "pending", "url_properties": [], "source": None},
        "start_method": start, "data": _data(raw, adapter, ctx["universe"], ctx["classes"], ctx["profiles"]), "meta": meta,
        "isolation": {"mode": None, "forced": ctx["forced_isolation"], "pending_choice": False, "supported_modes": []},
        "injection": {"supported": startup["injection_ok"] if startup else "unknown", "launcher_class": startup.get("launcher_class"),
                      "loader_path": startup.get("loader_path"), "boot_version": ctx["sched"]._boot_version(ctx["build"])},
        "coexisting": [], "parallel_safety": None, "parkable": bool(raw.get("parkable", True)),
        "generation": "unsupported" if reasons else "supported", "generation_reasons": reasons,
        "warnings": list(dict.fromkeys(warnings)),
    }


def _row(entry: dict) -> dict:
    return {"kind": "db_job", "name": entry["name"], "lib": entry["lib"], "adapter": entry["adapter"],
            "trigger.kind": entry["trigger"]["kind"], "trigger.path": entry["trigger"].get("path"),
            "isolation.mode": (entry.get("isolation") or {}).get("mode"), "generation": entry["generation"]}


def scan_dbjobs(src_root, parser, root, sched, props, build, profiles) -> list:
    """`--list` 행: kind, name, lib, adapter, trigger.kind, trigger.path, isolation.mode, generation. 경고는 LAST_WARNINGS."""
    ctx = _context(src_root, parser, root, sched, props, build, profiles, None, None)
    entries = _entries(ctx)
    by_text = {}
    for entry in entries:
        for w in entry["warnings"]:
            by_text.setdefault(w, []).append(entry["name"])
    for text, names in by_text.items():                    # 같은 경고(lib 단위 버전 경고 등)는 한 줄로 묶는다
        LAST_WARNINGS.append(text if len(names) > 1 else "%s: %s" % (names[0], text))
    return [_row(e) for e in entries]


def analyze_dbjob(name, src_root, parser, build, root, sched, props, profiles, isolation=None, forced_adapters=None) -> dict:
    """`--dbjob <lib>:<id>` batch-map. 없는 id 는 JobNotFound(exit 1)."""
    ctx = _context(src_root, parser, root, sched, props, build, profiles, forced_adapters, isolation)
    ctx["target_name"] = name
    entries = _entries(ctx)
    entry = next((e for e in entries if e["name"] == name), None)
    if entry is None:
        raise sched._detect.JobNotFound("DB job not found: %s" % name)
    entry["warnings"] = list(dict.fromkeys(entry["warnings"] + LAST_WARNINGS))
    return entry
