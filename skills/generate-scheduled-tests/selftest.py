#!/usr/bin/env python3
"""generate-scheduled-tests JVM 셀프테스트 — 지원 클래스 템플릿 10종 + 오버라이드 소스 4종을 실제로 컴파일·실행해 검증한다.

필요: JDK 17+ (javac/java), mvn(픽스처 classpath), H2 2.x(~/.m2). 없으면 Java 케이스를 SKIP 으로 표시한다(실패 아님 — 1차
run-batch-job/selftest.py 관례). classpath 는 tests/springboot-scheduled 의 `mvn dependency:build-classpath` 결과를 픽스처
target/ 에 캐시해 재사용한다.

실행: python3 skills/generate-scheduled-tests/selftest.py
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

_SKILL = Path(__file__).resolve().parent
_ROOT = _SKILL.parent.parent
sys.path.insert(0, str(_SKILL.parent))
from common_lib.cron_eval import PARITY_CASES, evaluate_case, fire_cases, parity_cases  # noqa: E402
from common_lib import java_level as _jl  # noqa: E402
from common_lib import run_resources as _rr  # noqa: E402
from common_lib.selftest_support.closures import BOOT2_CLOSURE, BOOT3_CLOSURE, m2_paths  # noqa: E402

_results, _skips = [], []
_T11_PROCS = []          # 4c Task 11 백그라운드 NonBootProbe — 중간 실패로 _t11_finish 를 못 지나도 main 이 정리한다


def check(name, actual, expected):
    _results.append((name, actual == expected, actual, expected))


def skip(name, reason):
    _skips.append((name, reason))


def _find_jdk_tool(name):
    jh = os.environ.get("JAVA_HOME", "")
    if jh and (Path(jh) / "bin" / name).exists():
        return str(Path(jh) / "bin" / name)
    return shutil.which(name)


def _javac_major(javac):
    try:
        p = subprocess.run([javac, "-version"], capture_output=True, text=True)
        ver = ((p.stdout or "").strip() or (p.stderr or "").strip()).split()[-1]
        return int(ver.split(".")[1]) if ver.startswith("1.") else int(ver.split(".")[0])
    except Exception:
        return 0


TEMPLATES = _SKILL / "templates"
BATCH_TEMPLATES = _SKILL.parent / "generate-batch-tests" / "templates"
COMMON_TEMPLATES = _SKILL.parent / "common_lib" / "java_templates"             # 4c: TestSchema·SchemaDb 공통 위치 (spec §8.1)
OVERRIDE = TEMPLATES / "override" / "io" / "bbtg" / "override"
SUPPORT = _SKILL / "selftest_support"
FIXTURE = _ROOT / "tests" / "springboot-scheduled"
SUPPORT_CLASSES = ("BatchLauncher", "BatchMeta", "Db")                       # 1차 generate-batch-tests/templates
COMMON_CLASSES = ("SchemaDb", "TestSchema", "J8", "J8Http")                   # common_lib/java_templates (4d: J8·J8Http 헬퍼 — BatchLauncher·ScheduledLauncher·InvokeLauncher)
SCHEDULED_CLASSES = ("ScheduledLauncher", "InvokeLauncher", "QuartzMeta", "MiniJson", "CronEval")
OVERRIDE_SOURCES = ("BbtgOverrideConfig", "NoopTaskScheduler", "InvokeRunner", "QuartzTriggerRunner")
PKG = "bbtg.selftest"

JAVAC, JAVA = _find_jdk_tool("javac"), _find_jdk_tool("java")


def _fixture_classpath():
    """픽스처 의존성 classpath (캐시: <fixture>/target/bbtg-selftest-cp.txt — pom 보다 새로우면 재사용)."""
    cache = FIXTURE / "target" / "bbtg-selftest-cp.txt"
    pom = FIXTURE / "pom.xml"
    if cache.exists() and cache.stat().st_mtime >= pom.stat().st_mtime and cache.read_text(encoding="utf-8").strip():
        return cache.read_text(encoding="utf-8").strip(), ""
    mvn = shutil.which("mvn")
    if not mvn:
        return None, "mvn 없음 (픽스처 classpath 를 만들 수 없음)"
    cache.parent.mkdir(parents=True, exist_ok=True)
    p = subprocess.run([mvn, "-q", "-f", str(pom), "dependency:build-classpath", "-Dmdep.outputFile=" + str(cache)],
                       capture_output=True, text=True, timeout=600)
    if p.returncode != 0 or not cache.exists():
        return None, "mvn dependency:build-classpath 실패: " + (p.stdout + p.stderr)[-400:]
    return cache.read_text(encoding="utf-8").strip(), ""


def _vkey(path):
    return [int(x) if x.isdigit() else 0 for x in path.parent.name.replace("-", ".").split(".")]


def _find_h2():
    """~/.m2 의 최신 H2 2.x jar 1개 (버전 혼합 금지). 없으면 mvn dependency:get 으로 받는다."""
    def latest():
        jars = [j for j in Path.home().glob(".m2/repository/com/h2database/h2/2.*/h2-2.*.jar") if "sources" not in j.name and "javadoc" not in j.name]
        return sorted(jars, key=_vkey)[-1] if jars else None
    found = latest()
    if found is None and shutil.which("mvn"):
        subprocess.run([shutil.which("mvn"), "-q", "dependency:get", "-Dartifact=com.h2database:h2:2.2.224"], capture_output=True, text=True, timeout=600)
        found = latest()
    return found


def _find_cron_libs():
    """~/.m2 의 cron-utils 9.2.1 · cron4j 2.2.5 jar 를 classpath 문자열로. 없으면 mvn dependency:get 을 시도하고, 그래도 없으면 None."""
    want = {"cron-utils": ("com.cronutils", "9.2.1"), "cron4j": ("it.sauronsoftware.cron4j", "2.2.5")}

    def find():
        out = []
        for art, (grp, ver) in want.items():
            j = Path.home() / ".m2" / "repository" / grp.replace(".", "/") / art / ver / ("%s-%s.jar" % (art, ver))
            if not j.exists():
                return None
            out.append(str(j))
        return os.pathsep.join(out)
    found = find()
    if found is None and shutil.which("mvn"):
        for art, (grp, ver) in want.items():
            subprocess.run([shutil.which("mvn"), "-q", "dependency:get", "-Dartifact=%s:%s:%s" % (grp, art, ver)], capture_output=True, text=True, timeout=600)
        found = find()
    return found


_JAVA_SKIP_REASON = ""
if not (JAVAC and JAVA):
    _JAVA_SKIP_REASON = "JDK 없음"
elif _javac_major(JAVAC) < 17:
    _JAVA_SKIP_REASON = "javac %d < 17 — 도구 JDK 17 필요(`--release 8` 컴파일은 JDK 17에서; JAVA_HOME 을 JDK 17+ 로 지정)" % _javac_major(JAVAC)

_WORK = Path(tempfile.mkdtemp(prefix="bbtg-gst-selftest-"))
FAKE = str(SUPPORT / "FakeDocker.sh")
CP = ""
if not _JAVA_SKIP_REASON:
    _fixture_cp, _why = _fixture_classpath()
    _h2 = _find_h2()
    if _fixture_cp is None:
        _JAVA_SKIP_REASON = _why
    elif _h2 is None:
        _JAVA_SKIP_REASON = "H2 2.x jar 없음 (~/.m2, mvn dependency:get 실패)"
    else:
        CP = os.pathsep.join([str(_WORK / "classes"), _fixture_cp, str(_h2)])


def java(args, env=None, timeout=120, props=()):
    """자식 JVM 실행 — UTF-8 고정."""
    e = dict(os.environ)
    e.pop("JAVA_TOOL_OPTIONS", None)
    if env:
        e.update(env)
    cmd = [JAVA, "-Dfile.encoding=UTF-8", "-Dstdout.encoding=UTF-8", "-cp", CP] + list(props) + list(args)
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=e)


def rvals(text):
    """'R key=value' 줄 → dict."""
    out = {}
    for line in text.splitlines():
        if line.startswith("R ") and "=" in line:
            k, v = line[2:].split("=", 1)
            out[k] = v
    return out


def segments(text):
    """'=== name' 머리줄로 나눈 시나리오별 (R dict, BBTG_INVOKE 줄 목록)."""
    segs, cur = {}, None
    for line in text.splitlines():
        if line.startswith("=== "):
            cur = line[4:].strip()
            segs[cur] = ({}, [])
            continue
        if cur is None:
            continue
        if line.startswith("R ") and "=" in line:
            k, v = line[2:].split("=", 1)
            segs[cur][0][k] = v
        elif line.startswith("BBTG_INVOKE "):
            segs[cur][1].append(line)
    return segs


def _no_quartz(cp):
    return os.pathsep.join(x for x in cp.split(os.pathsep) if not re.search(r"(^|[/\\])quartz-\d[\w.\-]*\.jar$", x))


def _javac8(cp, dest, files, timeout=300):
    """javac --release 8 (4d REQ-601a) — 공통 플래그는 java_level.javac_common_flags (도구 21+ → -proc:full, release<11 → -Xlint:-options)."""
    cmd = [JAVAC, "--release", "8", "-encoding", "UTF-8"] + _jl.javac_common_flags(_javac_major(JAVAC), 8)
    if cp:
        cmd += ["-cp", cp]
    return subprocess.run(cmd + ["-d", str(dest)] + [str(f) for f in files], capture_output=True, text=True, timeout=timeout)


def compile_all(dest: Path, include_quartz=True):
    """지원 클래스 10종(${PACKAGE}→bbtg.selftest) + override 소스 + selftest_support 를 javac --release 8 로 컴파일한다 (4d: 4c 까지는 --release 17).
    include_quartz=False: Quartz jar 를 classpath 에서 빼고 QuartzTriggerRunner·QuartzProbe 를 제외 (Quartz 없는 SUT 재현)."""
    src = dest.parent / (dest.name + "-src")
    src.mkdir(parents=True, exist_ok=True)
    files = []
    for d, names in ((BATCH_TEMPLATES, SUPPORT_CLASSES), (COMMON_TEMPLATES, COMMON_CLASSES), (TEMPLATES, SCHEDULED_CLASSES)):
        for n in names:
            text = (d / (n + ".java")).read_text(encoding="utf-8")
            (src / (n + ".java")).write_text(text.replace("${PACKAGE}", PKG), encoding="utf-8")
            files.append(str(src / (n + ".java")))
    for n in OVERRIDE_SOURCES:
        if n == "QuartzTriggerRunner" and not include_quartz:
            continue
        files.append(str(OVERRIDE / (n + ".java")))
    files += [str(p) for p in sorted(SUPPORT.glob("*.java")) if p.name != "LibOracle.java" and (include_quartz or p.name not in ("QuartzProbe.java", "CronOracle.java"))]
    dest.mkdir(parents=True, exist_ok=True)
    cp = CP.replace(str(_WORK / "classes"), str(dest))
    if not include_quartz:
        cp = _no_quartz(cp)
    return _javac8(cp, dest, files)


# ─── 4d Task 9: scheduled 템플릿 + override Java 8 (REQ-601a), Spring 5·6 이중 호환 (REQ-586d), 2행 표식 (REQ-601b) ───
import struct as _struct
_J8_DEFAULT_HOME = (Path(__import__("os").environ.get("BBTG_JVM_DIR") or (Path.home() / "Library/Java/JavaVirtualMachines"))) / "corretto-1.8.0_382/Contents/Home"   # 계획 Global Constraints J8
_JDK8_HOME = os.environ.get("BBTG_JDK8_HOME") or (str(_J8_DEFAULT_HOME) if (_J8_DEFAULT_HOME / "bin" / "java").exists() else "")
CLOSURES = {"boot2": BOOT2_CLOSURE, "boot3": BOOT3_CLOSURE}
NOOP_METHODS = ("schedule(Runnable,Trigger)", "schedule(Runnable,Instant)", "scheduleAtFixedRate(Runnable,Instant,Duration)",
                "scheduleAtFixedRate(Runnable,Duration)", "scheduleWithFixedDelay(Runnable,Instant,Duration)", "scheduleWithFixedDelay(Runnable,Duration)",
                "schedule(Runnable,Date)", "scheduleAtFixedRate(Runnable,Date,long)", "scheduleAtFixedRate(Runnable,long)",
                "scheduleWithFixedDelay(Runnable,Date,long)", "scheduleWithFixedDelay(Runnable,long)")


def _class_majors(root):
    out = {}
    for f in sorted(Path(root).rglob("*.class")):
        with open(f, "rb") as fh:
            out[f.relative_to(root).as_posix()] = _struct.unpack(">I", fh.read(8)[4:])[0]
    return out


def _closure_cp(closure, m2=None):
    """Task 0 폐포 → ~/.m2 jar classpath. 없는 jar 가 있으면 (None, 사유). m2: 저장소 경로 바꿔치기(selftest-of-selftest 용, None = ~/.m2)."""
    jars = m2_paths(CLOSURES[closure]) if m2 is None else m2_paths(CLOSURES[closure], Path(m2))
    missing = [j.name for j in jars if not j.exists()]
    if missing:
        return None, "SKIP: run Task 0 fetch-deps.sh (%s 폐포 jar 없음: %s)" % (closure, ", ".join(missing[:5]))
    return os.pathsep.join(str(j) for j in jars), ""


def _compile_templates(release, closure, m2=None):
    """scheduled 가족 지원 클래스 전부(1차 BatchLauncher·BatchMeta·Db + 공통 SchemaDb·TestSchema·J8·J8Http + scheduled 6종 — WireMockStubs 포함)와
    override 4종을 Task 0 의존 폐포(boot2 | boot3) 만으로 javac --release <release> 컴파일한다.
    반환 (CompletedProcess|None, class major dict, 출력 디렉터리, skip 사유)."""
    cp, why = _closure_cp(closure, m2)
    if cp is None:
        return None, {}, None, why
    src = _WORK / ("closure-%s-src" % closure)
    dest = _WORK / ("closure-%s-classes" % closure)
    src.mkdir(parents=True, exist_ok=True)
    dest.mkdir(parents=True, exist_ok=True)
    files = []
    for d, names in ((BATCH_TEMPLATES, SUPPORT_CLASSES), (COMMON_TEMPLATES, COMMON_CLASSES), (TEMPLATES, SCHEDULED_CLASSES + ("WireMockStubs",))):
        for n in names:
            (src / (n + ".java")).write_text((d / (n + ".java")).read_text(encoding="utf-8").replace("${PACKAGE}", PKG), encoding="utf-8")
            files.append(src / (n + ".java"))
    files += [OVERRIDE / (n + ".java") for n in OVERRIDE_SOURCES]
    cmd = [JAVAC, "--release", str(release), "-encoding", "UTF-8"] + _jl.javac_common_flags(_javac_major(JAVAC), release) + ["-cp", cp, "-d", str(dest)]
    r = subprocess.run(cmd + [str(f) for f in files], capture_output=True, text=True, timeout=300)
    return r, _class_majors(dest), dest, ""


def _errors(r):
    return [l for l in (r.stderr or "").splitlines() if ": error:" in l][:20]


def _top_classes(majors):
    return sorted({k.split("$")[0].split("/")[-1].replace(".class", "") for k in majors})


NOOP_CHECK = "REQ-586d: NoopTaskScheduler no-op on Spring 5 and Spring 6 (10 methods → Never, task not run)"
NOOP_JDK8 = "REQ-586d: NoopTaskScheduler no-op on Spring 5 (JDK 8 run)"


def _closure_checks(m2=None, check_fn=None, skip_fn=None, tag=""):
    """REQ-601a (boot3 폐포) · REQ-586d (boot2 폐포) 컴파일 + NoopTaskScheduler no-op 양쪽 classpath.
    m2: {closure: 저장소 경로} 바꿔치기(없는 jar → SKIP 경로 검사용). check_fn/skip_fn: 결과 기록 대상(기본 전역 check/skip).
    폐포 jar 가 없으면 그 폐포는 SKIP(사유 보존) — Noop 검사는 남은 폐포만 단언하고, 둘 다 SKIP 이면 Noop 도 SKIP. 실제 컴파일 실패는 FAIL."""
    check_fn = check_fn or check
    skip_fn = skip_fn or skip
    m2 = m2 or {}
    want = sorted(SUPPORT_CLASSES + COMMON_CLASSES + SCHEDULED_CLASSES + ("WireMockStubs",) + OVERRIDE_SOURCES)
    out, skipped = {}, {}
    for closure in ("boot3", "boot2"):
        r, majors, dest, why = _compile_templates(8, closure, m2.get(closure))
        name = ("REQ-601a: scheduled templates + override javac --release 8 on boot3 closure (0 errors, all class major 52)" if closure == "boot3" else
                "REQ-586d: override templates compile on boot2 closure (Boot 2.7.18 + Spring 5.3.39 + Batch 4.3.10)")
        if r is None:
            skip_fn(name, why)
            skipped[closure] = why
            continue
        check_fn(name, (r.returncode, _errors(r), _top_classes(majors), sorted(set(majors.values()))), (0, [], want, [52]))
        out[closure] = (r.returncode, dest)
        if not tag:
            print("  %s closure: %d class files, majors=%s" % (closure, len(majors), sorted(set(majors.values()))))
    # NoopTaskScheduler — 같은 프로브 소스를 각 폐포로 --release 8 컴파일하고 JDK 17 (boot2 는 JDK 8 도) 로 실행
    present = [c for c in ("boot2", "boot3") if c not in skipped]
    if not present:
        skip_fn(NOOP_CHECK, "; ".join(skipped[c] for c in ("boot2", "boot3")))
        return
    results = {}
    for closure in present:
        if out[closure][0] != 0:
            results[closure] = ["<templates did not compile on %s>" % closure]          # 진짜 컴파일 실패 → FAIL
            continue
        cp, _ = _closure_cp(closure, m2.get(closure))
        pdest = _WORK / ("noop-probe-%s%s" % (closure, tag))
        pdest.mkdir(parents=True, exist_ok=True)
        pc = _javac8(os.pathsep.join([str(out[closure][1]), cp]), pdest, [SUPPORT / "NoopSchedulerProbe.java"])
        if pc.returncode != 0:
            results[closure] = ["<probe compile failed> " + " | ".join(_errors(pc))]
            continue
        runs = [("jdk17", JAVA)]
        if closure == "boot2":
            if _JDK8_HOME and (Path(_JDK8_HOME) / "bin" / "java").exists():
                runs.append(("jdk8", str(Path(_JDK8_HOME) / "bin" / "java")))
            else:
                skip_fn(NOOP_JDK8, "SKIP: BBTG_JDK8_HOME — JDK 8 java 없음 (%s)" % (_JDK8_HOME or "unset"))
        for label, jbin in runs:
            pr = subprocess.run([jbin, "-cp", os.pathsep.join([str(pdest), str(out[closure][1]), cp]), PKG + ".NoopSchedulerProbe"],
                                capture_output=True, text=True, timeout=120)
            results["%s/%s" % (closure, label)] = pr.stdout.splitlines() + ([] if pr.returncode == 0 else ["<exit %d> %s" % (pr.returncode, pr.stderr[-400:])])
    expected = ["%s=Never cancelled=true done=false" % m for m in NOOP_METHODS] + ["declared=11", "ran=false"]
    want_spring = {"boot2": ["spring=5.3.39"], "boot3": ["spring=6.1.14"]}
    got = {k: [l for l in v if not l.startswith("spring=")] for k, v in results.items()}
    springs = {c: [l for l in results.get(c + "/jdk17", []) if l.startswith("spring=")] for c in present}
    check_fn(NOOP_CHECK + (" [skipped: %s]" % ",".join(sorted(skipped)) if skipped else ""),
             ({k: got[k] == expected for k in sorted(got)}, springs, {k: [l for l in got[k] if l not in expected] for k in sorted(got)}),
             ({k: True for k in sorted(got)}, {c: want_spring[c] for c in present}, {k: [] for k in sorted(got)}))
    if "boot2/jdk8" in results and not tag:
        print("  NoopSchedulerProbe JDK 8 (%s): %d lines" % (_JDK8_HOME, len(results["boot2/jdk8"])))


def _closure_skip_selftest():
    """selftest-of-selftest: 폐포 jar 가 없으면 Noop 검사는 FAIL 이 아니라 SKIP (둘 다 없음 → SKIP, 하나만 없음 → 남은 폐포만 단언해 통과)."""
    empty = Path(tempfile.mkdtemp(prefix="bbtg-gst-empty-m2-"))
    try:
        cases = {}
        for label, m2 in (("both", {"boot2": empty, "boot3": empty}), ("boot2-only-missing", {"boot2": empty})):
            res, sk = [], []
            _closure_checks(m2=m2, check_fn=lambda n, a, e, res=res: res.append((n, a == e)), skip_fn=lambda n, w, sk=sk: sk.append((n, w)), tag="-" + label)
            cases[label] = (sorted(n.split(" [")[0] for n, ok in res if not ok),
                            NOOP_CHECK in [n for n, _ in sk], all(w.startswith("SKIP: run Task 0 fetch-deps.sh") for n, w in sk if n != NOOP_JDK8),
                            [n.split(" [")[0] for n, ok in res if ok and n.startswith(NOOP_CHECK)])
        check("REQ-586d: missing closure jars → closure compile and NoopTaskScheduler checks SKIP (not FAIL); one closure missing → other closure still asserted",
              cases, {"both": ([], True, True, []), "boot2-only-missing": ([], False, True, [NOOP_CHECK])})
    finally:
        shutil.rmtree(empty, ignore_errors=True)


def _marker_checks():
    """REQ-601b (R-7): SKILL.md 절차대로 1행 package ${PACKAGE}; 만 치환해 복사한 scheduled 가족 사본(+ override io.bbtg.override 는 1행 고정) —
    2행이 SUPPORT_VERSION_LINE 이고 stale_support_classes 가 비어야 한다. Java 불필요."""
    proj = Path(tempfile.mkdtemp(prefix="bbtg-gst-marker-"))
    try:
        pkg_dir = proj / "src/test/java/com/x"
        ovr_dir = proj / "src/test/java/io/bbtg/override"
        pkg_dir.mkdir(parents=True)
        ovr_dir.mkdir(parents=True)
        line2, bad_line1 = {}, []
        fam = [(TEMPLATES, n, "package ${PACKAGE};", "package com.x;", pkg_dir) for n in SCHEDULED_CLASSES + ("WireMockStubs",)]
        fam += [(COMMON_TEMPLATES, n, "package ${PACKAGE};", "package com.x;", pkg_dir) for n in ("J8", "J8Http")]
        fam += [(OVERRIDE, n, "package io.bbtg.override;", "package io.bbtg.override;", ovr_dir) for n in OVERRIDE_SOURCES]
        for d, n, line1, sub, out_dir in fam:
            ls = (d / (n + ".java")).read_text(encoding="utf-8").split("\n")
            if ls[0] != line1:
                bad_line1.append(n)
            ls[0] = sub
            (out_dir / (n + ".java")).write_text("\n".join(ls), encoding="utf-8")
            line2[n] = ls[1] if len(ls) > 1 else ""
        bbtg_less = sorted(n for d, n, _a, _b, _c in fam if "bbtg" not in (d / (n + ".java")).read_text(encoding="utf-8").lower())
        check("REQ-601b: copy-and-substitute keeps marker — scheduled family (incl. override package io.bbtg.override)",
              (bad_line1, sorted(n for n, l in line2.items() if l != _rr.SUPPORT_VERSION_LINE), bbtg_less, _rr.stale_support_classes(proj)),
              ([], [], [], []))
    finally:
        shutil.rmtree(proj, ignore_errors=True)


def write_json(name, obj):
    p = _WORK / name
    p.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    return p


def dry_run(bm, allowance, extra=(), now="2026-10-17T09:00:00Z", props=()):
    r = java([PKG + ".ScheduledLauncher", "--dry-run", "T1", str(bm), str(allowance)] + list(extra), env={"BBTG_NOW": now},
             props=["-Dtest.run.id=R1"] + list(props))
    return r.stdout.splitlines(), r


def _t15_resource_roots():
    """4d Task 15 (REQ-589c, P-12): ScheduledLauncher.writeOverlays 원본 루트 = -Dbbtg.resource.roots (J8.resourceRoots), 없으면 src/main/resources."""
    w = _WORK / "t15"
    proj = w / "proj"
    (proj / "batch-app/src/res").mkdir(parents=True, exist_ok=True)
    (proj / "src/main/resources").mkdir(parents=True, exist_ok=True)
    (proj / "batch-app/src/res/batch.properties").write_text("# b\napp.job.cron=0 0 3 * * ?\nkeep=1\n", encoding="iso-8859-1")
    (proj / "src/main/resources/app.properties").write_text("# a\napp.job.cron=0 0 3 * * ?\n", encoding="iso-8859-1")
    base = ["-Dtest.scheduled.overlay-dir=" + str(w / "ov"), "-Dtest.scheduled.project-dir=" + str(proj)]

    def run(tid, name, roots=None):
        props = base + (["-Dbbtg.resource.roots=" + roots] if roots is not None else [])
        return rvals(java([PKG + ".NonBootProbe", "writeov", tid, name], props=props).stdout)
    ok = run("T1", "batch.properties", os.pathsep.join(["x/res", "batch-app/src/res"]))
    unset = run("T2", "batch.properties")
    wrong = run("T3", "batch.properties", "x/res")
    check("REQ-589c: ScheduledLauncher.writeOverlays finds the original via -Dbbtg.resource.roots=batch-app/src/res, falls back to src/main/resources when unset",
          (ok.get("written"), ok.get("error"), unset.get("error"), wrong.get("error")),
          ("# b|app.job.cron=0 0 1 * * ?|keep=1|", None,
           "IllegalStateException: override_unverified: original batch.properties not found under src/main/resources (cannot build a full overlay)",
           "IllegalStateException: override_unverified: original batch.properties not found under x/res (cannot build a full overlay)"))
    dflt = run("T4", "app.properties")
    check("REQ-589c: ScheduledLauncher.writeOverlays without bbtg.resource.roots reads src/main/resources (green before and after)",
          (dflt.get("written"), dflt.get("error")), ("# a|app.job.cron=0 0 1 * * ?|", None))


def run_checks():
    # ---------- 4d Task 9: 의존 폐포 두 벌 컴파일 + NoopTaskScheduler 이중 호환 ----------
    _closure_checks()
    _closure_skip_selftest()
    # ---------- 컴파일 ----------
    t0 = time.time()
    firsts = {n: (d / (n + ".java")).read_text(encoding="utf-8").split("\n", 1)[0]
              for d, names in ((BATCH_TEMPLATES, SUPPORT_CLASSES), (COMMON_TEMPLATES, COMMON_CLASSES), (TEMPLATES, SCHEDULED_CLASSES)) for n in names}
    check("부록 A.1: 지원 클래스 10종 1행 package ${PACKAGE};", sorted(n for n, f in firsts.items() if f == "package ${PACKAGE};"),
          sorted(SUPPORT_CLASSES + COMMON_CLASSES + SCHEDULED_CLASSES))
    check("부록 A.1: override 4종 고정 패키지 io.bbtg.override", [(OVERRIDE / (n + ".java")).read_text(encoding="utf-8").split("\n", 1)[0] for n in OVERRIDE_SOURCES],
          ["package io.bbtg.override;"] * 4)
    r = compile_all(_WORK / "classes")
    check("REQ-118: 템플릿 10종 + override 4종 + selftest_support javac --release 17 컴파일 (4d: --release 8)", (r.returncode, r.stderr[-1500:] if r.returncode else ""), (0, ""))
    if r.returncode != 0:
        print("  ❌ 컴파일 실패 — 이후 Java 케이스를 중단합니다\n" + r.stderr)
        return
    check("REQ-118: QuartzTriggerRunner.class 생성", (_WORK / "classes" / "io" / "bbtg" / "override" / "QuartzTriggerRunner.class").exists(), True)
    _t15_resource_roots()

    # ---------- REQ-112 / 114 / 117e / 162: ScheduledLauncher --dry-run ----------
    overrides = ["--spring.batch.job.enabled=false", "--app.settle.cron=${FIRE_CRON}", "--app.report.cron=-", "--app.rate.delay=PT24H",
                 "--app.rate.initial=PT24H", "--spring.quartz.auto-startup=false"]
    bm = write_json("bm-utc.json", {"entry": "com.example.settle.schedule.SettleScheduler#settle", "trigger": {"kind": "cron", "overrides": overrides}, "coexisting": []})
    toks, _r = dry_run(bm, 20, ["--x=${FIRE_CRON}", "--y=${FIRE_CRON_QUARTZ}", "--z=${FIRE_INITIAL_DELAY}"],
                       props=['-Dtest.batch.launch-argv=["docker","compose","-f","docker/docker-compose.yml","run","--rm"]'])
    check("REQ-112a: ${FIRE_CRON} → 20 0 9 17 10 *", "--x=20 0 9 17 10 *" in toks, True)
    check("REQ-112b: ${FIRE_CRON_QUARTZ} → 20 0 9 17 10 ? 2026", "--y=20 0 9 17 10 ? 2026" in toks, True)
    check("REQ-112c: ${FIRE_INITIAL_DELAY} → PT20S", "--z=PT20S" in toks, True)
    check("REQ-112: overrides 의 ${FIRE_CRON} 도 치환", "--app.settle.cron=20 0 9 17 10 *" in toks, True)
    bm_kst = write_json("bm-kst.json", {"trigger": {"kind": "cron", "zone": "Asia/Seoul", "overrides": ["--app.settle.cron=${FIRE_CRON}"]}})
    toks_kst, _ = dry_run(bm_kst, 20)
    check("REQ-112d: zone Asia/Seoul → 20 0 18 17 10 *", "--app.settle.cron=20 0 18 17 10 *" in toks_kst, True)
    bm_zp = write_json("bm-zoneprop.json", {"trigger": {"kind": "cron", "zone": "Asia/Seoul", "zone_property": "app.zone",
                                                        "overrides": ["--app.zone=UTC", "--app.settle.cron=${FIRE_CRON}"]}})
    toks_zp, _ = dry_run(bm_zp, 20)
    check("REQ-112e: zone_property → --app.zone=UTC 포함 + UTC 로 계산", ("--app.zone=UTC" in toks_zp, "--app.settle.cron=20 0 9 17 10 *" in toks_zp), (True, True))
    check("REQ-114a: --spring.batch.job.enabled=false 포함", "--spring.batch.job.enabled=false" in toks, True)
    check("REQ-114b: 대상 외 외부화 cron --app.report.cron=- 포함", "--app.report.cron=-" in toks, True)
    check("REQ-114c: 대상 외 fixedDelay PT24H 2종 포함", ("--app.rate.delay=PT24H" in toks, "--app.rate.initial=PT24H" in toks), (True, True))
    check("REQ-114d: @Scheduled 대상 → --spring.quartz.auto-startup=false 포함", "--spring.quartz.auto-startup=false" in toks, True)
    bm_q = write_json("bm-quartz.json", {"trigger": {"kind": "quartz", "overrides": ["--spring.batch.job.enabled=false", "--app.nightly.cron=${FIRE_CRON_QUARTZ}",
                                                                                   "--app.health.cron=0 0 0 1 1 ? 2099"]}})
    toks_q, _ = dry_run(bm_q, 20)
    check("REQ-114d: Quartz 대상 → auto-startup=false 없음 + 다른 Quartz cron 2099",
          ("--spring.quartz.auto-startup=false" in toks_q, "--app.health.cron=0 0 0 1 1 ? 2099" in toks_q, "--app.nightly.cron=20 0 9 17 10 ? 2026" in toks_q), (False, True, True))
    i_run = toks.index("run") if "run" in toks else -1
    check("REQ-116a: run 뒤 -d --name bbtg-R1-T1 --label bbtg.run=R1 -e TZ=UTC -e JAVA_TOOL_OPTIONS= scheduled",
          toks[i_run + 1:i_run + 11] if i_run >= 0 else None,
          ["-d", "--name", "bbtg-R1-T1", "--label", "bbtg.run=R1", "-e", "TZ=UTC", "-e", "JAVA_TOOL_OPTIONS=", "scheduled"])
    check("REQ-116a: launch-argv 의 --rm 제거", "--rm" in toks, False)
    check("REQ-114: overrides 가 서비스명 뒤에 순서대로", toks[toks.index("scheduled") + 1:toks.index("scheduled") + 1 + len(overrides)] if "scheduled" in toks else None,
          [o.replace("${FIRE_CRON}", "20 0 9 17 10 *") for o in overrides])
    toks_dup, _ = dry_run(bm, 20, ["--app.settle.cron=${FIRE_CRON}", "--app.report.cron=-", "--spring.datasource.url=jdbc:x"])
    check("REQ-114: 테스트 인자가 overrides 와 같은 키·같은 값이면 1회만 — 중복 옵션은 Spring 이 'a,b' 로 합친다",
          ([t for t in toks_dup if t.startswith("--app.settle.cron=")], [t for t in toks_dup if t.startswith("--app.report.cron=")]),
          (["--app.settle.cron=20 0 9 17 10 *"], ["--app.report.cron=-"]))
    toks_own, _ = dry_run(bm, 20, ["--app.settle.cron=0 0 0 1 1 *"])
    check("REQ-114: 대상 자신의 ${FIRE_…} 키는 테스트 값이 이긴다(1회)", [t for t in toks_own if t.startswith("--app.settle.cron=")], ["--app.settle.cron=0 0 0 1 1 *"])
    toks_neu, r_neu = dry_run(bm, 20, ["--app.rate.delay=PT1H"])
    check("REQ-114: 동거 무력화 인자(PT24H)를 다른 값으로 덮으면 AssertionError, docker 명령 없음",
          ("동거 무력화 인자 --app.rate.delay= 를 테스트가 덮어씀" in r_neu.stdout + r_neu.stderr, "scheduled" in toks_neu), (True, False))
    toks_svc, _ = dry_run(bm, 20, props=["-Dtest.scheduled.service=sched2", "-Dtest.batch.jacoco-opts=-javaagent:/j.jar=destfile=/o/batch-${TID}.exec"])
    check("REQ-114: test.scheduled.service·jacoco ${TID} 치환", ("sched2" in toks_svc, "JAVA_TOOL_OPTIONS=-javaagent:/j.jar=destfile=/o/batch-T1.exec" in toks_svc), (True, True))
    toks_a, _ = dry_run(bm, 20, props=["-Dtest.scheduled.startup-allowance=30"])
    toks_b, _ = dry_run(bm, 20, props=["-Dtest.scheduled.startup-allowance=10"])
    check("REQ-117e: sys prop 30 + 리터럴 20 → allowance=30 (큰 값)", (toks_a[0], toks_b[0]), ("allowance=30", "allowance=20"))
    check("REQ-117e: allowance 30 이 발화 시각에 반영", "--app.settle.cron=30 0 9 17 10 *" in toks_a, True)

    def guard(cron, now, allowance=10, extra_props=(), coexisting=None):
        bmg = write_json("bm-guard.json", {"trigger": {"kind": "cron", "overrides": []},
                                           "coexisting": coexisting if coexisting is not None else [{"name": "com.x.Purge#purgeExpired", "trigger": "scheduled.hardcoded", "cron": cron}]})
        out, _ = dry_run(bmg, allowance, now=now, props=["-Dtest.scheduled.max-await-seconds=60"] + list(extra_props))
        return out
    g_a = guard("20 0 9 17 10 *", "2026-10-17T09:00:00Z")
    check("REQ-162a: now+20s 동거 cron → guard=FAIL + 관측 창 안에 발화 + 발화 시각, docker 명령 0줄",
          (len(g_a), g_a[1].startswith("guard=FAIL") if len(g_a) > 1 else False, "관측 창 안에 발화" in "".join(g_a), "2026-10-17T09:00:20Z" in "".join(g_a),
           "20 0 9 17 10 *" in "".join(g_a)), (2, True, True, True, True))
    g_b = guard("0 0 3 * * *", "2026-10-17T10:00:00Z")
    check("REQ-162b: 0 0 3 * * * + 10:00 → guard=OK + 정상 명령", (g_b[1] if len(g_b) > 1 else None, "scheduled" in g_b), ("guard=OK", True))
    g_c = guard("0 0 3 * * *", "2026-10-17T02:59:30Z")
    check("REQ-162c: 0 0 3 * * * + 02:59:30 (창 100s) → FAIL", (g_c[1].startswith("guard=FAIL") if len(g_c) > 1 else False, "창 100s" in "".join(g_c)), (True, True))
    for bad in ("0 0 3 L * *", "0 0 3 ? * 5#2", "0 0 3 15W * ?"):
        g_d = guard(bad, "2026-10-17T10:00:00Z")
        check("REQ-162d: 미지원 문법 %r → FAIL + 미지원 cron 문법 — 보수적으로 발화 가능으로 처리" % bad,
              (g_d[1].startswith("guard=FAIL") if len(g_d) > 1 else False, "미지원 cron 문법 — 보수적으로 발화 가능으로 처리" in "".join(g_d)), (True, True))
    g_e = guard(None, "2026-10-17T02:59:30Z", coexisting=[], extra_props=["-Dtest.scheduled.coexisting-crons=com.x.Purge#purge=0 0 3 * * *@UTC"])
    check("REQ-162: sys prop test.scheduled.coexisting-crons 병합 → FAIL", g_e[1].startswith("guard=FAIL") if len(g_e) > 1 else False, True)
    g_f = guard(None, "2026-10-17T02:59:30Z", coexisting=[{"name": "q", "trigger": "quartz.hardcoded", "cron": "0 0 3 ? * *", "cron_dialect": "quartz"},
                                                         {"name": "ext", "trigger": "scheduled.externalized", "cron": "* * * * * *"}])
    g_q = guard(None, "2026-10-17T02:59:30Z", coexisting=[{"name": "health.ping", "trigger": "quartz.jdbc", "cron": "0 0 3 ? * *", "cron_dialect": "quartz"},
                                                         {"name": "settle.nightly", "trigger": "quartz.jdbc", "cron": None, "cron_dialect": "quartz"}])
    check("REQ-162: quartz.jdbc 하드코딩 cron(literal) → 관측 창 안에 발화 FAIL, cron null(외부화) 은 대상 아님",
          (g_q[1].startswith("guard=FAIL") if len(g_q) > 1 else False, "관측 창 안에 발화" in "".join(g_q), "health.ping=" in "".join(g_q)), (True, True, True))
    check("REQ-162: quartz 방언 동거 cron FAIL, 외부화 cron 은 가드 대상 아님", (g_f[1].startswith("guard=FAIL") if len(g_f) > 1 else False, "ext=" in "".join(g_f)), (True, False))
    g_dis = guard(None, "2026-10-17T02:59:30Z", coexisting=[{"name": "com.x.Off#off", "trigger": "scheduled.hardcoded", "cron": "-"}],
                  extra_props=["-Dtest.scheduled.coexisting-crons=com.x.Off2#off=-"])
    check("REQ-162g: 동거 cron \"-\"(CRON_DISABLED, batch-map·sys prop) → 가드 대상 아님 (guard=OK)", g_dis[1] if len(g_dis) > 1 else g_dis, "guard=OK")
    # 4c Task 11: 5필드는 unix 로 유효해졌다(spec §6.3) — 필드 수 오류 사례는 4필드로 둔다
    bad_items = ["noequals", "=0 0 3 * * *", "com.x.A#a=", "com.x.A#a=0 3 * *", "com.x.A#a=0 0 3 * * *@Not/AZone"]
    bad_out = []
    for item in bad_items:
        g_bad = guard(None, "2026-10-17T10:00:00Z", coexisting=[], extra_props=["-Dtest.scheduled.coexisting-crons=com.x.Ok#ok=0 0 3 * * *;" + item])
        bad_out.append((g_bad[1].startswith("guard=FAIL") and "test.scheduled.coexisting-crons" in g_bad[1] and item in g_bad[1]) if len(g_bad) > 1 else g_bad)
    check("REQ-162h: test.scheduled.coexisting-crons 형식 오류 항목 → AssertionError(guard=FAIL) + 항목명 (5종)", bad_out, [True] * len(bad_items))

    # ---------- REQ-124a / 125: InvokeLauncher --dry-run ----------
    def inv_dry(target, props=()):
        rr = java([PKG + ".InvokeLauncher", "--dry-run", "T1", target, "--extra=1"], props=["-Dtest.run.id=R1"] + list(props))
        return rr.stdout.splitlines()
    it = inv_dry("com.x.Y#m")
    check("REQ-124a: @Scheduled 대상에도 --spring.quartz.auto-startup=false", "--spring.quartz.auto-startup=false" in it, True)
    check("REQ-125: --spring.batch.job.enabled=false", "--spring.batch.job.enabled=false" in it, True)
    i_svc = it.index("scheduled-inject") if "scheduled-inject" in it else -1
    check("REQ-121: 주입 인자 (sources·target·exit·extra) 와 서비스 scheduled-inject",
          it[i_svc:] if i_svc >= 0 else None,
          ["scheduled-inject", "--spring.main.sources=io.bbtg.override.BbtgOverrideConfig", "--spring.batch.job.enabled=false",
           "--spring.quartz.auto-startup=false", "--bbtg.invoke.target=com.x.Y#m", "--bbtg.invoke.exit=true", "--extra=1"])
    check("REQ-127: 단발 경로 --rm 유지 + --name/--label/-e TZ=UTC", ("--rm" in it, "bbtg-R1-T1" in it, "bbtg.run=R1" in it, "TZ=UTC" in it), (True, True, True, True))
    iq = inv_dry("quartz:reports.nightly")
    check("REQ-124a: Quartz 대상 → --bbtg.quartz.trigger + auto-startup=false", ("--bbtg.quartz.trigger=reports.nightly" in iq, "--spring.quartz.auto-startup=false" in iq,
                                                                              any(t.startswith("--bbtg.invoke.target") for t in iq)), (True, True, False))
    check("REQ-124a: quartz-on-classpath=false → auto-startup 인자 없음", "--spring.quartz.auto-startup=false" in inv_dry("com.x.Y#m", ["-Dtest.scheduled.quartz-on-classpath=false"]), False)

    # ---------- 3b 템플릿 변경 (Task 8): REQ-338b / 339 / 340 / 328e ----------
    def _dry_run_invoke(a):
        return java([PKG + ".InvokeLauncher", "--dry-run"] + a, props=["-Dtest.run.id=R1"]).stdout

    def _parse_invoke_prefixed(stdout, prefix):
        rr = subprocess.run([JAVA, "-Dfile.encoding=UTF-8", "-cp", CP, PKG + ".InvokeLauncher", "--parse-invoke", prefix or "-"], input=stdout,
                            capture_output=True, text=True, timeout=60)
        return rr.stdout.strip() if rr.returncode == 0 else "exit=%d %s" % (rr.returncode, rr.stderr.strip())

    def _min_ctx_stdout(a):
        return java([PKG + ".MinimalApp", "args"] + a, timeout=120).stdout

    def _java_infra(names):
        return [l.strip() == "true" for l in java([PKG + ".TestSchema", "--infra"] + names).stdout.splitlines()]

    check("REQ-338b: 2차 argv 바이트 불변", _dry_run_invoke(["T00000000aaaa0001", "com.x.A#run", "--x=1"]) + _dry_run_invoke(["T00000000aaaa0001", "quartz:g.n"]),
          (SUPPORT / "invoke_argv_golden.txt").read_text(encoding="utf-8"))
    check("REQ-340a: 접두 필터", _parse_invoke_prefixed("BBTG_INVOKE target=none result=OK durationMs=1\nBBTG_INVOKE target=dbscheduler:send-mail result=ERROR durationMs=9 exception=TaskFailed\n", "dbscheduler:"),
          "ok=false exception=TaskFailed")
    check("REQ-340c: 접두 없음 = 첫 줄", _parse_invoke_prefixed("BBTG_INVOKE target=none result=OK durationMs=1\nBBTG_INVOKE target=x result=ERROR durationMs=2\n", None), "ok=true exception=null")
    _nm = _parse_invoke_prefixed("BBTG_INVOKE target=none result=OK durationMs=1\n", "dbscheduler:")
    check("REQ-340b: 접두 일치 줄 없음 → 호출기 미기동 + exit 1", (_nm.startswith("exit=1 "), "호출기 미기동" in _nm), (True, True))
    check("REQ-339b: block-only 출력 없음", "BBTG_INVOKE" in _min_ctx_stdout(["--bbtg.invoke.mode=block-only", "--bbtg.invoke.target=none"]), False)
    check("REQ-339a: 기본 모드 기존 출력", "BBTG_INVOKE target=none result=OK" in _min_ctx_stdout(["--bbtg.invoke.target=none", "--bbtg.invoke.exit=false"]), True)
    check("REQ-328e/403b: Java isInfraDdl", _java_infra(["02-shedlock.sql", "03-quartz-mysql.sql", "01-spring-batch-schema.sql", "04-dbscheduler-mysql.sql", "00-init-schema.sql"]),
          [True, True, True, True, False])

    # ---------- REQ-253c (3a): test.scheduled.extra-args → 두 런처가 인자 조립 끝, 사용자 extraArgs 앞에 덧붙인다 ----------
    _xa = "-Dtest.scheduled.extra-args=--spring.kafka.listener.auto-startup=false, --spring.rabbitmq.listener.simple.auto-startup=false,,"
    ix = inv_dry("com.x.Y#m", [_xa])
    i_exit = ix.index("--bbtg.invoke.exit=true") if "--bbtg.invoke.exit=true" in ix else -1
    check("REQ-253c: InvokeLauncher --dry-run — extra-args(쉼표 구분·공백 trim·빈 항목 무시)가 사용자 extraArgs 앞에 붙음",
          ix[i_exit:] if i_exit >= 0 else None,
          ["--bbtg.invoke.exit=true", "--spring.kafka.listener.auto-startup=false", "--spring.rabbitmq.listener.simple.auto-startup=false", "--extra=1"])
    check("REQ-253c: InvokeLauncher — extra-args 미지정이면 추가 인자 없음", [t for t in inv_dry("com.x.Y#m") if "listener.auto-startup" in t], [])
    sx, _ = dry_run(bm, 20, ["--user=1"], props=[_xa])
    i_user = sx.index("--user=1") if "--user=1" in sx else -1
    check("REQ-253c: ScheduledLauncher --dry-run — extra-args 가 overrides 뒤·사용자 extraArgs 앞",
          sx[i_user - 2:i_user + 1] if i_user >= 2 else sx,
          ["--spring.kafka.listener.auto-startup=false", "--spring.rabbitmq.listener.simple.auto-startup=false", "--user=1"])

    # ---------- REQ-127b·c: InvokeLauncher --launch ----------
    runs = _WORK / "runs"
    dlog = _WORK / "docker.log"
    base_props = ["-Dtest.run.id=R1", "-Dtest.batch.docker-bin=" + FAKE, "-Dtest.batch.run-dir=" + str(runs)]
    t11 = _t11_start(base_props)                                                         # 4c Task 11: 실시간 시나리오를 다른 검사와 동시에 (끝은 _t11_finish)
    ok_line = "BBTG_INVOKE target=com.x.Y#m result=OK durationMs=7"
    rr = java([PKG + ".InvokeLauncher", "--launch", "T4", "com.x.Y#m", "30"], env={"FAKE_DOCKER_LOG": str(dlog)},
              props=base_props + ["-Dtest.batch.launch-argv=" + json.dumps(["/bin/sh", "-c", "echo '%s'" % ok_line])])
    check("REQ-127: --launch 정상 → EXIT=0 OK=true + record EXITED", (rr.stdout.strip(), json.loads((runs / "T4.json").read_text())["state"] if (runs / "T4.json").exists() else None),
          ("EXIT=0 OK=true", "EXITED"))
    rr = java([PKG + ".InvokeLauncher", "--launch", "T6", "com.x.Y#m", "30"], props=base_props + ["-Dtest.batch.launch-argv=" + json.dumps(["/bin/sh", "-c", "echo hello"])])
    check("REQ-127b: 라인 없음 → 호출기 미기동 … injection.supported 확인", ("호출기 미기동" in rr.stderr, "injection.supported 확인" in rr.stderr, rr.returncode != 0), (True, True, True))
    t_slow = time.time()
    rr = java([PKG + ".InvokeLauncher", "--launch", "T5", "com.x.Y#m", "1"], env={"FAKE_DOCKER_LOG": str(dlog)},
              props=base_props + ["-Dtest.batch.launch-argv=" + json.dumps(["/bin/sh", "-c", "exec sleep 30"])])
    rec5 = json.loads((runs / "T5.json").read_text()) if (runs / "T5.json").exists() else {}
    check("REQ-127c: 타임아웃 → rm -f bbtg-R1-T5 + record TIMEOUT + batch timeout",
          ("rm -f bbtg-R1-T5" in dlog.read_text() if dlog.exists() else False, rec5.get("state"), "batch timeout" in rr.stderr, time.time() - t_slow < 20),
          (True, "TIMEOUT", True, True))

    # ---------- fix wave B (task-19 #2, 원장 2026-10-23): InvokeLauncher 가 injection.mode=agent 진입점에 bbtg agent 를 붙인다 ----------
    from common_lib import agent_plan as _agent_plan
    inv = _WORK / "inv-agent"
    inv_maps, inv_agent_dir, inv_cfg_dir = inv / "maps", inv / "bbtg-agent", inv / "bbtg-agent-cfg"
    for d in (inv_maps, inv_agent_dir):
        d.mkdir(parents=True, exist_ok=True)
    inv_agent = {"sites": [{"id": "executor:StatsPoller#start:23", "class": "com.x.StatsPoller", "method": "start", "line": 23, "action": "suppress",
                            "role": "cohabitant", "of": "com.x.StatsPoller#start@1"}], "quartz": []}
    (inv_maps / "y-m.json").write_text(json.dumps({"kind": "scheduled_method", "name": "com.x.Y#m", "injection": {"mode": "agent"}, "agent": inv_agent}), encoding="utf-8")
    (inv_maps / "y-n.json").write_text(json.dumps({"kind": "scheduled_method", "name": "com.x.Y#n", "injection": {"mode": "none"}}), encoding="utf-8")
    (inv_maps / "index.json").write_text(json.dumps({"entry_points": [{"kind": "scheduled_method", "name": "com.x.Y#m"}]}), encoding="utf-8")
    inv_script = ('printf "%s\\n" "$@" > "$OUT_ARGV"; for a in "$@"; do case "$a" in *:/bbtg-agent-cfg.properties:ro) cp "${a%:/bbtg-agent-cfg.properties:ro}" "$OUT_CFG"; '
                  '[ -z "$LOCK_CFG" ] || chmod 555 "$(dirname "${a%:/bbtg-agent-cfg.properties:ro}")";; '
                  'esac; done; [ -z "$AGENT_ERR" ] || echo "$AGENT_ERR" >&2; [ -z "$AGENT_ERR_OUT" ] || echo "$AGENT_ERR_OUT"; '
                  '[ "$AGENT_NOISE" != err ] || seq 1 250 | sed "s/^/noise stderr line /" >&2; [ "$AGENT_NOISE" != out ] || seq 1 250 | sed "s/^/noise stdout line /"; '
                  '[ -n "$NO_LINE" ] || echo "BBTG_INVOKE target=$TGT result=OK durationMs=7"')
    inv_props = base_props + ["-Dtest.batch.launch-argv=" + json.dumps(["/bin/sh", "-c", inv_script, "sh"]), "-Dtest.scheduled.batch-map-dir=" + str(inv_maps),
                              "-Dtest.scheduled.agent-dir=" + str(inv_agent_dir), "-Dtest.scheduled.agent-cfg-dir=" + str(inv_cfg_dir),
                              "-Dtest.batch.jacoco-opts=-javaagent:/jacoco/jacocoagent.jar=destfile=/jacoco-output/batch-${TID}.exec"]

    def inv_launch(tid, target, extra_env=None):
        argv_f, cfg_f = inv / (tid + ".argv"), inv / (tid + ".cfg")
        rr = java([PKG + ".InvokeLauncher", "--launch", tid, target, "30"], props=inv_props,
                  env={"OUT_ARGV": str(argv_f), "OUT_CFG": str(cfg_f), "TGT": target, **(extra_env or {})})
        return rr, (argv_f.read_text().splitlines() if argv_f.exists() else []), (cfg_f.read_text() if cfg_f.exists() else None)

    rr, argv, cfg_text = inv_launch("T7", "com.x.Y#m")
    svc = argv.index("scheduled-inject") if "scheduled-inject" in argv else -1
    jto = next((a for a in argv if a.startswith("JAVA_TOOL_OPTIONS=")), "")
    check("REQ-542a(fix wave B): InvokeLauncher — injection.mode=agent → JAVA_TOOL_OPTIONS=<jacoco> <bbtg agent>, cfg·agent-dir mounts before the service",
          (rr.stdout.strip(), jto, argv[svc - 4:svc] if svc >= 4 else argv),
          ("EXIT=0 OK=true", "JAVA_TOOL_OPTIONS=-javaagent:/jacoco/jacocoagent.jar=destfile=/jacoco-output/batch-T7.exec -javaagent:/bbtg-agent/bbtg-agent.jar=/bbtg-agent-cfg.properties",
           ["-v", "%s:/bbtg-agent:ro" % inv_agent_dir, "-v", "%s:/bbtg-agent-cfg.properties:ro" % (inv_cfg_dir / "T7.properties")]))
    check("REQ-542a(fix wave B): InvokeLauncher agent cfg = agent_plan.serialize(batch-map agent) (suppress sites), removed after the run",
          (cfg_text == _agent_plan.serialize(inv_agent), (inv_cfg_dir / "T7.properties").exists()), (True, False))
    rr, argv, cfg_text = inv_launch("T8", "com.x.Y#m", {"NO_LINE": "1"})
    check("REQ-542a(fix wave B): InvokeLauncher failure path (호출기 미기동) still removes the tid agent cfg",
          ("호출기 미기동" in rr.stderr, cfg_text is not None, (inv_cfg_dir / "T8.properties").exists()), (True, True, False))
    rr, argv, cfg_text = inv_launch("T9", "com.x.Y#n")
    check("REQ-594a(fix wave B): injection.mode=none / no batch-map entry → no agent, no mounts (2차 argv 그대로)",
          (rr.stdout.strip(), [a for a in argv if "bbtg-agent" in a], cfg_text), ("EXIT=0 OK=true", [], None))
    (inv_maps / "y-m-dup.json").write_text(json.dumps({"kind": "scheduled_method", "name": "com.x.Y#m", "injection": {"mode": "agent"}, "agent": inv_agent}), encoding="utf-8")
    rr, argv, cfg_text = inv_launch("T10", "com.x.Y#m")
    check("REQ-542a(fix wave B): two batch-map entries for the same target → IllegalStateException before docker (fail closed)",
          ("진입점이 둘 이상" in rr.stderr, argv, (inv_cfg_dir / "T10.properties").exists()), (True, [], False))

    # ---------- Task 21 pre-step (fix-wave Minor #1·#2): InvokeLauncher 는 읽을 수 없는 batch-map 에서 fail closed ----------
    no_map_props = [p for p in inv_props if not p.startswith("-Dtest.scheduled.batch-map-dir=")]
    bad_maps = inv / "bad-maps"
    bad_maps.mkdir(parents=True, exist_ok=True)
    (bad_maps / "y-m.json").write_text('{"kind": "scheduled_method", "name": "com.x.Y#m", "injection": {"mode": "agent"', encoding="utf-8")
    (bad_maps / "index.json").write_text("not json", encoding="utf-8")
    rr = java([PKG + ".InvokeLauncher", "--launch", "T11", "com.x.Y#m", "30"], props=no_map_props + ["-Dtest.scheduled.batch-map-dir=" + str(bad_maps)],
              env={"OUT_ARGV": str(inv / "T11.argv"), "OUT_CFG": str(inv / "T11.cfg"), "TGT": "com.x.Y#m"})
    check("REQ-542a(Task 21 Minor #1): unparseable batch-map entry JSON → IllegalStateException naming the file, no docker run",
          ("IllegalStateException" in rr.stderr, "batch-map 파일을 파싱할 수 없다" in rr.stderr, "y-m.json" in rr.stderr, (inv / "T11.argv").exists(), rr.returncode != 0),
          (True, True, True, False, True))
    rr = java([PKG + ".InvokeLauncher", "--launch", "T12", "com.x.Y#m", "30"], props=no_map_props + ["-Dtest.scheduled.batch-map-dir=" + str(inv / "no-such-maps")],
              env={"OUT_ARGV": str(inv / "T12.argv"), "OUT_CFG": str(inv / "T12.cfg"), "TGT": "com.x.Y#m"})
    check("REQ-542a(Task 21 Minor #1): explicit test.scheduled.batch-map-dir that does not exist → IllegalStateException, no docker run",
          ("IllegalStateException" in rr.stderr, "test.scheduled.batch-map-dir" in rr.stderr, (inv / "T12.argv").exists(), rr.returncode != 0), (True, True, False, True))
    nocfg = inv / "no-config-cwd"
    nocfg.mkdir(parents=True, exist_ok=True)
    e13 = dict(os.environ, OUT_ARGV=str(inv / "T13.argv"), OUT_CFG=str(inv / "T13.cfg"), TGT="com.x.Y#m")
    e13.pop("JAVA_TOOL_OPTIONS", None)
    rr = subprocess.run([JAVA, "-Dfile.encoding=UTF-8", "-Dstdout.encoding=UTF-8", "-cp", CP] + no_map_props
                        + [PKG + ".InvokeLauncher", "--launch", "T13", "com.x.Y#m", "30"], capture_output=True, text=True, timeout=120, env=e13, cwd=str(nocfg))
    check("REQ-594a(Task 21 Minor #1): no batch-map configured (property unset, default .bbtg/artifacts/batch-map absent) → no agent, 2차 argv 그대로",
          (rr.stdout.strip(), [a for a in ((inv / "T13.argv").read_text().splitlines() if (inv / "T13.argv").exists() else ["<no run> bbtg-agent"]) if "bbtg-agent" in a]),
          ("EXIT=0 OK=true", []))
    # Minor #2: ScheduledLauncher 없이(3b dbjob 처럼 InvokeLauncher 만 복사) 컴파일한 사본 — agent 진입점이면 지원 클래스 없음 ISE, docker 0회
    nosl_src, nosl_cls = _WORK / "nosl-src", _WORK / "nosl-classes"
    nosl_src.mkdir(parents=True, exist_ok=True)
    nosl_files = []
    for d, names in ((BATCH_TEMPLATES, SUPPORT_CLASSES), (COMMON_TEMPLATES, COMMON_CLASSES), (TEMPLATES, ("InvokeLauncher", "MiniJson"))):
        for n in names:
            (nosl_src / (n + ".java")).write_text((d / (n + ".java")).read_text(encoding="utf-8").replace("${PACKAGE}", PKG), encoding="utf-8")
            nosl_files.append(str(nosl_src / (n + ".java")))
    nc = _javac8("", nosl_cls, nosl_files, timeout=120)
    check("REQ-542a(Task 21 Minor #2): InvokeLauncher compiles without ScheduledLauncher (3b dbjob copies)", (nc.returncode, nc.stderr[-600:]), (0, ""))
    (inv_maps / "y-m-dup.json").unlink()
    e14 = dict(os.environ, OUT_ARGV=str(inv / "T14.argv"), OUT_CFG=str(inv / "T14.cfg"), TGT="com.x.Y#m")
    e14.pop("JAVA_TOOL_OPTIONS", None)
    rr = subprocess.run([JAVA, "-Dfile.encoding=UTF-8", "-Dstdout.encoding=UTF-8", "-cp", str(nosl_cls)] + inv_props
                        + [PKG + ".InvokeLauncher", "--launch", "T14", "com.x.Y#m", "30"], capture_output=True, text=True, timeout=120, env=e14)
    check("REQ-542a(Task 21 Minor #2): injection.mode=agent entry without ScheduledLauncher → IllegalStateException '지원 클래스가 없다', docker 0 runs, no cfg",
          ("IllegalStateException" in rr.stderr, "ScheduledLauncher 지원 클래스가 없다" in rr.stderr, (inv / "T14.argv").exists(),
           (inv_cfg_dir / "T14.properties").exists(), rr.returncode != 0),
          (True, True, False, False, True))

    # ---------- final review #1·#2: InvokeLauncher — agent 무력화 오류 신호는 실패, cfg 삭제 실패는 경고 + leak (결과를 가리지 않음) ----------
    for tid, line in (("T15", "BBTG_AGENT error=transform org.quartz.core.QuartzScheduler java.lang.IllegalStateException: boom"),
                      ("T16", "BBTG_AGENT quartz sched=qa action=pause keys=g.pauseMe result=error:java.lang.NoSuchMethodException: pauseJob")):
        rr, argv, cfg_text = inv_launch(tid, "com.x.Y#m", {"AGENT_ERR": line})
        check("REQ-542a(final #1): InvokeLauncher agent error signal after the run → AssertionError 'agent neutralization failed: <line>' (%s), cfg removed" % tid,
              ("AssertionError: agent neutralization failed: " + line in rr.stderr, rr.returncode != 0, "EXIT=" in rr.stdout, cfg_text is not None,
               (inv_cfg_dir / (tid + ".properties")).exists()),
              (True, True, False, True, False))
    # final re-review (a): 오류 줄이 실행 초반에 나오고 같은 스트림에 250줄(> 꼬리 200줄)이 더 쌓여도 놓치지 않는다 (sticky)
    _sticky_err = "BBTG_AGENT error=site matcher java.lang.NullPointerException: early"
    for tid, extra in (("T19", {"AGENT_ERR": _sticky_err, "AGENT_NOISE": "err"}), ("T20", {"AGENT_ERR_OUT": _sticky_err, "AGENT_NOISE": "out"})):
        rr, argv, cfg_text = inv_launch(tid, "com.x.Y#m", extra)
        check("REQ-542a(final re-review a): InvokeLauncher early agent error then 250 lines on the same stream (%s) → AssertionError, no false pass" % extra.get("AGENT_NOISE"),
              ("AssertionError: agent neutralization failed: " + _sticky_err in rr.stderr, "EXIT=" in rr.stdout, rr.returncode != 0,
               (inv_cfg_dir / (tid + ".properties")).exists()), (True, False, True, False))
    rr, argv, cfg_text = inv_launch("T21", "com.x.Y#m", {"AGENT_NOISE": "err"})
    check("REQ-542a(final re-review a): InvokeLauncher clean log with 250 stderr lines → unchanged (EXIT=0 OK=true)",
          (rr.stdout.strip(), "agent neutralization failed" in rr.stderr, rr.returncode), ("EXIT=0 OK=true", False, 0))
    rr, argv, cfg_text = inv_launch("T22", "com.x.Y#n", {"AGENT_ERR": _sticky_err, "AGENT_NOISE": "err"})
    check("REQ-594a(final re-review a): agent == null path ignores agent lines (no sticky check), argv without agent mounts",
          (rr.stdout.strip(), "agent neutralization failed" in rr.stderr, [x for x in argv if "bbtg-agent" in x]), ("EXIT=0 OK=true", False, []))
    rr, argv, cfg_text = inv_launch("T17", "com.x.Y#m", {"LOCK_CFG": "1"})
    inv_cfg_dir.chmod(0o755)
    rec17 = json.loads((runs / "T17.json").read_text()) if (runs / "T17.json").exists() else {}
    check("REQ-522a(final #2): InvokeLauncher cfg delete failure → WARN + run record leak:true, Result kept (EXIT=0 OK=true)",
          (rr.stdout.strip(), "WARN agent 설정 삭제 실패" in rr.stderr, rec17.get("leak"), rec17.get("state"), rr.returncode),
          ("EXIT=0 OK=true", True, True, "EXITED", 0))
    rr, argv, cfg_text = inv_launch("T18", "com.x.Y#m", {"LOCK_CFG": "1", "NO_LINE": "1"})
    inv_cfg_dir.chmod(0o755)
    check("REQ-522a(final #2): cfg delete failure does not mask the original exception (호출기 미기동 stays primary)",
          ("AssertionError: 호출기 미기동" in rr.stderr, [l.split(":", 1)[0] for l in rr.stderr.splitlines() if l.startswith("Exception in thread")],
           "WARN agent 설정 삭제 실패" in rr.stderr,
           json.loads((runs / "T18.json").read_text()).get("leak") if (runs / "T18.json").exists() else None),
          (True, ['Exception in thread "main" java.lang.AssertionError'], True, True))
    for f in inv_cfg_dir.glob("*.properties"):
        f.unlink()

    # ---------- REQ-116 / 115 / 129 / 127a / cron 교차: LauncherProbe ----------
    cron_cases = parity_cases()                                                            # REQ-162f: Python selftest 와 같은 파일
    cron_file = PARITY_CASES
    plog = _WORK / "probe-docker.log"
    bm_probe = write_json("bm-probe.json", {"trigger": {"kind": "cron", "overrides": ["--app.settle.cron=${FIRE_CRON}"]}, "coexisting": []})
    rr = java([PKG + ".LauncherProbe", str(bm_probe), str(cron_file)], env={"FAKE_DOCKER_LOG": str(plog)},
              props=base_props + ["-Dtest.batch.launch-argv=" + json.dumps([FAKE, "compose", "-f", "x.yml", "run", "--rm"])], timeout=120)
    pv = rvals(rr.stdout)
    if "=== END" not in rr.stdout:
        check("LauncherProbe 완주", (rr.returncode, rr.stderr[-1500:]), (0, ""))
    log_text = plog.read_text(encoding="utf-8") if plog.exists() else ""

    def between(a, b):
        return log_text.split("## " + a + "\n", 1)[-1].split("## " + b + "\n", 1)[0].splitlines() if ("## " + a) in log_text else []
    cyc = between("cycle", "second-stop")
    idx = lambda pred: next((i for i, l in enumerate(cyc) if pred(l)), -1)  # noqa: E731
    i_r, i_s, i_m = idx(lambda l: l.startswith("compose") and " run -d --name bbtg-R1-T1 " in l), idx(lambda l: l == "stop -t 10 bbtg-R1-T1"), idx(lambda l: l == "rm -f bbtg-R1-T1")
    check("REQ-116a: compose … run -d --name … -e TZ=UTC … scheduled --app.settle.cron=… (--rm 없음)",
          (i_r >= 0, " -e TZ=UTC " in (cyc[i_r] if i_r >= 0 else ""), " --rm" in (cyc[i_r] if i_r >= 0 else " --rm"), " scheduled --app.settle.cron=" in (cyc[i_r] if i_r >= 0 else "")),
          (True, True, False, True))
    check("REQ-116b: stop -t 10 → rm -f 순서", (i_r < i_s < i_m, i_s >= 0), (True, True))
    check("REQ-116c: 두 번째 stop/close → docker 호출 0회", between("second-stop", "end-cycle"), [])
    rec1 = json.loads((runs / "T1.json").read_text()) if (runs / "T1.json").exists() else {}
    check("REQ-116b: run record state STOPPED + exec_bytes", (rec1.get("state"), "exec_bytes" in rec1, rec1.get("container")), ("STOPPED", True, "bbtg-R1-T1"))
    check("REQ-116: awaitLog 가 Started 줄 반환 (진단용)", pv.get("116.awaitLog"), "Started App in 3.2 seconds")
    check("REQ-115a: 2초 뒤 카운트 변화 → awaitDb 통과", 1500 <= int(pv.get("115a.elapsedMs", "0")) < 6000, True)
    msg = pv.get("115b.message", "")
    check("REQ-115b: 타임아웃 → 스케줄 미발화 + fireAt·allowance·timeout",
          ("스케줄 미발화" in msg, "fireAt=" in msg, "allowance=5s" in msg, "timeout=1s" in msg), (True, True, True, True))
    check("REQ-115c: 실측 기동 3.2s + allowance 를 ≥ 7s 로", ("실측 기동 3.2s" in msg, "allowance 를 ≥ 7s 로" in msg), (True, True))
    tmo = between("timeout", "after-timeout")
    check("REQ-115b: 타임아웃 시 stop() 호출(logs → inspect → stop → inspect → rm)", [l.split()[0] for l in tmo if not l.startswith("compose")], ["logs", "inspect", "stop", "inspect", "rm"])
    check("REQ-116c: stop 뒤 close() → docker 0회", between("after-timeout", "end-timeout"), [])
    check("REQ-123: InvokeLauncher.awaitDb(정적) 1초 뒤 카운트 변화 통과", 700 <= int(pv.get("asyncAwait.elapsedMs", "0")) < 5000, True)
    check("REQ-123: InvokeLauncher.awaitDb 타임아웃 → 비동기 미완료 + docker 0회",
          (pv.get("asyncAwait.timeout", "").startswith("비동기 미완료:"), between("invoke-await", "end-invoke-await")), (True, []))
    check("REQ-129a: awaitTriggerRow WAITING 행 통과", pv.get("129a.found"), "true")
    rf = between("record-fail", "end-record-fail")
    check("Fix1-6: 기동 뒤 run record 기록 실패 → stop + rm -f 후 IOException",
          (pv.get("recordFail"), any(l == "stop -t 10 bbtg-R1-T7" for l in rf), any(l == "rm -f bbtg-R1-T7" for l in rf)), ("IOException", True, True))
    check("REQ-129a: 타임아웃 → QRTZ_TRIGGERS 에 … 행 없음", pv.get("129a.timeout", "").startswith("QRTZ_TRIGGERS 에 reports.missing 행 없음"), True)
    check("REQ-129b: nudgeTrigger 0행 → 3회째 성공 + NEXT_FIRE_TIME 갱신", (pv.get("129b.updated"), pv.get("129b.attempt"), pv.get("129b.nextFireSet")), ("1", "3", "1"))
    check("REQ-129: firedTriggers", pv.get("129.fired"), "[nightly]")
    check("REQ-127a: parseInvoke error/exception/message/durationMs", (pv.get("127a.error"), pv.get("127a.exception"), pv.get("127a.message"), pv.get("127a.durationMs")),
          ("true", "X", "boom", "12"))
    check("REQ-127a: parseInvoke async/drainedMs", pv.get("127a.async"), "true,true,250")
    java_cron = [pv.get("cron.%d" % k) for k in range(len(cron_cases))]
    check("REQ-162f·534a: CronEval unix/cron4j rows = table",
          ([(c, d, n, e, j) for (c, d, n, z, e), j in zip(cron_cases, java_cron) if d in ("unix", "cron4j") and j != e], sum(1 for r in cron_cases if r[1] in ("unix", "cron4j")) >= 14), ([], True))
    java_fire = [pv.get("fire.%d" % k) for k in range(len(fire_cases()))]
    check("REQ-534a: Java FIRE rows = table (ceilToMinute/oneShotUnixCron/fireTime)",
          ([(r, j) for r, j in zip(fire_cases(), java_fire) if j != "|".join(r[4:7])], len(java_fire) >= 12), ([], True))
    check("REQ-162f: CronEval ↔ 교차 표(cron_parity_cases.txt) 전 행 일치 — Python 쪽은 common_lib selftest 가 같은 표로 검사",
          [(c, d, n, e, j) for (c, d, n, z, e), j in zip(cron_cases, java_cron) if j != e], [])
    check("REQ-162f: CronEval ↔ cron_eval 직접 교차 (같은 입력 → 같은 출력)",
          [(c, d, j, evaluate_case(c, d, n, z)) for (c, d, n, z, e), j in zip(cron_cases, java_cron) if j != evaluate_case(c, d, n, z)], [])
    check("REQ-162: 교차 표에 NONE·UNSUPPORTED·발화 시각이 모두 포함",
          (len(cron_cases) >= 40, "NONE" in java_cron, "UNSUPPORTED" in java_cron, sum(1 for v in java_cron if (v or "")[:2] == "20") >= 25), (True, True, True, True))
    orc = java([PKG + ".CronOracle", str(PARITY_CASES)], timeout=120)
    ov = rvals(orc.stdout)
    if "=== END" not in orc.stdout:
        check("CronOracle 완주", (orc.returncode, orc.stderr[-1500:]), (0, ""))
    check("REQ-162f: 교차 표 기대값 = 실제 Spring/Quartz CronExpression (UNSUPPORTED 행·unix/cron4j DOM+DOW OR 행 제외)",
          [(c, d, n, e, ov.get("oracle.%d" % k)) for k, (c, d, n, z, e) in enumerate(cron_cases)
           if e != "UNSUPPORTED" and ov.get("oracle.%d" % k) != "SKIP" and (ov.get("oracle.%d" % k) or "").replace(".000Z", "Z") != e], [])
    def _spring_skip(r):                                                                  # unix OR 행·요일 */n 행 (CronOracle 의 SKIP 규칙)
        f5 = r[0].split()
        return r[1] in ("unix", "cron4j") and len(f5) == 5 and ((r[1] == "unix" and f5[2][0] != "*" and f5[4][0] != "*") or (f5[4][0] == "*" and "/" in f5[4]))
    check("REQ-162f·534a: unix/cron4j 오라클 대조 행 수 (unix DOM+DOW OR 행·요일 */n 행만 SKIP, cron4j AND 행은 대조)",
          (sum(1 for k, r in enumerate(cron_cases) if r[1] in ("unix", "cron4j") and r[4] != "UNSUPPORTED" and ov.get("oracle.%d" % k) not in (None, "SKIP")),
           sorted((r[1], r[0]) for k, r in enumerate(cron_cases) if ov.get("oracle.%d" % k) == "SKIP")),
          (sum(1 for r in cron_cases if r[1] in ("unix", "cron4j") and r[4] != "UNSUPPORTED" and not _spring_skip(r)),
           sorted((r[1], r[0]) for r in cron_cases if r[1] in ("unix", "cron4j") and len(r[0].split()) == 5 and "|" not in r[0] and "L" not in r[0] and "?" not in r[0] and _spring_skip(r))))
    cron4j_and = [(r[0], ov.get("oracle.%d" % k), r[4]) for k, r in enumerate(cron_cases) if r[1] == "cron4j" and r[0] == "0 3 13 * 5"]
    check("REQ-534a: cron4j DOM+DOW AND 행은 Spring(AND) 오라클과 일치", (len(cron4j_and), [x for x in cron4j_and if (x[1] or "").replace(".000Z", "Z") != x[2]]), (3, []))
    # R4-c: 실제 라이브러리 대조 — unix = cron-utils 9.2.1 CronType.UNIX ExecutionTime, cron4j = cron4j 2.2.5 SchedulingPattern.match.
    # 4c Task 9 가 필수화: jar 가 ~/.m2 에 없으면 mvn dependency:get 을 시도하고, 그래도 없으면 SKIP 이 아니라 FAIL 이다.
    libs = _find_cron_libs()
    check("REQ-534a: cron-utils 9.2.1 / cron4j 2.2.5 jars available for the real-library oracle (~/.m2 or mvn dependency:get) — required, no SKIP",
          libs is not None, True)
    if libs is not None:
        lib_cp = os.pathsep.join([CP, libs])
        lib_dest = _WORK / "libclasses"
        lib_dest.mkdir(exist_ok=True)
        lc = _javac8(lib_cp + os.pathsep + str(_WORK / "classes"), lib_dest, [SUPPORT / "LibOracle.java"])
        check("LibOracle 컴파일", (lc.returncode, lc.stderr[-800:]), (0, ""))
        lo = subprocess.run([JAVA, "-Dfile.encoding=UTF-8", "-cp", os.pathsep.join([str(lib_dest), lib_cp]), PKG + ".LibOracle", str(PARITY_CASES)], capture_output=True, text=True, timeout=300)
        lv = rvals(lo.stdout)
        if "=== END" not in lo.stdout:
            check("LibOracle 완주", (lo.returncode, lo.stderr[-1500:]), (0, ""))
        lib_rows = [(k, r) for k, r in enumerate(cron_cases) if r[1] in ("unix", "cron4j")]
        mism = []
        for k, (c, d, n, z, e) in lib_rows:
            got = lv.get("lib.%d" % k, "")
            got = got.replace(".000Z", "Z")
            if got.startswith("ERROR") or not got:
                if e != "UNSUPPORTED":                                              # 라이브러리가 거부하는 식은 평가기도 Unsupported 여야 한다
                    mism.append((c, d, e, got))
            elif e != "UNSUPPORTED" and got != e:                                   # 평가기만 보수적으로 거부(UNSUPPORTED)하는 것은 허용
                mism.append((c, d, e, got))
        check("REQ-534a: unix/cron4j rows = real libraries (cron-utils 9.2.1 UNIX · cron4j 2.2.5)", (mism, len(lib_rows) >= 20), ([], True))
        dom_dow = [(c, d, n, e, lv.get("lib.%d" % k, "").replace(".000Z", "Z")) for k, (c, d, n, z, e) in lib_rows
                   if len(c.split()) == 5 and c.split()[2] not in ("*", "?") and c.split()[4] not in ("*", "?")]
        check("REQ-534a: unix/cron4j DOM+DOW parity rows vs real cron-utils UNIX ExecutionTime and cron4j SchedulingPattern",
              (sorted({d for c, d, n, e, g in dom_dow}), len(dom_dow) >= 6, [r for r in dom_dow if r[3] != r[4]]), (["cron4j", "unix"], True, []))
    check("REQ-534a: unix FIRE cron fires at fireAt per Spring CronExpression oracle",
          [(r, ov.get("fire.%d" % k)) for k, r in enumerate(fire_cases()) if r[2] == "minute" and ov.get("fire.%d" % k) != r[4]],
          [])
    check("REQ-534a: FIRE 오라클 행 수 (minute 행 전부 대조)",
          sum(1 for k, r in enumerate(fire_cases()) if r[2] == "minute" and ov.get("fire.%d" % k) == r[4]), sum(1 for r in fire_cases() if r[2] == "minute"))

    # ---------- 4a F6a: startResident / awaitEffect (REQ-522, 532, 542a, 553) ----------
    bm_resident = write_json("heartbeat-runner-run.json", {"kind": "resident_loop", "trigger": {"kind": "resident.loop", "overrides": ["--app.cleanup.cron=-"]},
                                                          "observe": {"window_s": 60}, "coexisting": []})
    props_res = base_props + ["-Dtest.batch.launch-argv=" + json.dumps([FAKE, "compose", "-f", "x.yml", "run", "--rm"])]

    def _resident(scenario, extra_env=None, bm=None, own_run_dir=False):
        """ResidentProbe <scenario> <batch-map.json> 를 가짜 docker 로 실행 → (rc, stdout, stderr, docker 로그 줄).
        own_run_dir: 병렬 실행용 — 실행 기록(runs/T1.json)을 시나리오 전용 디렉터리에 쓴다(같은 파일 원자 교체 경쟁 방지)."""
        plog = Path(tempfile.mkdtemp()) / "docker.log"
        env = {"FAKE_DOCKER_LOG": str(plog), **(extra_env or {})}
        props = props_res + (["-Dtest.batch.run-dir=" + str(plog.parent / "runs")] if own_run_dir else [])
        rr = java([PKG + ".ResidentProbe", scenario, str(bm or bm_resident)], env=env, timeout=120, props=props)
        return rr.returncode, rr.stdout, rr.stderr, (plog.read_text(encoding="utf-8").splitlines() if plog.exists() else [])

    rc_o, out_o, err_o, log_o = _resident("observed")
    rv = rvals(out_o)
    check("REQ-532a: 상주형 fireAt 은 null (발화 시각 없음 — S-I14)", rv.get("fireAt"), "null")
    check("REQ-525b: Boot startResident readyAt = startedAt + 기동 allowance(상한, 리터럴 10s) — assertFiredWithin 구간용", rv.get("bootReadyDeltaMs"), "10000")
    rec = json.loads((runs / "T1.json").read_text()) if (runs / "T1.json").exists() else {}
    runl = next((l for l in log_o if l.startswith("compose") and " run -d " in l), "")
    check("REQ-532a: 기준값은 기동 직전 값, 증가분이 보이면 반환", (rv.get("baseline"), rv.get("seen"), rv.get("end"), err_o[-300:] if rc_o else ""), ("1", "2", "ok", ""))
    check("REQ-532a: 실행 인자 — batch-map 무력화 인자 + 테스트 스키마 URL, 발화 시각 치환 없음",
          ((runl + " ").count(" --app.cleanup.cron=- "), "--spring.datasource.url=jdbc:h2:mem:x" in runl, "${FIRE" in runl, " --rm" in runl), (1, True, False, False))
    check("REQ-522a: 정지 = stop -t 10 → rm -f, 기록 STOPPED·forced=false·leak=false",
          ("stop -t 10 bbtg-R1-T1" in log_o, rec.get("state"), rec.get("forced"), rec.get("leak")), (True, "STOPPED", False, False))
    rc_e, out_e, err_e, log_e = _resident("exited", {"FAKE_DOCKER_INSPECT": "exited 1"})
    rv = rvals(out_e)
    # 4d Task 23 보안 리뷰: ScheduledLauncher 의 모든 로그 꼬리·run record 는 클래스 redact(비밀 리터럴 → *** 후 BatchLauncher.redact)를 거친다 —
    # BatchLauncher.redact 직접 호출은 redact() 본문 한 곳뿐 ('SUT exited before effect' 와 정지 기록이 우회하던 결함; 비 Boot 비밀은 startNonBoot 가 싣는다)
    _sl_src = (_SKILL / "templates" / "ScheduledLauncher.java").read_text(encoding="utf-8")
    check("REQ-523a: ScheduledLauncher calls BatchLauncher.redact( only inside its own redact() (no bypass of BBTG_SCHED_SECRET_VALUES masking)",
          (_sl_src.count("BatchLauncher.redact("), "return BatchLauncher.redact(masked);" in _sl_src), (1, True))
    check("REQ-522b: SUT 조기 종료 경로 — close() 전에 awaitEffect 가 스스로 stop (리뷰 #2)", rv.get("stoppedBeforeClose"), "true")
    check("REQ-553a: SUT 가 먼저 죽으면 첫 폴링에서 'SUT exited before effect' (Review Focus 4)",
          (rv.get("error", "").startswith("SUT exited before effect (exit 1)"), int(rv.get("elapsed_ms", "99999")) < 5000), (True, True))
    _rc_x, out_x, _err_x, _log_x = _resident("exitedafter", {"FAKE_DOCKER_INSPECT": "exited 1"})
    rv = rvals(out_x)
    check("REQ-536d: effect written then SUT exited (failureStops shape) → awaitEffect returns the observed count, no 'SUT exited before effect', not stopped before close",
          (rv.get("seen"), rv.get("error"), rv.get("stoppedBeforeClose")), ("2", "none", "false"))
    rc_t, out_t, err_t, log_t = _resident("timeout")
    check("REQ-532c: 창 안에 효과 없음 → 'resident effect not observed within'",
          bool(re.fullmatch(r"resident effect not observed within 2s \(allowance \d+s\): observed=0", rvals(out_t).get("error", ""))), True)
    check("REQ-522b: 실패 경로에서도 정지(stop → rm)", ("stop -t 10 bbtg-R1-T1" in log_t, "rm -f bbtg-R1-T1" in log_t), (True, True))
    # fix wave A (task-18 #1, 원장 2026-10-23): 주기 재정의(periodShrink)를 줬는데 창 안 효과가 1 ≤ n < min(≥2) 이면 런처가 'override not effective' 로 분류한다
    bm_period = write_json("period-resident.json", {"kind": "executor_task", "trigger": {"kind": "executor.externalized", "overrides": [],
                                                                                         "period_override": "--app.period.ms=${PERIOD_MS}"},
                                                    "observe": {"window_s": 60}, "coexisting": []})
    bm_loop = write_json("period-loop.json", {"kind": "resident_loop", "trigger": {"kind": "resident.loop", "overrides": []},
                                              "loop": {"period": {"source": {"key": "app.period.ms", "default": 600000}}}, "observe": {"window_s": 60}, "coexisting": []})
    import concurrent.futures as _cf                                                    # 각 시나리오는 allowance(10s)+창(2s)을 기다린다 — 스위트 120초 상한 안에 두려고 병렬
    with _cf.ThreadPoolExecutor(max_workers=4) as _pool:
        _pa = {k: _pool.submit(_resident, s, None, b, True) for k, (s, b) in
               {"partial": ("partial", bm_period), "partialzero": ("partialzero", bm_period), "slow": ("slow", bm_period), "loop": ("partial", bm_loop)}.items()}
        _pa = {k: f.result() for k, f in _pa.items()}
    rv = rvals(_pa["partial"][1])
    check("REQ-525b(fix wave A): period override + 1 of 2 effects → 'override not effective: only 1 of 2 effects within 2s' (launcher-owned), stopped",
          (bool(re.match(r"override not effective: only 1 of 2 effects within 2s \(allowance \d+s\) — period override not applied\? \(--app\.period\.ms=500\)$",
                         rv.get("error", ""))), rv.get("stoppedBeforeClose")), (True, "true"))
    rv = rvals(_pa["partialzero"][1])
    check("REQ-532c(fix wave A): period override + 0 effects → still 'resident effect not observed' (observed=0)",
          bool(re.fullmatch(r"resident effect not observed within 2s \(allowance \d+s\): observed=0", rv.get("error", ""))), True)
    rv = rvals(_pa["slow"][1])
    check("REQ-532c(fix wave A): slow app — min 2, 1 effect, no period override → stays 'resident effect not observed' (observed=1)",
          bool(re.fullmatch(r"resident effect not observed within 2s \(allowance \d+s\): observed=1", rv.get("error", ""))), True)
    rv = rvals(_pa["loop"][1])
    check("REQ-525b(fix wave A): F6a loop.period.source.key counts as the period key too",
          rv.get("error", "").startswith("override not effective: only 1 of 2 effects within 2s"), True)
    check("REQ-522b: 시한 초과 경로 — close() 전에 awaitEffect 가 스스로 stop (리뷰 #2)", rvals(out_t).get("stoppedBeforeClose"), "true")
    _resident("observed", {"FAKE_DOCKER_INSPECT_AFTER_STOP": "exited 137"})
    rec = json.loads((runs / "T1.json").read_text()) if (runs / "T1.json").exists() else {}
    check("REQ-522a: SIGTERM 유예(10초) 안에 안 끝나 SIGKILL(137) → forced=true", rec.get("forced"), True)
    # 리뷰 #4: forced = 정지 전 running 이었고 (stop 대기 초과 또는 정지 후에도 running 또는 정지 후 137)
    _resident("observed", {"FAKE_DOCKER_INSPECT_AFTER_STOP": "running 0"})
    rec = json.loads((runs / "T1.json").read_text()) if (runs / "T1.json").exists() else {}
    check("REQ-522a: docker stop 뒤에도 running(rm -f 가 SIGKILL) → forced=true (리뷰 #4)", rec.get("forced"), True)
    _resident("exited", {"FAKE_DOCKER_INSPECT": "exited 137"})
    rec = json.loads((runs / "T1.json").read_text()) if (runs / "T1.json").exists() else {}
    check("REQ-522a: SUT 가 스스로 137(OOM 등)로 끝남 — 정지 전 이미 exited → forced=false (리뷰 #4)", (rec.get("state"), rec.get("forced")), ("STOPPED", False))
    # 리뷰 #1: rm -f 실패 → 1회 재시도 → 그래도 실패면 TIMEOUT + leak=true
    _rc_l, _out_l, _err_l, log_l = _resident("observed", {"FAKE_DOCKER_RM_EXIT": "1"})
    rec = json.loads((runs / "T1.json").read_text()) if (runs / "T1.json").exists() else {}
    check("REQ-522a: rm -f 2회(1회 재시도) 모두 실패 → state=TIMEOUT·leak=true (리뷰 #1)",
          (log_l.count("rm -f bbtg-R1-T1"), rec.get("state"), rec.get("leak")), (2, "TIMEOUT", True))
    # 리뷰 #7: 호출자 extraArgs 의 datasource URL 은 거부 (Boot 가 중복 옵션을 'a,b' 로 합친다)
    _rc_d, out_d, _err_d, log_d = _resident("dupurl")
    check("REQ-532a: extraArgs 의 --spring.datasource.url= 거부, docker run 0회 (리뷰 #7)",
          ("--spring.datasource.url=" in rvals(out_d).get("error", ""), any(" run -d " in l for l in log_d)), (True, False))
    # 리뷰 #8: 관측 창이 batch-map observe.window_s 를 넘으면 거부 (가드 창이 관측을 덮도록)
    rv = rvals(_resident("longwindow")[1])
    check("REQ-542a: awaitEffect window(61s) > observe.window_s(60s) → IllegalArgumentException (리뷰 #8)",
          ("observe.window_s" in rv.get("error", ""), int(rv.get("elapsed_ms", "99999")) < 5000), (True, True))
    # 리뷰 #3: wiremock 효과 수 — path_suffix 가 있으면 접미까지 거른다 ({var} → [^/]+, 나머지는 리터럴)
    rv = rvals(java([PKG + ".ResidentProbe", "wiremock", "-"], timeout=60).stdout)
    check("REQ-532a: wiremock 수 — 접미 일치·{var}·불일치·정규식 이스케이프·접미 없음(접두만) (리뷰 #3)",
          (rv.get("wm.suffix"), rv.get("wm.var"), rv.get("wm.nomatch"), rv.get("wm.escaped"), rv.get("wm.prefixPost"), rv.get("wm.prefixAny"), rv.get("end")),
          ("2", "1", "0", "0", "3", "4", "ok"))
    # 리뷰 #5: Effect 표 식별자·predicate 형식 검사 (fail closed)
    rv = rvals(java([PKG + ".ResidentProbe", "effects", "-"], timeout=60).stdout)
    check("REQ-532a: Effect.dbWrite — 식별자 형식·';' '--' '/*' 거부 (리뷰 #5)",
          [rv.get("ef." + k) for k in ("plain", "qualified", "space", "inject", "nulltable", "semi", "dash", "block")],
          ["ok:SELECT COUNT(*) FROM heartbeat", "ok:SELECT COUNT(*) FROM app.heartbeat WHERE id > 0"] + ["IllegalArgumentException"] * 6)
    rv = rvals(_resident("awaitdb")[1])
    check("REQ-532a: fireAt == null 소비처(awaitDb 미발화 메시지)가 NPE 없이 n/a(resident) 표기 (S-I14)",
          (rv.get("error", "").startswith("스케줄 미발화: fireAt=n/a(resident) "), rv.get("end")), (True, "ok"))
    bm_guard = write_json("guard-resident.json", {"kind": "resident_loop", "trigger": {"kind": "resident.loop", "overrides": []}, "observe": {"window_s": 60},
                                                  "coexisting": [{"name": "a.X#m", "cron": "*/10 * * * * *", "zone": "UTC", "cron_dialect": "spring", "trigger": "scheduled.hardcoded"}]})
    rc_g, out_g, err_g, log_g = _resident("observed", bm=bm_guard)
    check("REQ-542a: 동거 하드코딩 cron 이 창 안이면 기동 전에 실패 (docker run 0회)", ("동거 하드코딩 cron" in (out_g + err_g), any(" run -d " in l for l in log_g)), (True, False))
    # Task 19 (E2E-F10 forms-mixed StatsPoller 실측): cohabitants_uncontrolled(효과가 겹치지 않아 실행을 허용한 무력화 불가 동거)의 하드코딩 cron 은 가드 대상이 아니다
    bm_unc = write_json("guard-resident-unc.json", {"kind": "executor_task", "trigger": {"kind": "executor.hardcoded", "overrides": []}, "observe": {"window_s": 60},
                                                    "coexisting": [{"name": "a.X#m", "cron": "*/10 * * * * *", "zone": "UTC", "cron_dialect": "spring", "trigger": "scheduled.hardcoded"},
                                                                   {"name": "a.Y#n", "cron": "0 0 3 * * *", "zone": "UTC", "cron_dialect": "spring", "trigger": "scheduled.hardcoded"}],
                                                    "cohabitants_uncontrolled": ["a.X#m"]})
    _fixed_now = {"BBTG_NOW": "2026-10-17T09:00:00Z"}                                    # fix wave D (task-19 #4): 시각 고정 — a.Y#n(03:00)이 창 밖임이 실행 시각과 무관
    rc_u, out_u, err_u, log_u = _resident("observed", _fixed_now, bm=bm_unc)
    check("REQ-542c: cohabitants_uncontrolled 의 하드코딩 cron 은 창 안이어도 가드하지 않음 (docker run ≥ 1, 가드 메시지 없음)",
          ("동거 하드코딩 cron" in (out_u + err_u), any(" run -d " in l for l in log_u)), (False, True))
    # fix wave D (task-19 #1): 선택성 — uncontrolled 는 창 밖 a.Y#n 뿐이고, 창 안 a.X#m 은 uncontrolled 가 아니다 → 가드가 a.X#m 에서 막는다
    # (uncontrolled 가 하나라도 있으면 가드 전체를 건너뛰는 변이를 잡는다)
    bm_sel = write_json("guard-resident-sel.json", dict(json.loads(bm_unc.read_text(encoding="utf-8")), cohabitants_uncontrolled=["a.Y#n"]))
    rc_s, out_s, err_s, log_s = _resident("observed", _fixed_now, bm=bm_sel)
    check("REQ-542c: 가드 선택성 — 창 안 비 uncontrolled 동거(a.X#m)는 uncontrolled(a.Y#n)가 있어도 가드 (메시지에 a.X#m, docker run 0회)",
          ("동거 하드코딩 cron a.X#m" in (out_s + err_s), any(" run -d " in l for l in log_s)), (True, False))
    _nonboot_checks(base_props, runs, _resident)
    _t11_finish(t11)

    # ---------- 최종 리뷰 #11: SchemaDb·TestSchema 는 1차 Db 없이 자립 (프로젝트 고유 Db 재사용과 무관) ----------
    solo = _WORK / "solo-src"
    solo.mkdir(exist_ok=True)
    for n in ("SchemaDb", "TestSchema"):
        (solo / (n + ".java")).write_text((COMMON_TEMPLATES / (n + ".java")).read_text(encoding="utf-8").replace("${PACKAGE}", PKG), encoding="utf-8")
    sc = _javac8("", _WORK / "solo-classes", [solo / "SchemaDb.java", solo / "TestSchema.java"], timeout=120)
    check("Final#11: SchemaDb·TestSchema 만으로 컴파일 (Db 의존 없음)", (sc.returncode, sc.stderr[-600:]), (0, ""))

    # ---------- REQ-130 / 131 / 136: TestSchema ----------
    h2_props = ["-Dtest.schema.dialect=h2", "-Dtest.schema.grant=false", "-Dtest.db.user=sa", "-Dtest.db.password=", "-Dtest.db.admin.user=sa",
                "-Dtest.db.admin.password=", "-Dtest.schema.base=settledb"]
    crash_db = "jdbc:h2:file:%s;MODE=MySQL;DATABASE_TO_UPPER=false;FILE_LOCK=NO" % (_WORK / "crashdb")
    reg_crash = _WORK / "reg-crash.txt"
    proc = subprocess.Popen([JAVA, "-cp", CP] + h2_props + ["-Dtest.db.url=" + crash_db, "-Dtest.schema.registry=" + str(reg_crash),
                                                           "-Dtest.schema.pause-before-create-ms=3000", PKG + ".SchemaProbe", "--create", "T20"],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    deadline = time.time() + 30
    while time.time() < deadline and not (reg_crash.exists() and reg_crash.read_text().strip()):
        time.sleep(0.05)
    proc.kill()                                                                             # destroyForcibly 와 같은 SIGKILL
    proc.communicate(timeout=30)
    ex = java([PKG + ".SchemaProbe", "--exists", "settledb_T20"], props=h2_props + ["-Dtest.db.url=" + crash_db])
    check("REQ-130a: 크래시 — 예약 '+' 직후 kill → 레지스트리 '+' 만, 스키마 없음",
          (reg_crash.read_text().splitlines() if reg_crash.exists() else None, rvals(ex.stdout).get("exists")), (["+settledb_T20"], "false"))
    reg_fail = _WORK / "reg-fail.txt"
    fl = java([PKG + ".SchemaProbe", "--create", "T21"], props=h2_props + ["-Dtest.db.url=" + crash_db, "-Dtest.db.admin.url=jdbc:h2:tcp://127.0.0.1:1/x",
                                                                          "-Dtest.schema.connect-timeout-ms=0", "-Dtest.schema.registry=" + str(reg_fail)])
    check("REQ-130a: 일반 실패(끊어진 admin URL) → '+','-' 쌍 + 예외",
          (reg_fail.read_text().splitlines() if reg_fail.exists() else None, "SQL" in rvals(fl.stdout).get("failed", "") or "Jdbc" in rvals(fl.stdout).get("failed", "")),
          (["+settledb_T21", "-settledb_T21"], True))
    reg_int = _WORK / "reg-int.txt"
    ir = java([PKG + ".SchemaProbe", "--interrupt", "T22"], props=h2_props + ["-Dtest.db.url=" + crash_db, "-Dtest.schema.registry=" + str(reg_int),
                                                                             "-Dtest.schema.pause-before-create-ms=5000"])
    check("Fix1-7: '+' 뒤 pause 중 InterruptedException → '-' 도 기록 + 예외 전파",
          (reg_int.read_text().splitlines() if reg_int.exists() else None, rvals(ir.stdout).get("interrupt")), (["+settledb_T22", "-settledb_T22"], "InterruptedException"))
    suite_db = "jdbc:h2:mem:suite;MODE=MySQL;DATABASE_TO_UPPER=false;DB_CLOSE_DELAY=-1"
    sw = _WORK / "suite"
    sw.mkdir()
    su = java([PKG + ".SchemaProbe", "--suite", str(sw)], timeout=180,
              props=h2_props + ["-Dtest.db.url=" + suite_db, "-Dtest.schema.trace=true", "-Dtest.schema.container-url=jdbc:mysql://db:3306/settledb"])
    sv = rvals(su.stdout)
    if "131a.residual" not in sv:
        check("SchemaProbe --suite 완주", (su.returncode, su.stderr[-1500:]), (0, ""))
    seg_b = su.stdout.split("--- b\n", 1)[-1].split("--- c\n", 1)[0]
    trace_b = [l[len("TestSchema: "):].split(" /")[0].split(" (")[0] for l in seg_b.splitlines() if l.startswith("TestSchema: ")]
    check("REQ-130b: CREATE → GRANT(비활성 생략 로그) → DDL 순서", trace_b, ["CREATE settledb_T10", "GRANT skipped", "DDL", "DDL"])
    check("REQ-130b: DDL 적용 (문자열 리터럴 안 ';' 보존)", sv.get("b.ordersRows"), "1")
    check("REQ-130e: containerJdbcUrl → jdbc:mysql://db:3306/<schema>?connectionTimeZone=UTC", sv.get("b.containerUrl"), "jdbc:mysql://db:3306/settledb_T10?connectionTimeZone=UTC")
    check("REQ-130e: H2 hostJdbcUrl → ;SCHEMA=<schema>", sv.get("b.hostUrl"), suite_db + ";SCHEMA=settledb_T10")
    check("REQ-130: close() → DROP + '-' (레지스트리 +/- 쌍)", (sv.get("b.existsAfterClose"), sv.get("b.registry")), ("false", "+settledb_T10|-settledb_T10"))
    seg_c = su.stdout.split("--- c\n", 1)[-1].split("--- d\n", 1)[0]
    check("REQ-130c: 깨진 DDL → DROP IF EXISTS(보상) + '-' + 예외",
          (sv.get("c.thrown") not in (None, "none"), "TestSchema: compensate DROP settledb_T11" in seg_c, sv.get("c.exists"), sv.get("c.registry")),
          (True, True, "false", "+settledb_T11|-settledb_T11"))
    check("REQ-130d: app_migration → 업무 DDL 건너뜀, shedlock 만", (sv.get("d.orders"), sv.get("d.shedlock")), ("0", "1"))
    check("REQ-130h: app_migration 인프라 판정은 파일 이름만 (상위 디렉터리 quartz-settle 의 업무 DDL 제외, 01-spring-batch-schema 적용)",
          (sv.get("h.invoice"), sv.get("h.batch"), sv.get("h.shedlock")), ("0", "1", "1"))
    check("REQ-130g: 이미 존재하는 스키마(H2 90078) → DROP 후 재생성", (sv.get("g.created"), sv.get("g.leftover")), ("settledb_T13", "0"))
    check("REQ-131a: 8스레드 × 100회 create/drop → 1600줄(+800/-800)·잔존 ∅·찢어진 줄 0·오류 0",
          (sv.get("131a.lines"), sv.get("131a.plus"), sv.get("131a.minus"), sv.get("131a.residual"), sv.get("131a.torn"), sv.get("131a.errors")),
          ("1600", "800", "800", "0", "0", "0"))
    mu = rvals(java([PKG + ".SchemaProbe", "--mysql-units"]).stdout)
    check("REQ-130g: MySQL 은 1007 만 already-exists (HY000/1049 아님)", (mu.get("dialect"), mu.get("alreadyExists1049"), mu.get("alreadyExists1007")), ("mysql", "false", "true"))
    check("REQ-130e: hostJdbcUrl (MySQL 입력) DB명 치환 + &connectionTimeZone=UTC", mu.get("hostUrl"), "jdbc:mysql://localhost:13307/settledb_T1?useSSL=false&connectionTimeZone=UTC")
    check("REQ-130e: containerJdbcUrl (MySQL 입력)", mu.get("containerUrl"), "jdbc:mysql://db:3306/settledb_T1?connectionTimeZone=UTC")
    check("REQ-130e: 기존 TZ 파라미터는 유지", mu.get("keepTz"), "jdbc:mariadb://db:3306/settledb_T1?timezone=UTC")
    check("REQ-136a: base 55자 + tid 19자 → 길이 60, 접두 40자", (mu.get("nameLen"), mu.get("namePrefix40")), ("60", "true"))
    like = "x" * 40 + "\\_Tabcdefghij%"                                                       # run-scheduled-job 누수 검사 LIKE '<base>\_T<runId>%'
    like_rx = "^" + "".join(".*" if ch == "%" else re.escape(ch) for ch in like.replace("\\_", "\0")).replace("\\\0", "_").replace("\0", "_") + "$"
    check("REQ-136b: LIKE '<base40>\\_T<runId>%' 가 합성 이름과 일치 (_ 이스케이프)", (bool(re.match(like_rx, mu.get("name", ""))), "\\_" in like), (True, True))
    reg_two = _WORK / "reg-two.txt"
    procs = [subprocess.Popen([JAVA, "-cp", CP, "-Dtest.schema.registry=" + str(reg_two), PKG + ".RegistryProbe", "jvm%d" % n, "400"],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for n in (1, 2)]
    for p in procs:
        p.communicate(timeout=60)
    two = reg_two.read_text(encoding="utf-8").splitlines() if reg_two.exists() else []
    torn = [l for l in two if not re.fullmatch(r"[+-]jvm[12]_p{300}_\d+", l)]
    check("REQ-131b: 자식 JVM 2개 동시 append → 800줄, 찢어진 줄 0", (len(two), len(torn)), (800, 0))

    # ---------- REQ-120~123, 166: MinimalApp (SpringApplication.run + spring.main.sources) ----------
    ma = java([PKG + ".MinimalApp", "all"], timeout=240)
    seg = segments(ma.stdout)
    if "END" not in seg:
        check("MinimalApp 완주", (ma.returncode, ma.stderr[-2000:]), (0, ""))

    def s(name):
        return seg.get(name, ({}, []))
    rv, lines = s("noop")
    check("REQ-120a: @Scheduled(fixedDelay=100) + 오버라이드 3초 → 호출 0회", rv.get("ticks"), "0")
    check("REQ-166c: exit=false → 컨텍스트 유지 + 라인 출력", (rv.get("active"), rv.get("exit"), lines), ("true", "-1", ["BBTG_INVOKE target=none result=OK durationMs=0"]))
    rv, _l = s("ownScheduler")
    check("REQ-120b: SUT 자체 TaskScheduler 빈 → 기동 성공, TaskScheduler 빈 1개(오버라이드 미등록), 0회",
          (rv.get("schedulers"), rv.get("ownSchedulerBean"), rv.get("ticks")), ("1", "true", "0"))
    rv, _l = s("ownConfigurer")
    check("REQ-120c: 스캔된 SUT SchedulingConfigurer(setScheduler) 가 있어도 0회", (rv.get("configurerCalls"), rv.get("ticks")), ("1", "0"))
    rv, lines = s("tick")
    check("REQ-121b: 비-public @Scheduled 메서드 직접 호출 1회", rv.get("ticks"), "1")
    check("REQ-122a: 정상 → stdout 정확히 1줄 BBTG_INVOKE … result=OK durationMs=<n>",
          (len(lines), bool(re.fullmatch(r"BBTG_INVOKE target=bbtg\.selftest\.ScheduledTarget#tick result=OK durationMs=\d+", lines[0] if lines else ""))), (1, True))
    check("REQ-166a: exit=true + OK → 코드 0 (컨텍스트 닫힘)", (rv.get("exit"), rv.get("closed")), ("0", "true"))
    rv, _l = s("tx")
    check("REQ-121a: @Transactional CGLIB 프록시 → 1회 + 어드바이스(트랜잭션 활성)", (rv.get("runs"), rv.get("txRuns"), rv.get("exit")), ("1", "1", "0"))
    rv, _l = s("jdkProxy")
    check("REQ-121c: JDK 동적 프록시 → 인터페이스 메서드로 호출 + 어드바이스", (rv.get("greets"), rv.get("advice"), rv.get("exit")), ("1", "1", "0"))
    rv, _l = s("delay")
    check("REQ-121d: bbtg.invoke.delay-ms=500 → READY 후 ≥ 500ms 뒤 호출", (rv.get("work"), int(rv.get("delayMs", "0")) >= 500), ("1", True))
    rv, lines = s("noBean")
    check("REQ-121e: 빈 없는 FQN → exception=org.springframework.beans.factory.NoSuchBeanDefinitionException",
          ("result=ERROR" in "".join(lines), "exception=org.springframework.beans.factory.NoSuchBeanDefinitionException" in "".join(lines)), (True, True))
    check("REQ-166b: ERROR → 코드 1", rv.get("exit"), "1")
    rv, lines = s("noClass")
    check("REQ-121e: 오타 FQN → exception=java.lang.ClassNotFoundException (코드 1)", ("exception=java.lang.ClassNotFoundException" in "".join(lines), rv.get("exit")), (True, "1"))
    rv, _l = s("cglibHidden")
    check("REQ-121 보강: CGLIB 프록시 + 비공개 메서드 → getSingletonTarget 직접 호출(어드바이스 미실행)", (rv.get("hiddenRuns"), rv.get("hiddenTx"), rv.get("exit")), ("1", "0", "0"))
    rv, lines = s("jdkHidden")
    check("REQ-121g: JDK 프록시 + 인터페이스에 없는 메서드 → exception=MethodNotOnInterface", ("exception=MethodNotOnInterface" in "".join(lines), rv.get("secrets"), rv.get("exit")),
          (True, "0", "1"))
    rv, lines = s("boom")
    check("REQ-122b: IllegalStateException(boom) → result=ERROR exception=java.lang.IllegalStateException message=boom",
          (len(lines), bool(re.fullmatch(r"BBTG_INVOKE target=\S+ result=ERROR durationMs=\d+ exception=java\.lang\.IllegalStateException message=boom", lines[0] if lines else "")),
           rv.get("exit")), (1, True, "1"))
    rv, lines = s("async")
    check("REQ-123a: @Async 500ms 뒤 DB INSERT → exit 전에 완료", (rv.get("inserted"), rv.get("exit")), ("1", "0"))
    check("REQ-122c: @Async → async=true drainedMs=<n>", bool(re.search(r" async=true drainedMs=\d+$", lines[0] if lines else "")), True)
    rv, lines = s("asyncTimeout")
    check("REQ-123b: timeout-ms 1000 < 3초 작업 → exception=AsyncDrainTimeout 코드 1", ("exception=AsyncDrainTimeout" in "".join(lines), rv.get("exit")), (True, "1"))
    rv, _l = s("asyncChain")
    check("REQ-123c: ThreadPoolTaskExecutor + ThreadPoolTaskScheduler 모두 드레인", (rv.get("chained"), rv.get("exit")), ("1", "0"))
    rv, lines = s("asyncFuture")
    check("REQ-123d: CompletableFuture 반환 @Async → Future.get 대기", (rv.get("futures"), rv.get("exit"), "async=true" in "".join(lines)), ("1", "0", True))
    rv, lines = s("sideEffects")
    check("REQ-121f: Fix1-1 findBean 이 @Lazy·prototype·@RequestScope 빈을 만들지 않음 (호출 OK, 생성 카운터 0)",
          (rv.get("exit"), rv.get("work"), rv.get("lazy"), rv.get("proto"), rv.get("request"), rv.get("bootError")), ("0", "1", "0", "0", "0", None))
    rv, lines = s("dupNoPrimary")
    check("Fix1-1: 같은 타입 2개·primary 없음 → NoUniqueBeanDefinitionException (후보 이름 포함), 호출 0",
          ("exception=org.springframework.beans.factory.NoUniqueBeanDefinitionException" in "".join(lines), "dupA" in "".join(lines), rv.get("hits"), rv.get("exit")),
          (True, True, "{}", "1"))
    rv, lines = s("dupPrimary")
    check("Fix1-1: primary 빈 우선", (rv.get("hits"), rv.get("exit")), ("{b=1}", "0"))
    rv, lines = s("asyncIface")
    check("Fix1-2: JDK 프록시 @Async → 원본 메서드 기준 async=true + 드레인 완료",
          ("async=true" in "".join(lines), rv.get("done"), rv.get("exit")), (True, "1", "0"))
    rv, lines = s("asyncFutureFail")
    check("Fix1-2: 예외로 끝난 Future → exception=java.lang.IllegalStateException message=async boom",
          ("exception=java.lang.IllegalStateException message=async boom" in "".join(lines), rv.get("exit")), (True, "1"))
    rv, lines = s("periodic")
    check("Fix1-3: 주기 작업이 상주하는 ThreadPoolTaskScheduler 는 드레인을 막지 않음", (rv.get("inserted"), rv.get("exit"), "async=true" in "".join(lines)), ("1", "0", True))
    rv, lines = s("budget")
    check("Fix1-3: Future.get + 드레인이 timeout 하나를 공유 (600+700ms > 1000ms → AsyncDrainTimeout)",
          ("exception=AsyncDrainTimeout" in "".join(lines), rv.get("exit")), (True, "1"))
    rv, lines = s("noTarget")
    check("Fix1-5: target·quartz 모두 비었고 exit=true → target=none result=ERROR exception=InvalidTarget 코드 1",
          (bool(re.fullmatch(r"BBTG_INVOKE target=none result=ERROR durationMs=0 exception=InvalidTarget message=.*", lines[0] if lines else "")), rv.get("exit")), (True, "1"))
    rv, lines = s("badTimeout")
    check("Fix1-5: 숫자 아닌 timeout-ms → exception=InvalidTimeout 코드 1 (기동 실패·호출 없음)",
          ("exception=InvalidTimeout" in "".join(lines), rv.get("exit"), rv.get("bootError"), rv.get("work")), (True, "1", None, "0"))

    # ---------- 부록 B.7: Quartz 없는 override (QuartzTriggerRunner 미컴파일) → QuartzNotOnClasspath ----------
    nq = _WORK / "classes-noquartz"
    rq = compile_all(nq, include_quartz=False)
    check("REQ-118: Quartz 없는 classpath 에서 override 3종(QuartzTriggerRunner 제외) 컴파일", (rq.returncode, rq.stderr[-800:] if rq.returncode else ""), (0, ""))
    if rq.returncode == 0:
        e = dict(os.environ)
        e.pop("JAVA_TOOL_OPTIONS", None)
        cp_nq = _no_quartz(CP.replace(str(_WORK / "classes"), str(nq)))
        mq = subprocess.run([JAVA, "-cp", cp_nq, PKG + ".MinimalApp", "quartzMissing"], capture_output=True, text=True, timeout=120, env=e)
        rv, lines = segments(mq.stdout).get("quartzMissing", ({}, []))
        check("REQ-118: Quartz 없는 SUT → BbtgOverrideConfig 리플렉션이 QuartzNotOnClasspath (코드 1)",
              ("exception=QuartzNotOnClasspath" in "".join(lines), rv.get("exit")), (True, "1"))

    # ---------- REQ-124b~e: QuartzProbe (RAM 스케줄러) ----------
    qp = java([PKG + ".QuartzProbe"], timeout=120)
    qs = segments(qp.stdout)
    if "END" not in qs:
        check("QuartzProbe 완주", (qp.returncode, qp.stderr[-2000:]), (0, ""))
    rv, lines = qs.get("q1", ({}, []))
    check("REQ-124b: 대상 Job 1회, 다른 트리거 미발화(실행 중 NORMAL 트리거 PAUSED)", (rv.get("targetRuns"), rv.get("otherRuns"), rv.get("farStateDuringRun")), ("1", "0", "PAUSED"))
    check("REQ-124c: 종료 시 NORMAL→NORMAL, 사전 PAUSED→PAUSED", (rv.get("farStateAfter"), rv.get("prePausedStateAfter")), ("NORMAL", "PAUSED"))
    check("Fix1-4: 호출 후 bbtg JobListener 제거 + 복원 전 standby", (rv.get("bbtgListeners"), rv.get("standby")), ("0", "true"))
    check("REQ-124: spring.main.sources + bbtg.quartz.trigger (리플렉션 경로) → OK 라인", bool(re.fullmatch(r"BBTG_INVOKE target=quartz:grp\.target result=OK durationMs=\d+", lines[0] if lines else "")), True)
    rv, lines = qs.get("q2", ({}, []))
    check("REQ-124d: JobExecutionException → exception=org.quartz.JobExecutionException + 복원",
          ("result=ERROR" in "".join(lines), "exception=org.quartz.JobExecutionException" in "".join(lines), rv.get("farStateAfter"), rv.get("prePausedStateAfter")),
          (True, True, "NORMAL", "PAUSED"))
    rv, lines = qs.get("q3", ({}, []))
    check("REQ-124e: jobWasExecuted 미도달 → exception=QuartzListenerTimeout + 복원", ("exception=QuartzListenerTimeout" in "".join(lines), rv.get("farStateAfter")), (True, "NORMAL"))
    rv, lines = qs.get("q4", ({}, []))
    check("REQ-124e: 스케줄러 미시작 → exception=SchedulerNotStarted", ("exception=SchedulerNotStarted" in "".join(lines), rv.get("targetRuns")), (True, "0"))
    rv, lines = qs.get("q5", ({}, []))
    check("Fix1-4: '.' 없는 jobKey → exception=InvalidJobKey (예외 전파 아님)", ("exception=InvalidJobKey" in "".join(lines), rv.get("thrown")), (True, None))
    print("  (Java 케이스 %.1fs)" % (time.time() - t0))


# ---------- 4b Task 12: 비 Boot 상주형·Boot F7 agent (ScheduledLauncher·QuartzMeta, NonBootProbe) ----------
_JACOCO = "-javaagent:/jacoco/jacocoagent.jar=destfile=/jacoco-out/${TID}.exec"
_AGENT_OPT = "-javaagent:/bbtg-agent/bbtg-agent.jar=/bbtg-agent-cfg.properties"
_APPLIED = "BBTG_AGENT applied site=executor:Poll#start:42 action=fire"
_NB_OVERRIDES = [
    {"key": "app.job.cron", "source": {"kind": "classpath_file", "file": "app.properties"}, "via": "overlay_file", "role": "schedule"},
    {"key": "app.poll.delay", "source": {"kind": "sysprop"}, "via": "jvm_sysprop", "role": "schedule"},
    {"key": "APP_MODE", "source": {"kind": "sysenv"}, "via": "env", "role": "schedule"},
    {"key": "db.url", "source": {"kind": "sysprop"}, "via": "jvm_sysprop", "role": "db_url"},
    {"key": "db.user", "source": {"kind": "sysprop"}, "via": "jvm_sysprop", "role": "db_user"},
    {"key": "DB_PASSWORD", "source": {"kind": "sysenv"}, "via": "env", "role": "db_password"},
    {"key": "ext.base", "source": {"kind": "sysprop"}, "via": "jvm_sysprop", "role": "base_url"}]
_NB_AGENT = {"sites": [{"id": "executor:Poll#start:42", "class": "com.example.Poll", "method": "start", "line": 42, "action": "fire", "role": "target"},
                       {"id": "timer:Audit#init:31", "class": "com.example.Audit", "method": "init", "line": 31, "action": "suppress",
                        "role": "cohabitant", "of": "com.example.Audit#init@2"}], "quartz": []}
# Task 7 common_lib selftest 의 serialize byte-exact golden 리터럴 (같은 입력 → 같은 바이트)
_T7_FIRE_SITES = [{"id": "executor:PollService#start:42", "class": "com.example.exec.PollService", "method": "start", "line": 42, "action": "fire", "role": "target"}]
_T7_AGENT_1 = {"sites": _T7_FIRE_SITES, "quartz": [{"sched": "reportScheduler", "fire": ["reports.dailyReport"], "pause": ["reports.cleanup", "reports.audit"]}]}
_T7_GOLDEN_1 = (
    "version=1\n"
    "site.1.id=executor:PollService#start:42\n"
    "site.1.class=com.example.exec.PollService\n"
    "site.1.method=start\n"
    "site.1.line=42\n"
    "site.1.action=fire\n"
    "site.1.period_ms=\n"
    "quartz.1.sched=reportScheduler\n"
    "quartz.1.fire=reports.dailyReport\n"
    "quartz.1.pause=reports.cleanup,reports.audit\n")
_T7_AGENT_2 = {
    "sites": [{"id": "timer:AuditTimer#init:30", "class": "com.example.exec.AuditTimer", "method": "init", "line": 30, "action": "fire", "role": "target"},
              {"id": "timer:AuditTimer#init:31", "class": "com.example.exec.AuditTimer", "method": "init", "line": 31, "action": "suppress",
               "role": "cohabitant", "of": "com.example.exec.AuditTimer#init@2"},
              {"id": "executor:Other$Inner#go:7", "class": "com.example.exec.Other$Inner", "method": "go", "line": 7, "action": "suppress",
               "role": "cohabitant", "of": "com.example.exec.Other$Inner#go@1"}],
    "quartz": [{"sched": "alphaSched", "fire": ["a.aJob"], "pause": []},
               {"sched": "betaSched", "fire": [], "pause": ["b.bJob", "b.cJob"]}]}
_T7_GOLDEN_2 = (
    "version=1\n"
    "site.1.id=timer:AuditTimer#init:30\n"
    "site.1.class=com.example.exec.AuditTimer\n"
    "site.1.method=init\n"
    "site.1.line=30\n"
    "site.1.action=fire\n"
    "site.1.period_ms=2000\n"
    "site.2.id=timer:AuditTimer#init:31\n"
    "site.2.class=com.example.exec.AuditTimer\n"
    "site.2.method=init\n"
    "site.2.line=31\n"
    "site.2.action=fire\n"
    "site.2.period_ms=2000\n"
    "site.3.id=executor:Other$Inner#go:7\n"
    "site.3.class=com.example.exec.Other$Inner\n"
    "site.3.method=go\n"
    "site.3.line=7\n"
    "site.3.action=suppress\n"
    "site.3.period_ms=\n"
    "quartz.1.sched=alphaSched\n"
    "quartz.1.fire=a.aJob\n"
    "quartz.1.pause=\n"
    "quartz.2.sched=betaSched\n"
    "quartz.2.fire=\n"
    "quartz.2.pause=b.bJob,b.cJob\n")


def _nonboot_checks(base_props, runs, resident_fn):
    """Task 12 케이스 — 가짜 docker(FAKE_DOCKER_CONF 시나리오별 응답) + H2. 시나리오를 NonBootProbe JVM 3개(BBTG_NOW 없음·있음·비밀 env 없음)에
    묶어 돌린다(스위트 시간 단축, 리뷰 Important 1). resident_fn = 4a _resident (Boot 경로 회귀 확인용)."""
    import copy
    import datetime as _dt
    nb = _WORK / "nb"
    maps = nb / "maps"
    maps.mkdir(parents=True, exist_ok=True)
    proj = nb / "proj"
    (proj / "src/main/resources").mkdir(parents=True, exist_ok=True)
    (proj / "src/main/resources/app.properties").write_text("# app config\napp.job.cron=0 0 3 * * ?\nother.key=keep\n", encoding="iso-8859-1")
    runtime_json = nb / "runtime.json"
    runtime_json.write_text(json.dumps({"runtime": "plain", "container_db": {"url": "jdbc:mysql://db:3306/app", "user": "app_user", "password": "s3cretpw"},
                                        "services": ["scheduled"], "wiremock_aliases": []}), encoding="utf-8")
    agent_dir, cfg_dir, ov_dir = nb / "bbtg-agent", nb / "bbtg-agent-cfg", nb / "bbtg-overlay"
    agent_dir.mkdir(exist_ok=True)
    logs_dir = nb / "logs"
    logs_dir.mkdir(exist_ok=True)
    # selftest 전용 단축 sys prop (제품 기본값: QUIT 뒤 2초, nudge 재시도 간격 1초, Boot F7 시한 10초 — 기본값은 아래 원문 검사로 고정)
    props = base_props + ["-Dtest.batch.launch-argv=" + json.dumps([FAKE, "compose", "-f", "x.yml", "run", "--rm"]), "-Dtest.batch.jacoco-opts=" + _JACOCO,
                          "-Dtest.scheduled.runtime-json=" + str(runtime_json), "-Dtest.scheduled.agent-dir=" + str(agent_dir),
                          "-Dtest.scheduled.agent-cfg-dir=" + str(cfg_dir), "-Dtest.scheduled.overlay-dir=" + str(ov_dir),
                          "-Dtest.scheduled.project-dir=" + str(proj), "-Dtest.scheduled.selftest.quit-wait-ms=200",
                          "-Dtest.scheduled.selftest.nudge-interval-ms=100", "-Dtest.scheduled.selftest.boot-agent-deadline-s=2"]
    base = {"kind": "quartz_job", "name": "sched1/grp.job", "runtime": "plain", "form": "F5",
            "trigger": {"kind": "quartz.ram", "paths": ["property"], "overrides": ["--app.job.cron=${FIRE_CRON_QUARTZ}"]},
            "launch": {"runtime_main": {"main": "com.example.Main", "style": "main", "args_format": ""}},
            "overrides": _NB_OVERRIDES, "injection": {"mode": "none"},
            "readiness": {"kind": "log_literal", "value": "Scheduler started", "source": "main", "timeout_s": 3, "fire_lead_s": 30},
            "observe": {"window_s": 60}, "external_isolation": {"mode": "url_prefix"},
            "quartz": {"sched_name": "sched1", "trigger_key": "grp.trig", "table_prefix": "QRTZ_", "cron": None, "cron_property": "app.job.cron"}}

    def bm(name, **over):
        d = copy.deepcopy(base)
        d.update(copy.deepcopy(over))
        p = maps / (name + ".json")
        p.write_text(json.dumps(d), encoding="utf-8")
        return p

    def ready(kind, value, timeout_s=3, fire_lead_s=30):
        return {"kind": kind, "value": value, "source": "x", "timeout_s": timeout_s, "fire_lead_s": fire_lead_s}

    plans = {"A": [], "B": [], "C": []}

    def sc(group, sid, scenario, path, extra=(), conf=None, sprops=None):
        """시나리오 등록 — conf 는 FakeDocker 셸 변수(FAKE_DOCKER_LOG 은 시나리오별 파일로 자동)."""
        c = {"FAKE_DOCKER_LOG": str(logs_dir / (sid + ".log")), "FAKE_DOCKER_LOGS": "Scheduler started", "FAKE_DOCKER_ENV_GREP": "JAVA_TOOL_OPTIONS|APP_MODE|DB_PASSWORD"}
        c.update(conf or {})
        text = "".join("%s='%s'\n" % (k, str(v).replace("'", "'\\''")) for k, v in c.items())
        plans[group].append({"id": sid, "args": [scenario, str(path)] + list(extra), "props": sprops or {}, "conf": text})

    results, stderrs = {}, {}

    def execute(group, env):
        if not plans[group]:
            return
        plan = write_json("t12-plan-%s.json" % group, plans[group])
        e = {"FAKE_DOCKER_CONF": str(nb / ("conf-%s.sh" % group))}
        e.update(env)
        rr = java([PKG + ".NonBootProbe", "batch", str(plan)], env=e, timeout=300, props=props)
        if "=== END" not in rr.stdout:
            check("NonBootProbe batch %s 완주" % group, (rr.returncode, rr.stderr[-1500:]), (0, ""))
        stderrs[group] = rr.stderr
        for sid, (rv, _inv) in segments(rr.stdout).items():
            log = logs_dir / (sid + ".log")
            results[sid] = (rv, log.read_text(encoding="utf-8").splitlines() if log.exists() else [])

    def res(sid):
        return results.get(sid, ({}, []))

    def runline(lines):
        return next((l for l in lines if l.startswith("compose") and " run -d " in l), "")

    def envline(lines, name):
        return next((l[len("ENV " + name + "="):] for l in lines if l.startswith("ENV " + name + "=")), None)

    def rec(rv):
        try:
            return json.loads(rv.get("record", "{}"))
        except ValueError:
            return {}

    bm_nb = bm("nb-base")
    bm_agent = bm("nb-agent", injection={"mode": "agent"}, agent=_NB_AGENT, trigger={"kind": "executor.hardcoded", "paths": ["agent"], "overrides": []})
    logs_agent = "Scheduler started\n" + _APPLIED
    bm_jdbc = bm("nb-jdbc", trigger={"kind": "quartz.jdbc", "paths": ["jdbc_nudge"], "overrides": []},
                 readiness=ready("db_write", {"sched": "sched1", "group": "grp", "name": "trig", "prefix": "QRTZ_"}),
                 quartz={"sched_name": "sched1", "trigger_key": "grp.trig", "table_prefix": "QRTZ_", "cron": "0 0 3 * * ?", "cron_property": None})
    bm_soon = bm("nb-jdbc-soon", trigger={"kind": "quartz.jdbc", "paths": ["jdbc_nudge"], "overrides": []},
                 readiness=ready("db_write", {"sched": "sched1", "group": "grp", "name": "trig", "prefix": "QRTZ_"}),
                 quartz={"sched_name": "sched1", "trigger_key": "grp.trig", "table_prefix": "QRTZ_", "cron": "0/5 * * * * ?", "cron_property": None})
    bm_hang = bm("nb-hang", readiness=ready("log_literal", "Scheduler started", timeout_s=1))
    bm_port = bm("nb-port", readiness=ready("listen_port", 8089))
    bm_port1 = bm("nb-port1", readiness=ready("listen_port", 8089, timeout_s=1))
    bm_agent1 = bm("nb-agent1", injection={"mode": "agent"}, agent=_NB_AGENT, trigger={"kind": "executor.hardcoded", "paths": ["agent"], "overrides": []},
                   readiness=ready("log_literal", "Scheduler started", timeout_s=1))
    bm_boot = bm("boot-agent", runtime="boot", kind="executor_task", injection={"mode": "agent"}, agent=_NB_AGENT,
                 trigger={"kind": "executor.hardcoded", "paths": ["agent"], "overrides": ["--app.cleanup.cron=-"]}, overrides=[], readiness=None)
    started_log = "Started App in 3.2 seconds (process running for 3.9)"
    overlay_cases = [  # Python config_sources.overlay_content 가 낸 기대 문자열 (리터럴) — 연속 줄·비 ASCII·':'/'#'/'='/'!'·선두 공백·공백 키
        ({"src": "a=1\nlong.key=first \\\n  second\nb=2\n", "kv": {"long.key": "x"}}, "a=1\nlong.key=x\nb=2\n"),
        ({"src": "# h\u00e9\nname=caf\u00e9\n", "kv": {"name": "na\u00efve \u2603"}}, "# h\\u00e9\nname=na\\u00efve \\u2603\n"),
        ({"src": "u=1\n", "kv": {"url": "http://h:80/p#frag", "new.key": "=v:w!"}}, "u=1\nurl=http\\://h\\:80/p\\#frag\nnew.key=\\=v\\:w\\!\n"),
        ({"src": "k = old\n", "kv": {"k": "  lead sp", "sp key": "v"}}, "k=\\  lead sp\nsp\\ key=v\n")]

    # ── 시나리오 등록: 그룹 A(BBTG_NOW 없음) ──
    sc("A", "via", "start", bm_nb, ["--app.poll.delay=1500", "--APP_MODE=fast"])
    sc("A", "lock", "start", bm("nb-lock", external_isolation={"mode": "lock"}))
    sc("A", "unknown", "start", bm_nb, ["--nope=1"])
    _ev = lambda k: bm("nb-env-" + k.lower(), overrides=_NB_OVERRIDES + [{"key": k, "source": {"kind": "sysenv"}, "via": "env", "role": "schedule"}])
    sc("A", "envdeny", "start", _ev("DOCKER_HOST"), ["--DOCKER_HOST=tcp://evil:2375"], conf={"FAKE_DOCKER_ENV_GREP": "JAVA_TOOL_OPTIONS|DOCKER_HOST"})
    sc("A", "envok", "start", _ev("SYNC_PERIOD_MS"), ["--SYNC_PERIOD_MS=500"], conf={"FAKE_DOCKER_ENV_GREP": "JAVA_TOOL_OPTIONS|SYNC_PERIOD_MS"})
    _DENY_JAVA = (("ld", "LD_PRELOAD", "/tmp/evil.so"), ("path", "PATH", "/tmp/evil"), ("jto", "JAVA_TOOL_OPTIONS", "-javaagent:/tmp/evil.jar"),
                  ("proxy", "HTTP_PROXY", "http://evil:3128"), ("ssl", "SSL_CERT_FILE", "/tmp/evil.pem"), ("go", "GODEBUG", "x509ignoreCN=0"),
                  ("glibc", "GLIBC_TUNABLES", "glibc.malloc.check=3"), ("malloc", "MALLOC_ARENA_MAX", "1"),  # Task 21 Minor #3
                  ("res", "RES_OPTIONS", "ndots:15"), ("aws", "AWS_PROFILE", "evil"), ("perl", "PERL5OPT", "-Mevil"))  # final review #5
    for _tag, _k, _v in _DENY_JAVA:                                                    # fix wave F6: 접두·이름별 Java 동작 (parity 만으로는 Java 쪽 분기 누락을 못 잡는다)
        sc("A", "envdeny-" + _tag, "start", _ev(_k), ["--%s=%s" % (_k, _v)], conf={"FAKE_DOCKER_ENV_GREP": "JAVA_TOOL_OPTIONS|" + _k})
    sc("A", "dbkey", "start", bm_nb, ["--db.url=jdbc:mysql://elsewhere/x"])
    sc("A", "nodb", "start", bm("nb-nodb", overrides=[o for o in _NB_OVERRIDES if o["role"] != "db_url"]))
    sc("A", "charset", "start", bm_nb, ["--app.poll.delay=1 5"])
    sc("A", "forms-ok", "start", bm_nb, sprops={"test.scheduled.forms": "required"})
    sc("A", "exited", "start", bm_nb, conf={"FAKE_DOCKER_INSPECT": "exited 1", "FAKE_DOCKER_LOGS": "boom line\npassword s3cretpw leaked"})
    sc("A", "hang", "start", bm_hang, conf={"FAKE_DOCKER_LOGS": "still booting"})
    sc("A", "killfail", "start", bm_hang, conf={"FAKE_DOCKER_LOGS": "still booting", "FAKE_DOCKER_KILL_EXIT": "1"})
    # Task 17: 실제 앱의 스레드 덤프는 200줄을 넘는다 — 머리줄 "Full thread dump" 가 logTail(200) 밖으로 밀려도 메시지에 남아야 한다 (REQ-520e)
    sc("A", "hang-dump", "start", bm_hang, conf={"FAKE_DOCKER_LOGS": "still booting\n2026-10-23 Full thread dump OpenJDK 64-Bit Server VM\n"
                                                                    + "\n".join("\tat app.Frame.m%d(Frame.java:%d)" % (i, i) for i in range(300))})
    sc("A", "r-literal", "start", bm_nb)
    sc("A", "r-agent", "start", bm("nb-am", readiness=ready("agent_marker", _APPLIED), injection={"mode": "agent"}, agent=_NB_AGENT,
                                     trigger={"kind": "executor.hardcoded", "paths": ["agent"], "overrides": []}), conf={"FAKE_DOCKER_LOGS": "x\n" + _APPLIED})
    sc("A", "r-port", "start", bm_port, conf={"FAKE_DOCKER_LOGS": "nothing"})
    sc("A", "r-port-closed", "start", bm_port1, conf={"FAKE_DOCKER_LOGS": "nothing", "FAKE_DOCKER_EXEC_EXIT": "1"})
    sc("A", "close", "start", bm("nb-close", readiness=ready("log_literal", "Scheduler started", fire_lead_s=3)))
    sc("A", "agent-unreg", "start", bm_agent1, conf={"FAKE_DOCKER_LOGS": "Scheduler started"})
    sc("A", "qm0", "qm0", "-")
    sc("A", "qm2", "qm2", "-")
    sc("A", "qmsched", "qmsched", "-")
    sc("A", "effect", "effect", bm_nb)
    sc("A", "agent", "start", bm_agent, conf={"FAKE_DOCKER_LOGS": logs_agent})
    sc("A", "agent-rdy", "start", bm_agent, conf={"FAKE_DOCKER_LOGS": logs_agent + "\nBBTG_AGENT ready version=2 sites=7 clock=no"})   # 4d Task 23 (REQ-588b)
    sc("A", "agent-rdy-secret", "start", bm_agent,                                                              # 4d Task 23 보안 리뷰: 비밀 리터럴 마스킹 + 고정 형식
       conf={"FAKE_DOCKER_LOGS": logs_agent + "\nBBTG_AGENT ready version=s3cretpw sites=7 clock=yes trailing=s3cretpw extra"})
    sc("A", "period", "start", bm_agent, ["--bbtg.agent.period-ms=2000"], conf={"FAKE_DOCKER_LOGS": logs_agent})
    sc("A", "fire", "start", bm_agent, ["--bbtg.agent.fire=timer:Audit#init:31"], conf={"FAKE_DOCKER_LOGS": logs_agent})
    for k, t in enumerate(("--bbtg.agent.fire=timer:Nope#x:1", "--bbtg.agent.period-ms=abc", "--bbtg.agent.period-ms=0")):
        sc("A", "badtok%d" % k, "start", bm_agent, [t], conf={"FAKE_DOCKER_LOGS": logs_agent})
    sc("A", "badtok3", "start", bm_nb, ["--bbtg.agent.period-ms=2000"])
    for k, (agent, period, fires) in enumerate(((_T7_AGENT_1, "-", ()), (_T7_AGENT_2, "2000", ("timer:AuditTimer#init:31",)))):
        sc("A", "ser%d" % k, "serialize", write_json("t12-agent-%d.json" % k, agent), [period] + list(fires))
    sc("A", "serbad", "serialize", write_json("t12-agent-bad.json", {"sites": [], "quartz": [{"sched": "s", "fire": ["has space.job"], "pause": []}]}), ["-"])
    for k, (case, _want) in enumerate(overlay_cases):
        sc("A", "ov%d" % k, "overlay", write_json("t12-overlay-%d.json" % k, case))
    sc("A", "boot-agent", "bootagent", bm_boot, ["--x=1"], conf={"FAKE_DOCKER_LOGS": started_log + "\n" + _APPLIED}, sprops={"probe.effect": "applied"})
    sc("A", "boot-deadline", "bootagent", bm_boot, conf={"FAKE_DOCKER_LOGS": started_log})
    sc("A", "boot-deadline-db", "bootagent", bm_boot, conf={"FAKE_DOCKER_LOGS": started_log}, sprops={"probe.await": "db"})
    # Task 17: batch-map quartz.overlay(idleWaitTime 가속 — plan Task 2 "Quartz JDBC 폴링 지연")도 overlay 파일에 들어가야 한다
    _qov = {"file": "app.properties", "props": {"org.quartz.scheduler.idleWaitTime": "1000"}}
    sc("A", "qov", "start", bm("nb-qov", quartz=dict(base["quartz"], overlay=_qov)))
    sc("A", "qov-only", "start", bm("nb-qov-only", quartz=dict(base["quartz"], overlay=_qov),
                                     trigger={"kind": "quartz.ram", "paths": ["property"], "overrides": []},
                                     overrides=[o for o in _NB_OVERRIDES if o["via"] != "overlay_file"]))
    # fix wave E (task-17 #3): overrides[] 와 quartz.overlay.props 가 같은 키면 overrides[] 값이 이긴다 (putIfAbsent)
    sc("A", "qov-prec", "start", bm("nb-qov-prec", quartz=dict(base["quartz"], overlay={"file": "app.properties", "props": {
        "org.quartz.scheduler.idleWaitTime": "1000", "app.job.cron": "0 0 0 1 1 ? 2099"}})))
    # final review #1: agent 무력화 오류 신호(BBTG_AGENT error= · quartz result=error:)는 suppress/pause 전용 역할에서도 실패
    _ERR_T = "BBTG_AGENT error=transform org.quartz.core.QuartzScheduler java.lang.IllegalStateException: boom"
    _ERR_Q = "BBTG_AGENT quartz sched=sched1 action=pause keys=g.j result=error:java.lang.NoSuchMethodException: pauseJob"
    bm_pause = bm("nb-pause", injection={"mode": "agent"}, agent={"sites": [], "quartz": [{"sched": "sched1", "fire": [], "pause": ["g.j"]}]})
    _SUP_AGENT = {"sites": [dict(_NB_AGENT["sites"][0], action="suppress", role="cohabitant", of="x")], "quartz": []}
    bm_boot_sup = bm("boot-sup", runtime="boot", kind="executor_task", injection={"mode": "agent"}, agent=_SUP_AGENT,
                     trigger={"kind": "executor.hardcoded", "paths": ["override"], "overrides": ["--app.cleanup.cron=-"]}, overrides=[], readiness=None)
    sc("A", "agent-err", "start", bm_agent, conf={"FAKE_DOCKER_LOGS": logs_agent + "\n" + _ERR_T})
    sc("A", "pause-qerr", "start", bm_pause, conf={"FAKE_DOCKER_LOGS": "Scheduler started\n" + _ERR_Q})
    sc("A", "pause-ok", "start", bm_pause, conf={"FAKE_DOCKER_LOGS": "Scheduler started\nBBTG_AGENT quartz sched=sched1 action=pause keys=g.j result=ok"})
    # 준비·준비 뒤 검사(logs 3회)를 지난 뒤에야 오류 줄이 나타난다 — close()(실행 끝) 검사만 잡을 수 있다
    sc("A", "agent-late", "start", bm_agent, conf={"FAKE_DOCKER_LOGS": logs_agent, "FAKE_DOCKER_LATE_LOGS": _ERR_T, "FAKE_DOCKER_LATE_AFTER": "4"})
    sc("A", "boot-err", "bootagent", bm_boot_sup, conf={"FAKE_DOCKER_LOGS": started_log + "\n" + _ERR_T}, sprops={"probe.effect": "applied"})
    sc("A", "boot-sup-ok", "bootagent", bm_boot_sup, conf={"FAKE_DOCKER_LOGS": started_log}, sprops={"probe.effect": "applied"})
    sc("A", "clean", "start", bm_agent, conf={"FAKE_DOCKER_LOGS": logs_agent})
    sc("A", "leak", "leak", bm_agent, conf={"FAKE_DOCKER_LOGS": logs_agent})       # 마지막: cfg 디렉터리를 잠근다
    # 그룹 B(BBTG_NOW 고정 — 원래 크론 다음 발화 계산)
    sc("B", "dbready", "dbready", bm_jdbc, conf={"FAKE_DOCKER_LOGS": "nothing"})
    sc("B", "nudge", "nudge", bm_jdbc, conf={"FAKE_DOCKER_LOGS": "nothing"})
    sc("B", "soon", "nudge", bm_soon, conf={"FAKE_DOCKER_LOGS": "nothing"})
    # 그룹 C(비밀 env 없음 — 표식 fail closed)
    sc("C", "forms-noenv", "start", bm_nb, sprops={"test.scheduled.forms": "required"})
    t_batch = time.time()
    execute("A", {"BBTG_SCHED_SECRET_VALUES": '["s3cretpw"]'})
    try:
        cfg_dir.chmod(0o755)
        for f in cfg_dir.glob("*.properties"):
            f.unlink()
    except OSError:
        pass
    execute("B", {"BBTG_SCHED_SECRET_VALUES": '["s3cretpw"]', "BBTG_NOW": "2026-10-17T09:00:00Z"})
    execute("C", {})
    print("  (NonBootProbe 묶음 %.1fs)" % (time.time() - t_batch))

    # ── via 별 주입 (REQ-521·524a·524b·540a·541b) ──
    rv, lines = res("via")
    rl, jto = runline(lines), envline(lines, "JAVA_TOOL_OPTIONS") or ""
    check("REQ-521: jvm_sysprop override → JAVA_TOOL_OPTIONS env only (not argv)",
          (" -e JAVA_TOOL_OPTIONS " in rl, "app.poll.delay" in rl, "-Dapp.poll.delay=1500" in jto.split(), rv.get("error")), (True, False, True, None))
    check("REQ-524b: env override → -e NAME + child env",
          (" -e APP_MODE " in rl, "fast" in rl, envline(lines, "APP_MODE"), " -e DB_PASSWORD " in rl, "s3cretpw" in rl, envline(lines, "DB_PASSWORD")),
          (True, False, "fast", True, False, "s3cretpw"))
    ov_mount = "-v %s:/bbtg-overlay:ro" % (ov_dir / "T1")
    ovl = rv.get("overlay", "").split("|")
    fire_at = rv.get("fireAt", "")
    check("REQ-524a: overlay override written under overlay-dir/<tid> and mounted; removed on close",
          (ov_mount in rl, ovl[:1], "other.key=keep" in ovl, sum(1 for l in ovl if l.startswith("app.job.cron=")), rv.get("overlayAfter")),
          (True, ["# app config"], True, 1, "false"))
    check("REQ-540a: DB roles injected; no --spring.datasource.url for non-Boot",
          ("-Ddb.url=jdbc:mysql://db:3306/t_T1" in jto.split(), "-Ddb.user=app_user" in jto.split(), "spring.datasource" in rl + jto),
          (True, True, False))
    check("REQ-541b: url_prefix entry gets /t/<tid> base URL override", "-Dext.base=http://wiremock:8080/t/T1" in jto.split(), True)
    check("REQ-520a: non-Boot run line = scheduled <main FQN> (no app args)", rl.endswith(" scheduled com.example.Main"), True)
    # REQ-531e: fireAt = 기동 직전 now + fire_lead_s, ${FIRE_CRON_QUARTZ} 는 fireAt 의 Quartz 7필드 크론
    try:
        fa = _dt.datetime.strptime(fire_at, "%Y-%m-%dT%H:%M:%SZ") if "." not in fire_at else _dt.datetime.strptime(fire_at, "%Y-%m-%dT%H:%M:%S.%fZ")
        want_cron = "app.job.cron=%d %d %d %d %d ? %d" % (fa.second, fa.minute, fa.hour, fa.day, fa.month, fa.year)
        lead_ms = int(fa.replace(tzinfo=_dt.timezone.utc).timestamp() * 1000) - int(rv.get("t0", "0"))
    except ValueError:
        want_cron, lead_ms = "unparsed fireAt %r" % fire_at, -1
    check("REQ-531e: fireAt = now + fire_lead and ${FIRE_CRON_QUARTZ} substituted", (want_cron in ovl, 29000 <= lead_ms <= 31000, "${FIRE" in rv.get("overlay", "")),
          (True, True, False))
    rv, lines = res("qov")
    ovl = rv.get("overlay", "").split("|")
    check("REQ-531a: batch-map quartz.overlay props merged into the overlay file (with overlay_file overrides)",
          (sum(1 for l in ovl if l == "org.quartz.scheduler.idleWaitTime=1000"), sum(1 for l in ovl if l.startswith("app.job.cron=")), "other.key=keep" in ovl,
           rv.get("error")), (1, 1, True, None))
    rv, lines = res("qov-prec")
    ovl = rv.get("overlay", "").split("|")
    check("REQ-531a(fix wave E): overrides[] value wins over quartz.overlay.props for the same key (fire cron, not the 2099 overlay value)",
          ([bool(re.fullmatch(r"app\.job\.cron=\d+ \d+ \d+ \d+ \d+ \? 20[0-8]\d", l)) for l in ovl if l.startswith("app.job.cron=")],
           "2099" in rv.get("overlay", ""), "org.quartz.scheduler.idleWaitTime=1000" in ovl, rv.get("error")),
          ([True], False, True, None))
    rv, lines = res("qov-only")
    ovl = rv.get("overlay", "").split("|")
    check("REQ-531a: quartz.overlay alone → overlay written and mounted",
          (("-v %s:/bbtg-overlay:ro" % (ov_dir / "T1")) in runline(lines), "org.quartz.scheduler.idleWaitTime=1000" in ovl, "other.key=keep" in ovl,
           rv.get("overlayAfter"), rv.get("error")), (True, True, True, "false", None))
    # 병렬 surefire 는 테스트 출력을 다른 클래스 보고서에 붙이기도 한다 — 줄 자체가 진입점(file_stem)을 담아야 대조할 수 있다
    ready_log = set(re.findall(r"^note: SUT ready \(readiness=(\w+), entry=([\w.-]+)\)", stderrs.get("A", ""), re.M))
    check("REQ-520a: launcher logs the readiness kind it used on ready, with the entry stem (stderr)",
          sorted(ready_log & {("log_literal", "nb-base"), ("agent_marker", "nb-am"), ("listen_port", "nb-port")}),
          [("agent_marker", "nb-am"), ("listen_port", "nb-port"), ("log_literal", "nb-base")])
    rv, lines = res("lock")
    check("REQ-541b: lock entries do not get /t/<tid> url override", ("ext.base" in (envline(lines, "JAVA_TOOL_OPTIONS") or "x ext.base"), rv.get("error")), (False, None))
    rv, lines = res("unknown")
    check("REQ-521: unknown override key → IllegalArgumentException",
          (rv.get("error", "").startswith("IllegalArgumentException: unknown override key nope"), bool(runline(lines))), (True, False))
    rv, lines = res("envdeny")
    check("SEC: denylisted env override key (DOCKER_HOST) → IllegalArgumentException, no docker call, no host env",
          (rv.get("error", "").startswith("IllegalArgumentException: env override key not allowed: DOCKER_HOST"), bool(runline(lines)), envline(lines, "DOCKER_HOST")),
          (True, False, None))
    for _tag, _k, _v in _DENY_JAVA:
        rv, lines = res("envdeny-" + _tag)
        check("SEC (fix wave F6): denylisted env override key %s → IllegalArgumentException, no docker call, value never reaches host env" % _k,
              (rv.get("error", "").startswith("IllegalArgumentException: env override key not allowed: " + _k), bool(runline(lines)),
               _v in (envline(lines, _k) or "") or _v in (envline(lines, "JAVA_TOOL_OPTIONS") or "")),
              (True, False, False))
    rv, lines = res("envok")
    check("SEC: non-denylisted env override key (SYNC_PERIOD_MS) still passed via -e + child env",
          (rv.get("error"), " -e SYNC_PERIOD_MS " in runline(lines), envline(lines, "SYNC_PERIOD_MS")), (None, True, "500"))
    rv, lines = res("dbkey")
    check("REQ-540a: DB key in extraArgs → IllegalArgumentException", (rv.get("error", "").startswith("IllegalArgumentException:"), "db.url" in rv.get("error", ""), bool(runline(lines))),
          (True, True, False))
    rv, lines = res("nodb")
    check("REQ-540a: no role=db_url override → IllegalStateException (non-Boot entry has no db_url override)",
          (rv.get("error", "").startswith("IllegalStateException: non-Boot entry has no db_url override"), bool(runline(lines))), (True, False))
    check("REQ-521: jvm_sysprop value outside charset → IllegalArgumentException (4a 문구)",
          res("charset")[0].get("error", "").startswith("IllegalArgumentException: JAVA_TOOL_OPTIONS 값 허용 문자 밖"), True)
    # ── fail closed: env 미상속 표식 (Review Focus 3) ──
    rv, lines = res("forms-noenv")
    rv_ok, lines_ok = res("forms-ok")
    check("REQ-524b: forms marker without BBTG_SCHED_* env → IllegalStateException",
          (rv.get("error", "").startswith("IllegalStateException: BBTG_SCHED_SECRET_VALUES 없음"), bool(runline(lines)), rv_ok.get("error"), bool(runline(lines_ok))),
          (True, False, None, True))
    # ── 준비 판정 (REQ-520) ──
    rv, lines = res("exited")
    msg = rv.get("errorFull", "")
    check("REQ-520d: container exits before ready → SUT startup failed + 50-line tail",
          (msg.startswith("SUT startup failed (exit 1): "), "boom line" in msg, "s3cretpw" in msg, "logs --tail 50 bbtg-R1-T1" in lines, "rm -f bbtg-R1-T1" in lines),
          (True, True, False, True, True))
    rv, lines = res("hang")
    i_kill = lines.index("kill --signal=QUIT bbtg-R1-T1") if "kill --signal=QUIT bbtg-R1-T1" in lines else -1
    i_tail = lines.index("logs --tail 200 bbtg-R1-T1") if "logs --tail 200 bbtg-R1-T1" in lines else -1
    i_stop = lines.index("stop -t 10 bbtg-R1-T1") if "stop -t 10 bbtg-R1-T1" in lines else -1
    check("REQ-520e: hang → docker kill --signal=QUIT then SUT readiness timeout",
          (rv.get("error", "").startswith("AssertionError: SUT readiness timeout after 1s (log_literal): "), 0 <= i_kill < i_tail < i_stop, 1000 <= int(rv.get("elapsed_ms", "0")) < 6000),
          (True, True, True))
    check("REQ-520e: docker kill 실패는 경고만 남기고 시한 초과로 진행",
          (res("killfail")[0].get("error", "").startswith("AssertionError: SUT readiness timeout after 1s (log_literal): "), "WARN docker kill --signal=QUIT" in stderrs.get("A", "")),
          (True, True))
    rv, lines = res("hang-dump")
    full = rv.get("errorFull", "")
    check("REQ-520e: readiness timeout message keeps the 'Full thread dump' header even when the dump exceeds the 200-line tail",
          (full.startswith("SUT readiness timeout after 1s (log_literal): "), "Full thread dump OpenJDK" in full, "Frame.m299(" in full, "Frame.m0(" in full),
          (True, True, True, True))
    det = {}
    rv, lines = res("r-literal")
    det["log_literal"] = (rv.get("error"), rv.get("readyAt") not in (None, "null"))
    rv, lines = res("r-agent")
    det["agent_marker"] = (rv.get("error"), rv.get("readyAt") not in (None, "null"))
    rv, lines = res("dbready")
    det["db_write"] = (rv.get("error"), int(rv.get("readyAt", "0") if rv.get("readyAt", "null") != "null" else 0) - int(rv.get("startedAt", "0") if rv.get("startedAt", "null") != "null" else 0) >= 500)
    rv, lines = res("r-port")
    det["listen_port"] = (rv.get("error"), "exec bbtg-R1-T1 bash -c exec 3<>/dev/tcp/127.0.0.1/8089" in lines)
    det["listen_port.closed"] = (res("r-port-closed")[0].get("error", "")[:60], None)
    check("REQ-520b: log_literal/agent_marker/db_write/listen_port readiness detection", det,
          {"log_literal": (None, True), "agent_marker": (None, True), "db_write": (None, True), "listen_port": (None, True),
           "listen_port.closed": ("AssertionError: SUT readiness timeout after 1s (listen_port): "[:60], None)})
    rv, lines = res("close")
    check("REQ-531e: ready within 5s of fireAt → ready-too-close AssertionError",
          (bool(re.match(r"AssertionError: SUT ready too close to fire time \(ready \S+, fire \S+\); raise --fire-lead$", rv.get("error", ""))),
           "stop -t 10 bbtg-R1-T1" in lines, rv.get("overlayAfter")), (True, True, "false"))
    rv, lines = res("agent-unreg")
    check("REQ-533b: non-Boot agent target without applied within readiness.timeout_s → agent target not registered",
          (rv.get("error", "").startswith("AssertionError: agent target not registered within 1s"), rv.get("cfgAfter"), "stop -t 10 bbtg-R1-T1" in lines), (True, "false", True))
    # ── final review #1: agent 무력화 오류 신호 → 정지 + AssertionError (suppress/pause 전용 포함) ──
    _nf = "AssertionError: agent neutralization failed: "
    rv, lines = res("agent-err")
    check("REQ-542a(final #1): non-Boot agent error= line after readiness → stop + AssertionError 'agent neutralization failed: <line>', cfg removed",
          (rv.get("error"), "stop -t 10 bbtg-R1-T1" in lines, "rm -f bbtg-R1-T1" in lines, rv.get("cfgAfter")), (_nf + _ERR_T, True, True, "false"))
    # final re-review M1: 준비 시점 검사 자체를 고정 — startResident 가 던지므로 readyAt·cfg 기록이 없고(테스트 본문 전), close() 시점 검사(agent-late)는 readyAt 이 있다
    check("REQ-542a(final re-review M1): non-Boot readiness-time agent check fires inside startResident (before the test body), not at close()",
          (rv.get("readyAt"), rv.get("cfg"), rv.get("error"), res("agent-late")[0].get("readyAt") not in (None, "null")), (None, None, _nf + _ERR_T, True))
    rv, lines = res("pause-qerr")
    check("REQ-542a(final #1): non-Boot pause-only agent (no target signal) quartz result=error: → stop + AssertionError",
          (rv.get("error"), "stop -t 10 bbtg-R1-T1" in lines, rv.get("cfgAfter"), rv.get("readyAt")), (_nf + _ERR_Q, True, "false", None))
    rv, lines = res("pause-ok")
    check("REQ-542a(final #1): non-Boot pause-only agent with result=ok → unchanged (no error, cfg removed on close)",
          (rv.get("error"), rv.get("cfg", "").startswith("version=1|quartz.1.sched=sched1|"), rv.get("cfgAfter")), (None, True, "false"))
    rv, lines = res("agent-late")
    check("REQ-542a(final #1): agent error line that appears only at the end of the run → close() stops, cleans and throws",
          (rv.get("error"), "rm -f bbtg-R1-T1" in lines, rv.get("cfgAfter"), rv.get("readyAt") not in (None, "null")), (_nf + _ERR_T, True, "false", True))
    rv, lines = res("boot-err")
    check("REQ-542a(final #1): Boot suppress-only agent — error= line at Started detection → stop + AssertionError (effect never accepted)",
          (rv.get("awaitError"), rv.get("seen"), "stop -t 10 bbtg-R1-T1" in lines, rv.get("cfgAfter")), ("agent neutralization failed: " + _ERR_T, None, True, "false"))
    rv, lines = res("boot-sup-ok")
    check("REQ-542a(final #1): Boot suppress-only agent with a clean log → unchanged (effect observed, no error)",
          (rv.get("awaitError"), rv.get("seen"), rv.get("error"), rv.get("cfgAfter")), (None, "2", None, "false"))
    # ── Quartz JDBC nudge (REQ-531a) ──
    sl_src, qm_src = (TEMPLATES / "ScheduledLauncher.java").read_text(encoding="utf-8"), (TEMPLATES / "QuartzMeta.java").read_text(encoding="utf-8")
    rv, lines = res("qm0")
    check("REQ-531a: nudge 0 rows → 5 retries then AssertionError with row list",
          (rv.get("error", "").startswith("quartz nudge updated 0 rows for sched1/grp.trig after 5 retries"), "(sched1, grp, trig, ACQUIRED)" in rv.get("error", ""),
           500 <= int(rv.get("elapsed_ms", "0")) < 4000, "static final int NUDGE_RETRIES = 5;" in qm_src,
           'Long.getLong("test.scheduled.selftest.nudge-interval-ms", 1_000)' in qm_src), (True, True, True, True, True))
    rv, lines = res("qm2")
    check("REQ-531a: nudge >1 rows → immediate AssertionError",
          (rv.get("error", "").startswith("quartz nudge updated 2 rows (expected 1) for sched1/grp.trig"), int(rv.get("elapsed_ms", "99999")) < 400), (True, True))   # 재시도 1회만 해도 ≥ 100ms·5회면 ≥ 500ms
    rv, lines = res("qmsched")
    check("REQ-531a: nudge SQL contains SCHED_NAME",
          (rv.get("updated"), rv.get("nft.target"), rv.get("nft.other"), rv.get("fired"), rv.get("awaitOther"),
           rv.get("awaitMissing", "").startswith("QRTZ_TRIGGERS 에 missingSched/grp.trig 행 없음"), rv.get("badPrefix")),
          ("1", "moved", "zero", "[trig]", "ok", True, "IllegalArgumentException"))
    check("REQ-531a(final #8): 2차 QuartzMeta overloads (awaitTriggerRow·nudgeTrigger·firedTriggers) reject a non-identifier prefix; valid prefix unchanged",
          (rv.get("legacyBadPrefix"), rv.get("legacyOk")), ("IAE,IAE,IAE", "[trig, otherTrig]"))
    check("REQ-531a: nudge UPDATE WHERE clause is exactly SCHED_NAME·group·name·WAITING (no tautology)",
          "WHERE SCHED_NAME = ? AND TRIGGER_GROUP = ? AND TRIGGER_NAME = ? AND TRIGGER_STATE = 'WAITING'\";" in qm_src, True)
    rv, lines = res("nudge")
    check("REQ-531a: JDBC entry → launcher nudges the target trigger only (SCHED_NAME)", (rv.get("error"), rv.get("nft.target"), rv.get("nft.other"), rv.get("note")),
          (None, "moved", "zero", "null"))
    rv, lines = res("soon")
    check("REQ-531a: original fire within window → nudge skipped + note",
          (rv.get("error"), rv.get("nft.target"), rv.get("note"), "note: original fire within window" in stderrs.get("B", "")), (None, "zero", "original fire within window", True))
    # ── 주입 실효 (REQ-525b) ──
    rv, lines = res("effect")
    check("REQ-525b: assertFiredWithin pass/fail",
          (rv.get("seen"), rv.get("within.pass"), rv.get("within.fail", "").startswith("override not effective: first effect at "),
           " expected within [" in rv.get("within.fail", ""), 300 <= int(rv.get("firstEffectDelayMs", "0")) < 5000), ("2", "ok", True, True, True))
    # ── agent 설정 (REQ-552b·533b·536b·536c) ──
    rv, lines = res("agent")
    rl, jto = runline(lines), envline(lines, "JAVA_TOOL_OPTIONS") or ""
    cfg_mount = "-v %s:/bbtg-agent-cfg.properties:ro" % (cfg_dir / "T1.properties")
    check("REQ-552b: agent cfg written to agent-cfg-dir/<tid>.properties, mounted read-only as single file, deleted on close",
          (rv.get("cfg", "").startswith("version=1|site.1.id=executor:Poll#start:42|"), cfg_mount in rl, ("-v %s:/bbtg-agent:ro" % agent_dir) in rl, rv.get("cfgAfter"), rv.get("error")),
          (True, True, True, "false", None))
    toks = jto.split()
    order = [toks.index(t) if t in toks else -1 for t in (_JACOCO.replace("${TID}", "T1"), _AGENT_OPT, "-Ddb.url=jdbc:mysql://db:3306/t_T1")]
    check("REQ-533b: JAVA_TOOL_OPTIONS order jacoco → agent → -D", (order[0] == 0, order[0] < order[1] < order[2]), (True, True))
    # 4d Task 23 (REQ-588b·600c, E2E-V3·V5 재현): agent 의 준비 신호는 SUT 컨테이너 로그에만 있었다 — 정지 시 run record stdout_tail 에 남긴다
    _rec_rdy = json.loads(res("agent-rdy")[0].get("record") or "{}")
    _rec_close = json.loads(res("close")[0].get("record") or "{}")
    check("REQ-588b: agent run → run record stdout_tail keeps the SUT's 'BBTG_AGENT ready …' line (evidence after the container is removed); non-agent run → none",
          ((_rec_rdy.get("stdout_tail") or "").splitlines()[:1], _rec_rdy.get("state"), "BBTG_AGENT" in (_rec_close.get("stdout_tail") or ""), _rec_close.get("state")),
          (["BBTG_AGENT ready version=2 sites=7 clock=no"], "STOPPED", False, "STOPPED"))
    _rec_sec = json.loads(res("agent-rdy-secret")[0].get("record") or "{}")
    check("REQ-523a: run record stdout_tail goes through ScheduledLauncher.redact (BBTG_SCHED_SECRET_VALUES literal masked) and keeps only the fixed 'BBTG_AGENT ready version= sites= clock=' prefix",
          (_rec_sec.get("stdout_tail"), "s3cretpw" in json.dumps(_rec_sec)), ("BBTG_AGENT ready version=*** sites=7 clock=yes", False))
    rv, lines = res("period")
    cfg = rv.get("cfg", "").split("|")
    check("REQ-536b: --bbtg.agent.period-ms token → cfg period_ms, not passed to app",
          ("site.1.period_ms=2000" in cfg, "site.2.period_ms=" in cfg, "bbtg.agent" in runline(lines) + (envline(lines, "JAVA_TOOL_OPTIONS") or "")), (True, True, False))
    rv, lines = res("fire")
    cfg = rv.get("cfg", "").split("|")
    check("REQ-536c: --bbtg.agent.fire=<cohabitant> → cfg action fire", ("site.2.action=fire" in cfg, "site.2.period_ms=" in cfg, "bbtg.agent" in runline(lines)), (True, True, False))
    check("REQ-536b: unknown siteId / bad period / token without agent → IllegalArgumentException",
          [res("badtok%d" % k)[0].get("error", "")[:24] for k in range(4)], ["IllegalArgumentException"] * 4)
    check("REQ-552b: Java agent cfg serialization equals Python golden string", [res("ser0")[0].get("ser"), res("ser1")[0].get("ser")],
          [_T7_GOLDEN_1.replace("\n", "|"), _T7_GOLDEN_2.replace("\n", "|")])
    check("REQ-552b: Java serializer rejects charset (공백 포함 JobKey)", (res("serbad")[0].get("ser") or "")[:24], "IllegalArgumentException")
    check("REQ-524a: Java overlayContent == Python overlay_content (연속 줄·비 ASCII·':'/'#'/'='·선두 공백, 리터럴 기대값)",
          [res("ov%d" % k)[0].get("out") for k in range(len(overlay_cases))], [w.replace("\n", "|") for _c, w in overlay_cases])
    from common_lib.config_sources import overlay_content as _py_overlay  # noqa: E402 — 리터럴이 Python 정본과 같은지(리터럴 낡음 방지)
    check("REQ-524a: overlay 리터럴 기대값 = Python config_sources.overlay_content", [_py_overlay(c["src"], c["kv"]) for c, _w in overlay_cases], [w for _c, w in overlay_cases])
    # ── 정리·누수 (REQ-522a) ──
    rv, lines = res("clean")
    rv_l, lines_l = res("leak")
    check("REQ-522a: close() removes container, cfg and overlay; leak marks leak:true",
          ("rm -f bbtg-R1-T1" in lines, rv.get("cfgAfter"), rv.get("overlayAfter"), rec(rv).get("leak"), "rm -f bbtg-R1-T1" in lines_l, rec(rv_l).get("leak"), rv_l.get("cfgAfter")),
          (True, "false", "false", False, True, True, "true"))
    # ── Boot 경로 (REQ-594a·533b) ──
    _rc, _out, _err, log_b = resident_fn("observed")
    check("REQ-594a: Boot map without injection.mode → argv/mounts unchanged",
          next((l for l in log_b if l.startswith("compose") and " run -d " in l), ""),
          "compose -f x.yml run -d --name bbtg-R1-T1 --label bbtg.run=R1 -e TZ=UTC -e JAVA_TOOL_OPTIONS= scheduled --app.cleanup.cron=- --x=1 --spring.datasource.url=jdbc:h2:mem:x")
    rv, lines = res("boot-agent")
    rl = runline(lines)
    check("REQ-533b: Boot F7 agent map → agent/cfg mounts + -javaagent after jacoco",
          (("-e JAVA_TOOL_OPTIONS=%s %s " % (_JACOCO.replace("${TID}", "T1"), _AGENT_OPT)) in rl, rl.index(cfg_mount) < rl.index(" scheduled ") if cfg_mount in rl else False,
           ("-v %s:/bbtg-agent:ro" % agent_dir) in rl, rl.endswith(" scheduled --app.cleanup.cron=- --x=1 --spring.datasource.url=jdbc:mysql://db:3306/t_T1"),
           rv.get("seen"), rv.get("cfgAfter")),
          (True, True, True, True, "2", "false"))
    rv, lines = res("boot-deadline")
    check("REQ-533b: Boot F7 applied deadline = Started + 10s (기본값 원문, selftest 는 2s 로 단축해 동작 확인)",
          (rv.get("awaitError", "").startswith("agent target not registered within 2s"), 1500 <= int(rv.get("awaitMs", "0")) < 8000,
           "static final long BOOT_AGENT_DEADLINE_S = 10;" in sl_src, 'Long.getLong("test.scheduled.selftest.boot-agent-deadline-s", BOOT_AGENT_DEADLINE_S)' in sl_src,
           'Long.getLong("test.scheduled.selftest.quit-wait-ms", 2_000)' in sl_src), (True, True, True, True, True))
    rv, lines = res("boot-deadline-db")
    check("REQ-533b: awaitDb 도 Boot F7 applied 시한을 검사 (리뷰 #5)",
          (rv.get("awaitError", "").startswith("agent target not registered within 2s"), 1500 <= int(rv.get("awaitMs", "0")) < 8000), (True, True))


# ---------- 4c Task 11: F9 상주 실행 — placeholder·분 경계 fireAt·시계 이동 판정·v2 직렬화·가드·suppress 미적용 (NonBootProbe) ----------
# 오래 걸리는 실시간 시나리오(분 경계 발화 대기 ≤ 70s, 시계 창 46s)는 별도 JVM 3개(tid 별)로 다른 Java 검사와 동시에 돌린다(스위트 시간).
_T11_CU_CLS, _T11_C4J_CLS = "com.example.cu.ReportMain", "com.example.c4j.CronMain"
_T11_CU_TARGET = {"id": "cronutils:ReportMain#settleLoop:31@4e0d0d57", "class": _T11_CU_CLS, "method": "settleLoop", "line": 31,
                  "action": "cronutils_fire", "role": "target", "expr": "0 2 * * *"}
# common_lib selftest 의 agent_plan.plan 결과(_T5_CU_AGENT·_T5_HR_AGENT·_T5_C4J_AGENT)와 같은 입력 — 아래에서 Python serialize 로 골든과 같음을 다시 본다
_T11_CU_AGENT = {"sites": [{"id": "cronutils:ReportMain#reportLoop:22@dd41b12a", "class": _T11_CU_CLS, "method": "reportLoop", "line": 22,
                            "action": "cronutils_suppress", "role": "cohabitant", "of": "com.example.cu.ReportMain#report@0", "expr": "*/5 * * * *"},
                           _T11_CU_TARGET,
                           {"id": "cronutils:ReportMain#auditLoop:40@e98da815", "class": _T11_CU_CLS, "method": "auditLoop", "line": 40,
                            "action": "cronutils_suppress", "role": "cohabitant", "of": "com.example.cu.ReportMain#audit@1", "expr": "0 3 * * *"}],
                 "quartz": [], "clock": None}
_T11_HR_AGENT = {"sites": [], "quartz": [], "clock": {"scope": ["com.example.hr"], "target": "02:00", "zone": "UTC", "lead_ms": 30000}}
_T11_C4J_SUP = {"id": "cron4j:CronMain#main:19", "class": _T11_C4J_CLS, "method": "main", "line": 19, "action": "cron4j_suppress",
                "role": "cohabitant", "of": "com.example.c4j.CronMain#run@1", "expr": "*/10 * * * *"}
_T11_C4J_AGENT = {"sites": [{"id": "cron4j:CronMain#main:18", "class": _T11_C4J_CLS, "method": "main", "line": 18, "action": "cron4j_fire",
                             "role": "target", "expr": "0 2 * * *"}, _T11_C4J_SUP], "quartz": [], "clock": None}
# v2 골든 ①②③ — common_lib selftest _T5_V2_GOLDEN_1~3 리터럴 그대로 (3중 parity: Python serialize · AgentConfig.parse · Java serializeAgent)
_T11_V2_GOLDEN_1 = (
    "version=2\n"
    "site.1.id=cronutils:ReportMain#reportLoop:22@dd41b12a\nsite.1.class=com.example.cu.ReportMain\nsite.1.method=reportLoop\nsite.1.line=22\n"
    "site.1.action=cronutils_suppress\nsite.1.expr=*/5 * * * *\nsite.1.period_ms=\n"
    "site.2.id=cronutils:ReportMain#settleLoop:31@4e0d0d57\nsite.2.class=com.example.cu.ReportMain\nsite.2.method=settleLoop\nsite.2.line=31\n"
    "site.2.action=cronutils_fire\nsite.2.expr=0 2 * * *\nsite.2.period_ms=2000\n"
    "site.3.id=cronutils:ReportMain#auditLoop:40@e98da815\nsite.3.class=com.example.cu.ReportMain\nsite.3.method=auditLoop\nsite.3.line=40\n"
    "site.3.action=cronutils_suppress\nsite.3.expr=0 3 * * *\nsite.3.period_ms=\n")
_T11_V2_GOLDEN_2 = "version=2\nclock.scope=com.example.hr\nclock.target=02:00\nclock.zone=UTC\nclock.lead_ms=30000\n"
_T11_V2_GOLDEN_3 = (
    "version=2\n"
    "site.1.id=cron4j:CronMain#main:18\nsite.1.class=com.example.c4j.CronMain\nsite.1.method=main\nsite.1.line=18\n"
    "site.1.action=cron4j_fire\nsite.1.expr=0 2 * * *\nsite.1.period_ms=\n"
    "site.2.id=cron4j:CronMain#main:19\nsite.2.class=com.example.c4j.CronMain\nsite.2.method=main\nsite.2.line=19\n"
    "site.2.action=cron4j_fire\nsite.2.expr=*/10 * * * *\nsite.2.period_ms=\n")
_T11_MIXED_AGENT = {"sites": [{"id": "executor:PollService#start:42", "class": "com.example.exec.PollService", "method": "start", "line": 42,
                               "action": "suppress", "role": "cohabitant", "of": "x"}],
                    "quartz": [{"sched": "s", "fire": [], "pause": ["g.j"]}],
                    "clock": {"scope": ["com.example.hr", "com.example.util"], "target": "02:00:30", "zone": "Asia/Seoul", "lead_ms": 6000}}
_T11_MIXED_GOLDEN = ("version=2\nsite.1.id=executor:PollService#start:42\nsite.1.class=com.example.exec.PollService\nsite.1.method=start\nsite.1.line=42\n"
                     "site.1.action=suppress\nsite.1.period_ms=\nquartz.1.sched=s\nquartz.1.fire=\nquartz.1.pause=g.j\n"
                     "clock.scope=com.example.hr,com.example.util\nclock.target=02:00:30\nclock.zone=Asia/Seoul\nclock.lead_ms=6000\n")
_T11_CLOCK = {"scope": ["com.example.hr"], "target": "02:00", "zone": "UTC", "lead_ms": 30000}
# 키별 문자 집합 — Java 결과(ok / IllegalArgumentException)를 Python agent_plan.serialize(ok / ValueError)와 같은 입력으로 대조한다
_T11_CHARSET = [
    ("expr-ok", "ok", {"sites": [_T11_CU_TARGET], "quartz": []}),
    ("target-24", "error", {"sites": [], "quartz": [], "clock": dict(_T11_CLOCK, target="24:00")}),
    ("target-sec", "ok", {"sites": [], "quartz": [], "clock": dict(_T11_CLOCK, target="23:59:59")}),
    ("zone-utc9", "ok", {"sites": [], "quartz": [], "clock": dict(_T11_CLOCK, zone="UTC+9")}),
    ("zone-space", "error", {"sites": [], "quartz": [], "clock": dict(_T11_CLOCK, zone="UTC 9")}),
    ("scope-java", "error", {"sites": [], "quartz": [], "clock": dict(_T11_CLOCK, scope=["java.time"])}),
    ("scope-cover", "error", {"sites": [], "quartz": [], "clock": dict(_T11_CLOCK, scope=["com"])}),
    ("scope-c4j", "error", {"sites": [], "quartz": [], "clock": dict(_T11_CLOCK, scope=["com.example.hr", "it.sauronsoftware.cron4j"])}),
    ("scope-empty", "error", {"sites": [], "quartz": [], "clock": dict(_T11_CLOCK, scope=[])}),
    ("scope-comma", "error", {"sites": [], "quartz": [], "clock": dict(_T11_CLOCK, scope=["a,b"])}),
    ("clock-partial", "error", {"sites": [], "quartz": [], "clock": {k: v for k, v in _T11_CLOCK.items() if k != "zone"}}),
    ("lead-0", "error", {"sites": [], "quartz": [], "clock": dict(_T11_CLOCK, lead_ms=0)}),
    ("expr-dollar", "error", {"sites": [dict(_T11_CU_TARGET, expr="0 2 * * * $x")], "quartz": []}),
    ("expr-lead-space", "error", {"sites": [dict(_T11_CU_TARGET, expr=" 0 2 * * *")], "quartz": []}),
    ("expr-121", "error", {"sites": [dict(_T11_CU_TARGET, expr="1" * 121)], "quartz": []}),
    ("expr-missing", "error", {"sites": [{k: v for k, v in _T11_CU_TARGET.items() if k != "expr"}], "quartz": []}),
    ("expr-on-4b", "error", {"sites": [{"id": "executor:P#s:4", "class": "a.P", "method": "s", "line": 4, "action": "fire", "expr": "0 2 * * *"}], "quartz": []}),
    ("id-space", "error", {"sites": [dict(_T11_CU_TARGET, id="cronutils:Report Main#settleLoop:31@4e0d0d57")], "quartz": []}),
    ("id-201", "error", {"sites": [dict(_T11_CU_TARGET, id="c" * 201)], "quartz": []}),
    ("action-bad", "error", {"sites": [dict(_T11_CU_TARGET, action="cronutils_pause")], "quartz": []}),
    ("clock-empty-dict", "ok", {"sites": [], "quartz": [], "clock": {}}),
]


def _t11_start(base_props):
    """4c Task 11 시나리오 준비 + NonBootProbe 묶음 3개(tid T7·T8·T9)를 백그라운드로 시작한다. _t11_finish 가 기다려 검사한다."""
    import copy
    w = _WORK / "t11"
    maps = w / "maps"
    maps.mkdir(parents=True, exist_ok=True)
    proj = w / "proj"
    (proj / "src/main/resources").mkdir(parents=True, exist_ok=True)
    (proj / "src/main/resources/app.properties").write_text("# app config\napp.job.cron=0 3 * * *\nother.key=keep\n", encoding="iso-8859-1")
    runtime_json = w / "runtime.json"
    runtime_json.write_text(json.dumps({"runtime": "plain", "container_db": {"url": "jdbc:mysql://db:3306/app", "user": "app_user", "password": "s3cretpw"},
                                        "services": ["scheduled"], "wiremock_aliases": []}), encoding="utf-8")
    agent_dir, cfg_dir, ov_dir, logs_dir, runs = w / "bbtg-agent", w / "bbtg-agent-cfg", w / "bbtg-overlay", w / "logs", w / "runs"
    for d in (agent_dir, logs_dir, runs):
        d.mkdir(exist_ok=True)
    props = base_props + ["-Dtest.batch.launch-argv=" + json.dumps([FAKE, "compose", "-f", "x.yml", "run", "--rm"]), "-Dtest.batch.jacoco-opts=" + _JACOCO,
                          "-Dtest.scheduled.runtime-json=" + str(runtime_json), "-Dtest.scheduled.agent-dir=" + str(agent_dir),
                          "-Dtest.scheduled.agent-cfg-dir=" + str(cfg_dir), "-Dtest.scheduled.overlay-dir=" + str(ov_dir),
                          "-Dtest.scheduled.project-dir=" + str(proj), "-Dtest.scheduled.selftest.quit-wait-ms=200", "-Dtest.batch.run-dir=" + str(runs)]
    base = {"kind": "cron_main", "name": "com.example.hr.HrMain#main@0", "runtime": "plain", "form": "F9", "scheduler": "hand_rolled", "lifecycle": "resident",
            "trigger": {"kind": "clock.externalized", "overrides": []},
            "launch": {"runtime_main": {"main": "com.example.Main", "style": "main", "args_format": ""}},
            "overrides": _NB_OVERRIDES, "injection": {"mode": "none"},
            "readiness": {"kind": "log_literal", "value": "Scheduler started", "source": "main", "timeout_s": 3, "fire_lead_s": 30},
            "observe": {"window_s": 60}, "external_isolation": {"mode": "url_prefix"}, "cohabitants": [], "cohabitants_uncontrolled": []}

    def bm(name, **over):
        d = copy.deepcopy(base)
        d.update(copy.deepcopy(over))
        p = maps / (name + ".json")
        p.write_text(json.dumps(d), encoding="utf-8")
        return p

    def ready(kind="log_literal", value="Scheduler started", timeout_s=3, fire_lead_s=30):
        return {"kind": kind, "value": value, "source": "x", "timeout_s": timeout_s, "fire_lead_s": fire_lead_s}

    plans = {"T6": [], "T7": [], "T8": [], "T9": []}

    def sc(tid, sid, scenario, path, extra=(), conf=None, sprops=None):
        c = {"FAKE_DOCKER_LOG": str(logs_dir / (sid + ".log")), "FAKE_DOCKER_LOGS": "Scheduler started", "FAKE_DOCKER_ENV_GREP": "JAVA_TOOL_OPTIONS|APP_MODE|DB_PASSWORD"}
        c.update(conf or {})
        text = "".join("%s='%s'\n" % (k, str(v).replace("'", "'\\''")) for k, v in c.items())
        plans[tid].append({"id": sid, "args": [scenario, str(path)] + list(extra), "props": dict(sprops or {}), "conf": text})

    def wj(name, obj):
        return write_json("t11-" + name + ".json", obj)

    # ── 시계 이동 (REQ-537a·c, REQ-534c, REQ-552b) ──
    clock_agent = {"sites": [], "quartz": [], "clock": {"scope": ["com.example.hr"], "target": "02:00", "zone": "UTC", "lead_ms": 30000}}
    clk = dict(trigger={"kind": "clock.hardcoded", "overrides": []}, injection={"mode": "agent"}, agent=clock_agent,
               clock={"target": "02:00", "granularity": "minute", "compare": "equals", "zone": "UTC", "scope": ["com.example.hr"], "loop_sleep_ms": 1000,
                      "source": {"kind": "literal"}})
    shift = "BBTG_AGENT ready version=2 sites=0 clock=yes\nBBTG_AGENT clock action=shift offset_ms=-12345 target=2026-10-25T02:00:00Z fire_real_ms=${NOW_MS+%d}"
    first_read = "\nBBTG_AGENT clock first_read class=com.example.hr.HrMain"
    bm_clk = bm("clk", **clk)
    bm_clk71 = bm("clk71", observe={"window_s": 71}, **dict(clk, agent=dict(clock_agent, clock=dict(clock_agent["clock"], lead_ms=41000))))
    bm_clk1 = bm("clk1", readiness=ready(timeout_s=1), **clk)
    logs_clk = lambda ms, extra="": "Scheduler started\n" + (shift % ms) + extra  # noqa: E731
    sc("T9", "clk-ready", "start", bm_clk, conf={"FAKE_DOCKER_LOGS": logs_clk(30000)})
    sc("T9", "clk-close", "start", bm_clk, conf={"FAKE_DOCKER_LOGS": logs_clk(3000)})
    sc("T9", "clk-noshift", "start", bm_clk1, conf={"FAKE_DOCKER_LOGS": "Scheduler started\nBBTG_AGENT ready version=2 sites=0 clock=yes"})
    sc("T9", "clk-noread", "start", bm_clk, conf={"FAKE_DOCKER_LOGS": logs_clk(30000)}, sprops={"probe.awaitS": "2"})
    sc("T9", "clk-read", "start", bm_clk, conf={"FAKE_DOCKER_LOGS": logs_clk(30000, first_read)}, sprops={"probe.awaitS": "2"})
    sc("T9", "clk-outside", "start", bm_clk, conf={"FAKE_DOCKER_LOGS": logs_clk(30000, first_read)}, sprops={"probe.awaitS": "10", "probe.effectDelayMs": "1500"})
    exit_flag = str(logs_dir / "clk-outside-exited.flag")                               # 4c Task 17 fix #1: 효과 뒤 곧 종료 + 창 밖 → 종료 뒤 재집계 경로의 창 검사
    sc("T9", "clk-outside-exited", "start", bm_clk, conf={"FAKE_DOCKER_LOGS": logs_clk(30000, first_read), "FAKE_DOCKER_EXIT_FLAG": exit_flag},
       sprops={"probe.awaitS": "10", "probe.effectDelayMs": "1500", "probe.exitFlag": exit_flag})
    sc("T9", "clk-runfail", "start", bm_clk, conf={"FAKE_DOCKER_LOGS": logs_clk(30000), "FAKE_RUN_EXIT": "1"})
    # fix round 1 #2: fire_real_ms 가 long 범위 밖(20자리) → 파싱 실패도 fail closed 문구
    sc("T9", "clk-malformed", "start", bm_clk, conf={"FAKE_DOCKER_LOGS": "Scheduler started\nBBTG_AGENT clock action=shift offset_ms=1 target=2026-10-25T02:00:00Z "
                                                                         "fire_real_ms=99999999999999999999"})
    # fix round 1 #1: 창 상한 — fire_real_ms = 시작 + 8s, 효과 시작 + 40s(= fireAt + 32s) → fireAt + 30s 밖
    bm_clk45 = bm("clk45", observe={"window_s": 45}, **clk)
    sc("T6", "clk-late", "start", bm_clk45, conf={"FAKE_DOCKER_LOGS": logs_clk(8000, first_read)},
       sprops={"probe.awaitS": "45", "probe.effectDelayMs": "40000"})
    # F-I4: fire_real_ms = 준비 + 41s, 효과 fireAt + 5s, observe.window_s 71 (탐지기 공식 max(30, ceil(41000/1000)+30))
    sc("T8", "clk-window", "start", bm_clk71, conf={"FAKE_DOCKER_LOGS": logs_clk(41000, first_read)},
       sprops={"probe.awaitS": "71", "probe.effectDelayMs": "46000", "probe.within": "1"})
    # ── 분 경계 fireAt 실행 경로 (REQ-534a): ${FIRE_CRON_UNIX} overlay, fire_lead_s 10 → fireAt = ceilToMinute(now+10), 효과 fireAt+1s ──
    bm_min = bm("min", scheduler="cron4j", trigger={"kind": "cron4j.externalized", "overrides": ["--app.job.cron=${FIRE_CRON_UNIX}"]},
                cron={"dialect": "cron4j", "expr": "0 3 * * *", "zone": "UTC", "source": {"kind": "classpath_file"}},
                readiness=ready(fire_lead_s=10), observe={"window_s": 100})
    sc("T7", "min", "start", bm_min, sprops={"probe.awaitS": "100", "probe.effectAfterFireMs": "1000", "probe.within": "1"})
    # ── placeholder 치환·fireAt 규칙(정적, REQ-534a·c) ──
    ph_now, ph = "2026-10-17T09:00:12.500Z", {}

    def phm(name, overrides, **over):
        ph[name] = bm("ph-" + name, trigger={"kind": "cronutils.externalized", "overrides": overrides}, **over)

    phm("unix", ["--report.cron=${FIRE_CRON_UNIX}"], cron={"dialect": "unix", "zone": "UTC"})
    phm("unix-kst", ["--report.cron=${FIRE_CRON_UNIX}"], cron={"dialect": "unix", "zone": "Asia/Seoul"})
    phm("time-min", ["--close.time=${FIRE_TIME}"], clock={"granularity": "minute", "zone": "UTC"})
    phm("time-sec", ["--close.time=${FIRE_TIME}"], clock={"granularity": "second", "zone": "UTC"})
    phm("cron", ["--a=${FIRE_CRON}"])
    phm("mixed", ["--a=${FIRE_CRON_UNIX}", "--b=${FIRE_CRON}"], cron={"dialect": "unix", "zone": "UTC"})
    phm("mixed-time", ["--a=${FIRE_TIME}", "--b=${FIRE_CRON_QUARTZ}"], clock={"granularity": "minute", "zone": "UTC"})
    phm("none", [])
    for name in ph:
        sc("T9", "ph-" + name, "fire", ph[name], [ph_now, "30"])
    sc("T9", "ph-boundary", "fire", ph["unix"], ["2026-10-17T09:00:30Z", "30"])
    # ── agent 신호·v2 직렬화 (REQ-534b, REQ-552b) ──
    for name, agent in (("cu", _T11_CU_AGENT), ("c4j", _T11_C4J_AGENT), ("hr", _T11_HR_AGENT), ("v1", _T7_AGENT_1)):
        sc("T9", "sig-" + name, "signal", wj("sig-" + name, agent))
    for k, (agent, period, fires) in enumerate(((_T11_CU_AGENT, "2000", ()), (_T11_HR_AGENT, "-", ()), (_T11_C4J_AGENT, "-", ("cron4j:CronMain#main:19",)),
                                               (_T11_MIXED_AGENT, "-", ()))):
        sc("T9", "v2ser%d" % k, "serialize", wj("v2ser-%d" % k, agent), [period] + list(fires))
    for k, (agent, period, fires) in enumerate(((_T7_AGENT_1, "-", ()), (_T7_AGENT_2, "2000", ("timer:AuditTimer#init:31",)))):
        sc("T9", "v1ser%d" % k, "serialize", wj("v1ser-%d" % k, agent), [period] + list(fires))
    for name, _want, agent in _T11_CHARSET:
        sc("T9", "cs-" + name, "serialize", wj("cs-" + name, agent), ["-"])
    # ── 가드 (REQ-542a) ──
    spring_near = {"name": "a.X#m", "cron": "*/10 * * * * *", "zone": "UTC", "cron_dialect": "spring", "trigger": "scheduled.hardcoded"}
    guard_maps = {
        "neut": {"coexisting": [spring_near], "cohabitants": [{"name": "a.X#m", "neutralized_by": "agent"}]},
        "ctrl": {"coexisting": [spring_near], "cohabitants": [{"name": "a.X#m", "via": "override"}]},
        "unix": {"coexisting": [{"name": "u.A#m", "cron": "*/5 * * * *", "zone": "UTC", "cron_dialect": "unix", "trigger": "x.hardcoded"}]},
        "c4j-far": {"coexisting": [{"name": "c.B#m", "cron": "0 3 * * *", "zone": "UTC", "cron_dialect": "cron4j", "trigger": "x.hardcoded"}]},
        "c4j-near": {"coexisting": [{"name": "c.B#m", "cron": "* * * * *", "zone": "UTC", "cron_dialect": "cron4j", "trigger": "x.hardcoded"}]},
        "f9-c4j": {"cohabitants": [{"name": "com.example.c4j.CronMain#run@2", "form": "F9", "scheduler": "cron4j", "expr": "*/5 * * * *", "controllable": True}]},
        "f9-c4j-neut": {"cohabitants": [{"name": "com.example.c4j.CronMain#run@2", "form": "F9", "scheduler": "cron4j", "expr": "*/5 * * * *", "controllable": True,
                                         "via": "agent", "neutralized_by": "agent"}]},
        "f9-cu-unix": {"cohabitants": [{"name": "com.example.cu.ReportMain#audit@1", "form": "F9", "scheduler": "cron-utils", "expr": "*/5 * * * *", "controllable": True}]},
        "f9-cu-far": {"cohabitants": [{"name": "com.example.cu.ReportMain#audit@1", "form": "F9", "scheduler": "cron-utils", "expr": "0 3 * * *", "controllable": True}]},
        # final #3: cron-utils CRON4J 정의 동거(일·요일 AND) — 2026-10-17(토) 17일·월요일: unix OR 면 발화, cron4j AND 면 비발화
        "f9-cu-c4jdef": {"cohabitants": [{"name": "com.example.cu.ReportMain#audit@1", "form": "F9", "scheduler": "cron-utils", "expr": "* * 17 * 1", "controllable": True,
                                          "cron_dialect": "cron4j", "zone": "UTC"}]},
        "f9-cu-nodialect": {"cohabitants": [{"name": "com.example.cu.ReportMain#audit@1", "form": "F9", "scheduler": "cron-utils", "expr": "* * 17 * 1", "controllable": True}]},
        # final #3: 존 — 09:00Z = 18:00 KST: Asia/Seoul 이면 창 안 발화, 존 없으면(UTC 09시) 비발화
        "f9-cu-seoul": {"cohabitants": [{"name": "com.example.cu.ReportMain#audit@1", "form": "F9", "scheduler": "cron-utils", "expr": "* 18 * * *", "controllable": True,
                                         "cron_dialect": "unix", "zone": "Asia/Seoul"}]},
        "f9-cu-nozone": {"cohabitants": [{"name": "com.example.cu.ReportMain#audit@1", "form": "F9", "scheduler": "cron-utils", "expr": "* 18 * * *", "controllable": True}]},
        "f9-unc": {"cohabitants": [{"name": "com.example.c4j.CronMain#run@2", "form": "F9", "scheduler": "cron4j", "expr": "* * * * *", "controllable": False}],
                   "cohabitants_uncontrolled": ["com.example.c4j.CronMain#run@2"]},
    }
    for name, m in guard_maps.items():
        sc("T9", "g-" + name, "guard", wj("guard-" + name, dict({"kind": "cron_main", "trigger": {"kind": "x", "overrides": []}}, **m)),
           ["2026-10-17T09:00:00Z", "600"])
    sc("T9", "coexparse", "coexparse", "-", ["a.B#c=*/5 * * * *", "a.B#c=0 0 3 * * *", "a.B#c=0 0 3 * * ? 2099", "a.B#c=* * * *@Asia/Seoul",
                                             "a.B#c=0 3 * * *@Asia/Seoul"])
    # ── suppress 미적용 fail fast (S-I6, REQ-542a) ──
    cu_ready = ready("agent_marker", "BBTG_AGENT applied site=cronutils:ReportMain#settleLoop:31@4e0d0d57 action=cronutils_fire")
    bm_sup = bm("sup", scheduler="cron-utils", trigger={"kind": "cronutils.hardcoded", "overrides": []}, injection={"mode": "agent"},
                agent=dict(_T11_CU_AGENT, sites=_T11_CU_AGENT["sites"] + [dict(_T11_C4J_SUP)]), readiness=cu_ready,
                observe={"window_s": 5})           # final #5: suppress 대기 시한 = 준비 + max(5, observe.window_s) — 5초로 둬서 기존 시한 단언을 유지
    applied = lambda sid, action: "BBTG_AGENT applied site=%s action=%s" % (sid, action)  # noqa: E731
    a_target = applied("cronutils:ReportMain#settleLoop:31@4e0d0d57", "cronutils_fire")
    a_report = applied("cronutils:ReportMain#reportLoop:22@dd41b12a", "cronutils_suppress")
    a_audit = applied("cronutils:ReportMain#auditLoop:40@e98da815", "cronutils_suppress") + " count=3"
    a_c4j = applied("cron4j:CronMain#main:19", "cron4j_suppress")
    sc("T9", "sup-missing", "start", bm_sup, conf={"FAKE_DOCKER_LOGS": "\n".join(["x", a_target, a_report, a_c4j])})
    sc("T9", "sup-all", "start", bm_sup, conf={"FAKE_DOCKER_LOGS": "\n".join(["x", a_target, a_report, a_audit, a_c4j])})
    bm_sup_win = bm("sup-win", scheduler="cron-utils", trigger={"kind": "cronutils.hardcoded", "overrides": []}, injection={"mode": "agent"},
                    agent=dict(_T11_CU_AGENT, sites=_T11_CU_AGENT["sites"] + [dict(_T11_C4J_SUP)]), readiness=cu_ready,
                    observe=dict(base.get("observe") or {}, window_s=9))
    sc("T9", "sup-missing-win", "start", bm_sup_win,
       conf={"FAKE_DOCKER_LOGS": "\n".join(["x", a_target, a_report, a_c4j])})
    # cron_main 엔트리의 4b suppress 동거(같은 main 의 executor 등록)도 같은 규칙 / 4b 엔트리(executor_task)는 4b 동작 그대로(검사 없음)
    ex_sup = {"id": "executor:Poll#start:42", "class": "com.example.Poll", "method": "start", "line": 42, "action": "suppress", "role": "cohabitant", "of": "x"}
    bm_sup4b = bm("sup-4bsite", scheduler="cron4j", trigger={"kind": "cron4j.hardcoded", "overrides": []}, injection={"mode": "agent"},
                  agent={"sites": [dict(_T11_C4J_AGENT["sites"][0]), ex_sup], "quartz": [], "clock": None},
                  readiness=ready("agent_marker", applied("cron4j:CronMain#main:18", "cron4j_fire")), observe={"window_s": 5})
    sc("T9", "sup-4bsite", "start", bm_sup4b, conf={"FAKE_DOCKER_LOGS": "x\n" + applied("cron4j:CronMain#main:18", "cron4j_fire")})
    bm_4b = bm("sup-4bentry", kind="executor_task", scheduler=None, trigger={"kind": "executor.hardcoded", "overrides": []}, injection={"mode": "agent"},
               agent={"sites": [dict(ex_sup, role="target", action="fire"), dict(ex_sup, id="timer:Audit#init:31", line=31)], "quartz": []},
               readiness=ready("agent_marker", "BBTG_AGENT applied site=executor:Poll#start:42 action=fire"))
    sc("T9", "sup-4bentry", "start", bm_4b, conf={"FAKE_DOCKER_LOGS": "x\nBBTG_AGENT applied site=executor:Poll#start:42 action=fire"})
    # ── 런처 토큰: cronutils id(@ 포함) --bbtg.agent.fire, period 는 FIRE_ACTIONS 사이트에 (REQ-536b·c) ──
    sc("T9", "cu-tok", "start", bm_sup, ["--bbtg.agent.fire=cronutils:ReportMain#auditLoop:40@e98da815", "--bbtg.agent.period-ms=2000"],
       conf={"FAKE_DOCKER_LOGS": "\n".join(["x", a_target, a_report, a_audit, a_c4j])})
    # ── T9-c: JAVA_TOOL_OPTIONS -D 경로에서 bbtg.agent.test. 키 거부 (대소문자 무시) ──
    for k, key in enumerate(("bbtg.agent.test.fail-cron", "BBTG.Agent.Test.clock-trace")):
        sc("T9", "agtest%d" % k, "start", bm("agtest%d" % k, overrides=_NB_OVERRIDES + [{"key": key, "source": {"kind": "sysprop"}, "via": "jvm_sysprop", "role": "schedule"}]),
           ["--%s=c4j-pre" % key])
    procs = {}
    env = dict(os.environ)
    env.pop("JAVA_TOOL_OPTIONS", None)
    env["BBTG_SCHED_SECRET_VALUES"] = '["s3cretpw"]'
    for tid, items in plans.items():
        plan = write_json("t11-plan-%s.json" % tid, items)
        e = dict(env, FAKE_DOCKER_CONF=str(w / ("conf-%s.sh" % tid)))
        cmd = [JAVA, "-Dfile.encoding=UTF-8", "-Dstdout.encoding=UTF-8", "-cp", CP] + props + ["-Dprobe.tid=" + tid, PKG + ".NonBootProbe", "batch", str(plan)]
        out, err = open(w / ("%s.out" % tid), "w"), open(w / ("%s.err" % tid), "w")
        procs[tid] = (subprocess.Popen(cmd, stdout=out, stderr=err, env=e), out, err)
        _T11_PROCS.append(procs[tid][0])
    return {"w": w, "procs": procs, "logs": logs_dir, "cfg_dir": cfg_dir, "agent_dir": agent_dir, "ov_dir": ov_dir, "t0": time.time()}


def _t11_finish(st):
    import datetime as _dt
    from common_lib import agent_plan as _ap, readiness as _rd   # noqa: E402
    w, results, stderrs = st["w"], {}, {}
    for tid, (p, out, err) in st["procs"].items():
        try:
            p.wait(timeout=240)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
        out.close()
        err.close()
        text = (w / ("%s.out" % tid)).read_text(encoding="utf-8")
        stderrs[tid] = (w / ("%s.err" % tid)).read_text(encoding="utf-8")
        if "=== END" not in text:
            check("NonBootProbe t11 batch %s 완주" % tid, (p.returncode, stderrs[tid][-1500:]), (0, ""))
        for sid, (rv, _inv) in segments(text).items():
            log = st["logs"] / (sid + ".log")
            results[sid] = (rv, log.read_text(encoding="utf-8").splitlines() if log.exists() else [])
    print("  (t11 NonBootProbe 묶음 %.1fs, 다른 검사와 동시)" % (time.time() - st["t0"]))

    def res(sid):
        return results.get(sid, ({}, []))

    def runline(lines):
        return next((l for l in lines if l.startswith("compose") and " run -d " in l), "")

    def ms(iso):
        try:
            fmt = "%Y-%m-%dT%H:%M:%S.%fZ" if "." in iso else "%Y-%m-%dT%H:%M:%SZ"
            return int(_dt.datetime.strptime(iso, fmt).replace(tzinfo=_dt.timezone.utc).timestamp() * 1000)
        except (TypeError, ValueError):
            return None

    def num(rv, key):
        try:
            return int(rv.get(key))
        except (TypeError, ValueError):
            return None

    # ── placeholder·fireAt (REQ-534a·c) ──
    got = {n: (res("ph-" + n)[0].get("fireAt"), res("ph-" + n)[0].get("args")) for n in
           ("unix", "unix-kst", "time-min", "time-sec", "cron", "none", "boundary")}
    check("REQ-534a: ${FIRE_CRON_UNIX} substituted with m h d M * at ceilToMinute(now+lead)",
          (got["unix"], got["unix-kst"], got["boundary"]),
          (("2026-10-17T09:01:00Z", "--report.cron=1 9 17 10 *"), ("2026-10-17T09:01:00Z", "--report.cron=1 18 17 10 *"),
           ("2026-10-17T09:01:00Z", "--report.cron=1 9 17 10 *")))
    check("REQ-534c: ${FIRE_TIME} HH:mm (minute) / HH:mm:ss (second)", (got["time-min"], got["time-sec"]),
          (("2026-10-17T09:01:00Z", "--close.time=09:01"), ("2026-10-17T09:00:42.500Z", "--close.time=09:00:42")))
    check("REQ-534a: ${FIRE_CRON} keeps now+lead (second unit); no placeholder → no fireAt",
          (got["cron"], got["none"]), (("2026-10-17T09:00:42.500Z", "--a=42 0 9 17 10 *"), ("null", "")))
    check("REQ-534a: mixed placeholder units → IllegalArgumentException",
          [res("ph-" + n)[0].get("fireAt") for n in ("mixed", "mixed-time")],
          ["IllegalArgumentException: mixed fire placeholder units (minute and second) in one entry"] * 2)
    rv, lines = res("min")
    fa = ms(rv.get("fireAt"))
    t0 = num(rv, "t0")
    ov = rv.get("overlay", "").split("|")
    want = None
    if fa is not None:
        z = _dt.datetime.fromtimestamp(fa / 1000, _dt.timezone.utc)
        want = "app.job.cron=%d %d %d %d *" % (z.minute, z.hour, z.day, z.month)
    check("REQ-534a: fireAt() returns the minute boundary; assertFiredWithin range [fireAt-1s, fireAt+30s]",
          (rv.get("error"), fa is not None and fa % 60000 == 0, fa is not None and t0 is not None and 10000 <= fa - t0 <= 71000,
           want in ov, rv.get("seen"), rv.get("awaitError"), rv.get("within"),
           fa is not None and num(rv, "firstEffectAt") is not None and 0 <= num(rv, "firstEffectAt") - fa <= 30000),
          (None, True, True, True, "2", None, "ok", True))
    # ── agent 신호 (Review Focus 1) ──
    sigs = [res("sig-" + n)[0].get("sig") for n in ("cu", "c4j", "hr", "v1")]
    check("REQ-534b: Java agentSignal uses the site action (cronutils_fire)", sigs,
          ["BBTG_AGENT applied site=cronutils:ReportMain#settleLoop:31@4e0d0d57 action=cronutils_fire",
           "BBTG_AGENT applied site=cron4j:CronMain#main:18 action=cron4j_fire", "null",
           "BBTG_AGENT applied site=executor:PollService#start:42 action=fire"])
    check("REQ-534b: Java agentSignal == Python readiness.agent_signal (same agents)", sigs,
          [_rd.agent_signal(a) or "null" for a in (_T11_CU_AGENT, _T11_C4J_AGENT, _T11_HR_AGENT, _T7_AGENT_1)])
    # ── v2 직렬화 3중 parity (REQ-552b) ──
    goldens = [_T11_V2_GOLDEN_1, _T11_V2_GOLDEN_2, _T11_V2_GOLDEN_3, _T11_MIXED_GOLDEN]
    check("REQ-552b: Java serializeAgent v2 equals Python goldens ①②③; v1 4b goldens unchanged",
          ([res("v2ser%d" % k)[0].get("ser") for k in range(4)], [res("v1ser%d" % k)[0].get("ser") for k in range(2)]),
          ([g.replace("\n", "|") for g in goldens], [_T7_GOLDEN_1.replace("\n", "|"), _T7_GOLDEN_2.replace("\n", "|")]))
    check("REQ-552b: v2 goldens = Python agent_plan.serialize (golden literals not stale)",
          [_ap.serialize(_T11_CU_AGENT, period_ms=2000), _ap.serialize(_T11_HR_AGENT), _ap.serialize(_T11_C4J_AGENT, fire_sites=("cron4j:CronMain#main:19",)),
           _ap.serialize(_T11_MIXED_AGENT)], goldens)

    def py_kind(agent):
        try:
            _ap.serialize(agent)
            return "ok"
        except ValueError:
            return "error"
    java_kinds = []
    for name, _w, _a in _T11_CHARSET:
        s = res("cs-" + name)[0].get("ser") or ""
        java_kinds.append("error" if s.startswith("IllegalArgumentException") else ("ok" if s.startswith("version=") else s[:60]))
    check("REQ-552b: per-key charsets identical to Python (Java ok/IllegalArgumentException == Python ok/ValueError)",
          list(zip([n for n, _w, _a in _T11_CHARSET], java_kinds)), list(zip([n for n, _w, _a in _T11_CHARSET], [py_kind(a) for _n, _w, a in _T11_CHARSET])))
    check("REQ-552b: per-key charset outcomes (literal)", java_kinds, [want for _n, want, _a in _T11_CHARSET])
    # ── 시계 이동 (REQ-537a·c, REQ-534c) ──
    rv, lines = res("clk-ready")
    fa, t0 = ms(rv.get("fireAt")), num(rv, "t0")
    rv_c = res("clk-close")[0]
    mclose = re.match(r"AssertionError: SUT ready too close to fire time \(ready (\S+), fire (\S+)\); raise --fire-lead$", rv_c.get("error", ""))
    fclose = ms(mclose.group(2)) if mclose else None
    check("REQ-537a: clock fireAt = fire_real_ms and ready-too-close check applies with default lead",
          (rv.get("error"), fa is not None and t0 is not None and 29000 <= fa - t0 <= 31500,
           bool(mclose), fclose is not None and t0 is not None and 2000 <= fclose - t0 <= 4500, "stop -t 10 bbtg-R1-T9" in res("clk-close")[1]),
          (None, True, True, True, True))
    rv, lines = res("clk-noshift")
    check("REQ-537c: no shift line within readiness → 'clock shift not effective: agent shift signal missing'",
          (rv.get("error"), "stop -t 10 bbtg-R1-T9" in lines, rv.get("cfgAfter"), 900 <= (num(rv, "elapsed_ms") or 0) < 6000),
          ("AssertionError: clock shift not effective: agent shift signal missing", True, "false", True))
    rv, lines = res("clk-noread")
    check("REQ-537c: effect timeout without first_read → 'clock shift not effective: no app-scope time read (scope=com.example.hr)'",
          (rv.get("awaitError"), "stop -t 10 bbtg-R1-T9" in lines, rv.get("cfgAfter")),
          ("clock shift not effective: no app-scope time read (scope=com.example.hr)", True, "false"))
    rv, lines = res("clk-read")
    check("REQ-537c: effect timeout with first_read → resident effect not observed",
          (rv.get("awaitError") or "").startswith("resident effect not observed within 2s"), True)
    rv, lines = res("clk-outside")
    mo = re.fullmatch(r"clock shift fired outside window \(fireAt=(\S+), observed=(\S+)\)", rv.get("awaitError") or "")
    check("REQ-537a: effect outside window → 'clock shift fired outside window (fireAt=…, observed=…)'",
          (bool(mo), mo is not None and ms(mo.group(1)) == ms(rv.get("fireAt")), mo is not None and ms(mo.group(2)) is not None and num(rv, "firstEffectAt") is not None and abs(ms(mo.group(2)) - num(rv, "firstEffectAt")) <= 1,
           "stop -t 10 bbtg-R1-T9" in lines),
          (True, True, True, True))
    rv, lines = res("clk-outside-exited")
    mo = re.fullmatch(r"clock shift fired outside window \(fireAt=(\S+), observed=(\S+)\)", rv.get("awaitError") or "")
    check("REQ-537a: effect then SUT exit, effect outside window → post-exit recount path also fails 'clock shift fired outside window' (not SUT exited)",
          (bool(mo), mo is not None and ms(mo.group(1)) == ms(rv.get("fireAt")), "stop -t 10 bbtg-R1-T9" in lines), (True, True, True))
    rv, lines = res("clk-late")
    mo = re.fullmatch(r"clock shift fired outside window \(fireAt=(\S+), observed=(\S+)\)", rv.get("awaitError") or "")
    late = (ms(mo.group(2)) - ms(mo.group(1))) if mo and ms(mo.group(1)) is not None and ms(mo.group(2)) is not None else None
    check("REQ-537a: effect after fireAt+30s → 'clock shift fired outside window' (upper bound)",
          (bool(mo), late is not None and 30000 < late <= 36000, rv.get("seen"), "stop -t 10 bbtg-R1-T6" in lines, rv.get("cfgAfter")),
          (True, True, None, True, "false"))
    rv, lines = res("clk-malformed")
    check("REQ-537c: unparseable fire_real_ms (beyond long) → 'clock shift not effective: agent shift signal missing'",
          (rv.get("error"), "stop -t 10 bbtg-R1-T9" in lines, rv.get("cfgAfter")),
          ("AssertionError: clock shift not effective: agent shift signal missing", True, "false"))
    rv, lines = res("clk-window")
    fa, t0, fe = ms(rv.get("fireAt")), num(rv, "t0"), num(rv, "firstEffectAt")
    check("REQ-534c: clock fake log fire_real_ms = ready + 41s, effect at fireAt+5s → within window (observe.window_s 71)",
          (rv.get("error"), rv.get("seen"), rv.get("awaitError"), rv.get("within"), fa is not None and t0 is not None and 40000 <= fa - t0 <= 42500,
           fa is not None and fe is not None and 3500 <= fe - fa <= 8000),
          (None, "2", None, "ok", True, True))
    # ── v2 cfg 쓰기·마운트·삭제 (모든 종료 경로, REQ-552b) ──
    rv, lines = res("clk-ready")
    cfg_mount = "-v %s:/bbtg-agent-cfg.properties:ro" % (st["cfg_dir"] / "T9.properties")
    check("REQ-552b: agent cfg v2 written/mounted/deleted like v1 (all exit paths)",
          (rv.get("cfg"), cfg_mount in runline(lines), ("-v %s:/bbtg-agent:ro" % st["agent_dir"]) in runline(lines), rv.get("cfgAfter"),
           [res(s)[0].get("cfgAfter") for s in ("clk-close", "clk-noshift", "clk-noread", "clk-outside", "clk-runfail", "sup-missing")],
           (res("clk-runfail")[0].get("error") or "").startswith("AssertionError: scheduled container start failed")),
          (_T11_V2_GOLDEN_2.replace("\n", "|"), True, True, "false", ["false"] * 6, True))
    # ── 가드 (REQ-542a) ──
    g = {n: (res("g-" + n)[0].get("guard") or "")[:5] for n in ("neut", "ctrl", "unix", "c4j-far", "c4j-near", "f9-c4j", "f9-c4j-neut", "f9-cu-unix", "f9-cu-far", "f9-unc")}
    check("REQ-542a: guard skips cohabitants neutralized_by agent", (g["neut"], g["ctrl"], g["f9-c4j-neut"], g["f9-unc"]), ("OK", "FAIL ", "OK", "OK"))
    g3 = {n: (res("g-" + n)[0].get("guard") or "")[:5] for n in ("f9-cu-c4jdef", "f9-cu-nodialect", "f9-cu-seoul", "f9-cu-nozone")}
    check("REQ-542a(final #3): F9 동거 가드는 cohabitants[].cron_dialect·zone 을 쓴다 (cron4j AND·Asia/Seoul; 없으면 필드 수·UTC)",
          (g3["f9-cu-c4jdef"], g3["f9-cu-nodialect"], g3["f9-cu-seoul"], g3["f9-cu-nozone"]), ("OK", "FAIL ", "FAIL ", "OK"))
    check("REQ-542a: guard evaluates unix/cron4j cohabitant crons (5 fields)",
          (g["unix"], g["c4j-far"], g["c4j-near"], g["f9-c4j"], g["f9-cu-unix"], g["f9-cu-far"],
           "com.example.c4j.CronMain#run@2" in (res("g-f9-c4j")[0].get("guard") or "")),
          ("FAIL ", "OK", "FAIL ", "FAIL ", "FAIL ", "OK", True))
    parsed = (res("coexparse")[0].get("parsed") or "").split(" ;; ")
    check("REQ-542a: coexisting-crons sys prop 5-field item → unix",
          (parsed[:3], parsed[3:4] and "5, 6 또는 7" in parsed[3], parsed[4:5]),
          (["a.B#c|*/5 * * * *|UTC|unix", "a.B#c|0 0 3 * * *|UTC|spring", "a.B#c|0 0 3 * * ? 2099|UTC|quartz"], True, ["a.B#c|0 3 * * *|Asia/Seoul|unix"]))
    # ── suppress 미적용 (S-I6) ──
    rv, lines = res("sup-missing")
    check("REQ-542a: cohabitant suppress site without applied line by readiness → 'agent suppress not applied: <site id>'",
          (rv.get("error"), "stop -t 10 bbtg-R1-T9" in lines, rv.get("readyAt"), 4500 <= (num(rv, "elapsed_ms") or 0) < 12000),
          ("AssertionError: agent suppress not applied: cronutils:ReportMain#auditLoop:40@e98da815", True, None, True))
    rv, _l = res("sup-missing-win")
    check("REQ-542a(final #5): suppress applied 대기 시한 = 준비 + max(READY_MARGIN_S, observe.window_s) — 준비 뒤 늦게 루프에 들어가는 동거를 거짓 실패시키지 않는다",
          (rv.get("error"), 8500 <= (num(rv, "elapsed_ms") or 0) < 16000), ("AssertionError: agent suppress not applied: cronutils:ReportMain#auditLoop:40@e98da815", True))
    rv, lines = res("sup-all")
    check("REQ-542a: all suppress sites applied → passes", (rv.get("error"), rv.get("readyAt") not in (None, "null"), rv.get("cfgAfter")), (None, True, "false"))
    check("REQ-542a: cron_main entry with a 4b suppress cohabitant → same rule; 4b entry (executor_task) unchanged (no suppress check)",
          (res("sup-4bsite")[0].get("error"), res("sup-4bentry")[0].get("error")),
          ("AssertionError: agent suppress not applied: executor:Poll#start:42", None))
    # ── 런처 토큰 (REQ-536b·c) ──
    cfg = (res("cu-tok")[0].get("cfg") or "").split("|")
    check("REQ-536c: --bbtg.agent.fire=<cronutils id with @> → <lib>_suppress becomes <lib>_fire; period_ms on FIRE_ACTIONS sites only",
          (res("cu-tok")[0].get("error"), [l for l in cfg if l.endswith((".action=cronutils_fire", ".action=cronutils_suppress", ".action=cron4j_suppress"))],
           [l for l in cfg if ".period_ms=" in l]),
          (None, ["site.1.action=cronutils_suppress", "site.2.action=cronutils_fire", "site.3.action=cronutils_fire", "site.4.action=cron4j_suppress"],
           ["site.1.period_ms=", "site.2.period_ms=2000", "site.3.period_ms=2000", "site.4.period_ms="]))
    # ── T9-c ──
    check("SEC (4c T9-c): ScheduledLauncher JAVA_TOOL_OPTIONS path rejects bbtg.agent.test. -D keys (case-insensitive), no docker run",
          [((res("agtest%d" % k)[0].get("error") or "").startswith("IllegalArgumentException: JAVA_TOOL_OPTIONS key not allowed (agent test switch prefix"),
            bool(runline(res("agtest%d" % k)[1]))) for k in range(2)],
          [(True, False)] * 2)


def main():
    try:
        _marker_checks()
        if _JAVA_SKIP_REASON:
            skip("REQ-112~136, 162, 166 (JVM)", _JAVA_SKIP_REASON)
        else:
            run_checks()
    finally:
        for proc in _T11_PROCS:                                                          # 자기가 띄운 PID 만 정리
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        shutil.rmtree(_WORK, ignore_errors=True)
    ok = sum(1 for r in _results if r[1])
    total = len(_results)
    for name, passed, actual, expected in _results:
        if not passed:
            print("  ❌ %s\n     actual:   %r\n     expected: %r" % (name, actual, expected))
    for name, reason in _skips:
        print("  ⏭  SKIP %s — %s" % (name, reason))
    print("generate-scheduled-tests selftest: %d/%d passed, %d skipped" % (ok, total, len(_skips)))
    return 0 if ok == total else 1


if __name__ == "__main__":
    sys.exit(main())
