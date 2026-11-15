# -*- coding: utf-8 -*-
"""source_layout selftest (4d Task 3, REQ-589a·b·c, REQ-594a, REQ-600a)."""
from __future__ import annotations

import importlib.util
import json
import shutil
import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_REPO = _HERE.parent.parent.parent


def _pom(body="", parent="", artifact="app", packaging=None):
    pack = "<packaging>%s</packaging>" % packaging if packaging else ""
    return ('<?xml version="1.0"?><project xmlns="http://maven.apache.org/POM/4.0.0">'
            "<modelVersion>4.0.0</modelVersion>%s<groupId>g</groupId><artifactId>%s</artifactId><version>1</version>%s%s</project>"
            % (parent, artifact, pack, body))


def _write(base, rel, text):
    target = Path(base) / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def _err(call):
    try:
        call()
    except Exception as exc:  # noqa: BLE001
        return "%s: %s" % (type(exc).__name__, exc)
    return None


def run(check, skips, jdk):
    from common_lib import source_layout as sl

    tmp_dirs = []

    def tmp():
        directory = Path(tempfile.mkdtemp(prefix="cl-layout-"))
        tmp_dirs.append(directory)
        return directory

    try:
        _run(check, skips, sl, tmp)
    finally:
        for directory in tmp_dirs:
            shutil.rmtree(str(directory), ignore_errors=True)


def _run(check, skips, sl, tmp):
    # ── REQ-589a: Maven modules ──
    root = tmp()
    _write(root, "pom.xml", _pom("<modules><module>a</module></modules>", packaging="pom", artifact="root"))
    _write(root, "a/pom.xml", _pom("<modules><module>b</module></modules>", packaging="pom", artifact="a"))
    _write(root, "a/b/pom.xml", _pom(artifact="b"))
    layout = sl.maven_layout(root)
    check("REQ-589a: maven <modules> recursion depth 4, pom packaging excluded from targets",
          (set(m.path for m in layout.modules), tuple(m.path for m in layout.targets()), layout.module("a").packaging, layout.module("a/b").name),
          ({".", "a", "a/b"}, ("a/b",), "pom", "b"))
    deep = tmp()
    _write(deep, "pom.xml", _pom("<modules><module>m1</module></modules>", packaging="pom"))
    for index in range(1, 6):
        nested = "/".join("m%d" % n for n in range(1, index + 1))
        body = "<modules><module>m%d</module></modules>" % (index + 1) if index < 5 else ""
        _write(deep, nested + "/pom.xml", _pom(body, packaging="pom" if index < 5 else None, artifact=nested.replace("/", "-")))
    deep_layout = sl.maven_layout(deep)
    check("REQ-589a: maven depth limit 4 keeps m1..m4 and warns on m5",
          (len(deep_layout.modules), deep_layout.warnings), (5, ("maven_modules_depth_exceeded: m1/m2/m3/m4/m5",)))

    prof = tmp()
    _write(prof, "pom.xml", _pom("<modules><module>a</module></modules><profiles><profile><id>extra</id><modules><module>x</module></modules></profile></profiles>",
                                 packaging="pom"))
    _write(prof, "a/pom.xml", _pom(artifact="a"))
    _write(prof, "x/pom.xml", _pom(artifact="x"))
    check("REQ-589a: maven profile modules only when profile enabled",
          (sorted(m.path for m in sl.maven_layout(prof).modules), sorted(m.path for m in sl.maven_layout(prof, profiles=("extra",)).modules)),
          ([".", "a"], [".", "a", "x"]))

    # parent relativePath
    par = tmp()
    parent_ref = "<parent><groupId>g</groupId><artifactId>p</artifactId><version>1</version><relativePath>../pom.xml</relativePath></parent>"
    _write(par, "pom.xml", _pom("<modules><module>c</module></modules><build><sourceDirectory>src/java</sourceDirectory></build>"
                                "<properties><maven.compiler.release>11</maven.compiler.release></properties>", packaging="pom", artifact="p"))
    _write(par, "c/pom.xml", _pom(parent=parent_ref, artifact="c"))
    inherited = sl.maven_layout(par).module("c")
    check("REQ-589a: parent relativePath inside repo inherits sourceDirectory",
          (inherited.source_roots, inherited.java_release), (("src/java",), 11))
    outside = tmp()
    _write(outside, "repo/pom.xml", _pom(parent="<parent><groupId>g</groupId><artifactId>p</artifactId><version>1</version><relativePath>../up/pom.xml</relativePath></parent>"))
    _write(outside, "up/pom.xml", _pom("<build><sourceDirectory>src/other</sourceDirectory></build>", artifact="p"))
    out_layout = sl.maven_layout(outside / "repo")
    check("REQ-589a: parent relativePath outside repo -> defaults + warning maven_parent_outside_repo",
          (out_layout.module(".").source_roots, out_layout.warnings), (("src/main/java",), ("maven_parent_outside_repo: ../up/pom.xml",)))

    # ── REQ-589c: Maven source roots ──
    src = tmp()
    helper = ("<plugins><plugin><groupId>org.codehaus.mojo</groupId><artifactId>build-helper-maven-plugin</artifactId><executions><execution>"
              "<goals><goal>add-source</goal></goals><configuration><sources><source>gen/java</source></sources></configuration></execution></executions></plugin></plugins>")
    _write(src, "pom.xml", _pom("<build><sourceDirectory>src/java</sourceDirectory><resources><resource><directory>src/res</directory></resource></resources>"
                                "<testSourceDirectory>src/t</testSourceDirectory>" + helper + "</build>"))
    mod = sl.maven_layout(src).module(".")
    check("REQ-589c: maven sourceDirectory/resources/testSourceDirectory/build-helper add-source",
          (mod.source_roots, mod.resource_roots, mod.test_source_root, mod.output_dir), (("src/java", "gen/java"), ("src/res",), "src/t", "target/classes"))

    props = tmp()
    _write(props, "pom.xml", _pom("<properties><gen>generated</gen></properties><build><sourceDirectory>${project.basedir}/src/${gen}</sourceDirectory>"
                                  "<testSourceDirectory>${basedir}/t</testSourceDirectory></build>"))
    resolved = sl.maven_layout(props).module(".")
    bad = tmp()
    _write(bad, "pom.xml", _pom("<build><sourceDirectory>${foo}/x</sourceDirectory></build>"))
    check("REQ-589c: ${project.basedir}/${basedir}/<properties> resolved, unresolved -> build_unsupported: maven property unresolved: foo",
          (resolved.source_roots, resolved.test_source_root, _err(lambda: sl.maven_layout(bad))),
          (("src/generated",), "t", "LayoutError: build_unsupported: maven property unresolved: foo"))

    # ── REQ-589b: Gradle settings ──
    gr = tmp()
    _write(gr, "settings.gradle", "rootProject.name = 'mm-root'\ninclude 'common', 'batch-app'\ninclude(':x')\ninclude(':a:b')\n"
                                  "project(':x').projectDir = file('custom/dir')\n")
    _write(gr, "build.gradle", "plugins { id 'java' }\n")
    glayout = sl.gradle_layout(gr)
    names = {m.path: m.name for m in glayout.modules}
    check("REQ-589b: gradle settings include literals + project(':x').projectDir",
          (set(names), names["."], names["batch-app"], names["custom/dir"], names["a/b"]),
          ({".", "common", "batch-app", "custom/dir", "a/b"}, "mm-root", ":batch-app", ":x", ":a:b"))
    tasks = [sl.gradle_task_path(glayout.module(".") , "bootJar"), sl.gradle_task_path(glayout.module("batch-app"), "bootJar"),
             sl.gradle_task_path(glayout.module("a/b"), "test"), sl.gradle_task_path(glayout.module("custom/dir"), "bootJar")]
    check("REQ-589b: gradle_task_path root/:batch-app/:a:b/:x (no '::')",
          (tasks, any("::" in t for t in tasks)), (["bootJar", ":batch-app:bootJar", ":a:b:test", ":x:bootJar"], False))
    kts = tmp()
    _write(kts, "settings.gradle.kts", 'include(":svc")\ninclude("lib", "app")\n')
    check("REQ-589b: gradle kts include() literals", sorted(m.path for m in sl.gradle_layout(kts).modules), [".", "app", "lib", "svc"])

    dyn = tmp()
    _write(dyn, "settings.gradle", "['a', 'b'].each { include it }\n")
    _write(dyn, "build.gradle", "")
    _write(dyn, "a/build.gradle", "")
    _write(dyn, "b/build.gradle.kts", "")
    _write(dyn, "c/readme.txt", "x")
    _write(dyn, "d/e/build.gradle", "")
    dlayout = sl.gradle_layout(dyn)
    check("REQ-589b: gradle dynamic include -> warning gradle_settings_dynamic + subdirs with build.gradle",
          (sorted(m.path for m in dlayout.modules), "gradle_settings_dynamic" in dlayout.warnings),
          ([".", "a", "b", "d/e"], True))
    var = tmp()
    _write(var, "settings.gradle", "def mods = ['a']\ninclude(*mods)\n")
    _write(var, "a/build.gradle", "")
    check("REQ-589b: gradle include of variable is dynamic", "gradle_settings_dynamic" in sl.gradle_layout(var).warnings, True)

    # ── REQ-589c: Gradle sourceSets ──
    ss = tmp()
    _write(ss, "build.gradle", "plugins { id 'java' }\nsourceSets {\n  main {\n    java { srcDirs = ['src/java', \"gen/java\"] }\n"
                               "    resources { srcDir 'src/res' }\n  }\n  test {\n    java { srcDir 'src/t' }\n  }\n}\n")
    smod = sl.gradle_layout(ss).module(".")
    check("REQ-589c: gradle sourceSets literals (srcDirs list, srcDir call)",
          (smod.source_roots, smod.resource_roots, smod.test_source_root, smod.output_dir),
          (("src/java", "gen/java"), ("src/main/resources", "src/res"), "src/test/java", "build/classes/java/main"))
    dynss = tmp()
    _write(dynss, "build.gradle", "plugins { id 'java' }\nsourceSets { main { java { srcDirs = [\"$buildDir/gen\"] } } }\n")
    dyn2 = tmp()
    _write(dyn2, "build.gradle", "plugins { id 'java' }\nsourceSets { main { java { srcDirs = someVar } } }\n")
    check("REQ-589c: gradle sourceSets dynamic -> build_unsupported: gradle sourceSets dynamic",
          (_err(lambda: sl.gradle_layout(dynss)), _err(lambda: sl.gradle_layout(dyn2))),
          (("LayoutError: build_unsupported: gradle sourceSets dynamic",) * 2))

    forms = ['plugins { id "java" }\nsourceSets["main"].java.srcDirs("gen")\n',
             'plugins { id "java" }\nsourceSets.named("main") { java.srcDir("gen") }\n',
             'plugins { id "java" }\nsourceSets.main { java.srcDir("gen") }\n',
             'plugins { id "java" }\nsourceSets { getByName("main") { java.srcDir("gen") } }\n']
    form_errors = []
    for body in forms:
        form_dir = tmp()
        _write(form_dir, "build.gradle.kts", body)
        form_errors.append(_err(lambda: sl.gradle_layout(form_dir)))
    custom = tmp()
    _write(custom, "build.gradle", "plugins { id 'java' }\nsourceSets { integrationTest { java { srcDir 'it/java' } } }\n")
    check("REQ-589c: unrecognized main/test sourceSets forms fail closed; custom sets leave main untouched",
          (form_errors, sl.gradle_layout(custom).module(".").source_roots),
          ([ "LayoutError: build_unsupported: gradle sourceSets dynamic"] * 4, ("src/main/java",)))

    inh = tmp()
    _write(inh, "settings.gradle", "include 'sub', 'own'\n")
    _write(inh, "build.gradle", "allprojects { sourceSets { main { java { srcDir 'gen/all' } } } }\n"
                                "subprojects { sourceSets { main { resources { srcDir 'res/sub' } } } }\n")
    _write(inh, "sub/build.gradle", "plugins { id 'java' }\n")
    _write(inh, "own/build.gradle", "plugins { id 'java' }\nsourceSets { main { java { srcDirs = ['own/java'] } } }\n")
    inh_layout = sl.gradle_layout(inh)
    check("REQ-589c: root allprojects{}/subprojects{} sourceSets are inherited by child modules (own declaration overrides); allprojects also applies to the root module",
          (inh_layout.module("sub").source_roots, inh_layout.module("sub").resource_roots, inh_layout.module("own").source_roots,
           inh_layout.module(".").source_roots, inh_layout.module(".").resource_roots),
          (("src/main/java", "gen/all"), ("src/main/resources", "res/sub"), ("own/java",),
           ("src/main/java", "gen/all"), ("src/main/resources",)))

    # ── REQ-600a: java_release_of ──
    def maven_release(body, parent_body=None):
        base = tmp()
        if parent_body is None:
            _write(base, "pom.xml", _pom(body))
            return sl.java_release_of(base, sl.maven_layout(base).module("."), "maven")
        _write(base, "pom.xml", _pom(parent_body, packaging="pom", artifact="p") .replace("</project>", "<modules><module>c</module></modules></project>"))
        _write(base, "c/pom.xml", _pom(body, parent="<parent><groupId>g</groupId><artifactId>p</artifactId><version>1</version></parent>", artifact="c"))
        return sl.java_release_of(base, sl.maven_layout(base).module("c"), "maven")

    compiler = "<build><plugins><plugin><artifactId>maven-compiler-plugin</artifactId><configuration><release>%s</release></configuration></plugin></plugins></build>"
    all_props = ("<properties><maven.compiler.release>21</maven.compiler.release><java.version>17</java.version>"
                 "<maven.compiler.target>11</maven.compiler.target><maven.compiler.source>1.8</maven.compiler.source></properties>")
    check("REQ-600a: java_release_of maven order release>plugin release>java.version>target>source, parent inherit, \"1.8\"->8",
          [maven_release(all_props + compiler % 9),
           maven_release(all_props.replace("<maven.compiler.release>21</maven.compiler.release>", "") + compiler % 9),
           maven_release("<properties><java.version>17</java.version><maven.compiler.target>11</maven.compiler.target></properties>"),
           maven_release("<properties><maven.compiler.target>11</maven.compiler.target><maven.compiler.source>1.8</maven.compiler.source></properties>"),
           maven_release("<properties><maven.compiler.source>1.8</maven.compiler.source></properties>"),
           maven_release("", parent_body="<properties><java.version>1.8</java.version></properties>"),
           maven_release("")],
          [21, 9, 17, 11, 8, 8, None])

    def gradle_release(body, root_body=None, settings=None):
        base = tmp()
        if root_body is None:
            _write(base, "build.gradle", body)
            return sl.java_release_of(base, sl.gradle_layout(base).module("."), "gradle")
        _write(base, "settings.gradle", "include 'sub'\n")
        _write(base, "build.gradle", root_body)
        _write(base, "sub/build.gradle", body)
        return sl.java_release_of(base, sl.gradle_layout(base).module("sub"), "gradle")

    check("REQ-600a: java_release_of gradle toolchain>options.release>targetCompatibility>sourceCompatibility, VERSION_1_8->8, allprojects fallback",
          [gradle_release("java { toolchain { languageVersion = JavaLanguageVersion.of(21) } }\nsourceCompatibility = '8'\n"),
           gradle_release("compileJava { options.release.set(17) }\ntargetCompatibility = '11'\n"),
           gradle_release("targetCompatibility = JavaVersion.VERSION_11\nsourceCompatibility = '1.8'\n"),
           gradle_release("sourceCompatibility = JavaVersion.VERSION_1_8\n"),
           gradle_release("plugins { id 'java' }\n", root_body="allprojects {\n  sourceCompatibility = 17\n}\n")],
          [21, 17, 11, 8, 17])
    check("REQ-600a: gradle java { sourceCompatibility = JavaVersion.VERSION_17 } block form -> 17; java { targetCompatibility = '11' } -> 11; subprojects { java { ... VERSION_11 } } -> 11",
          [gradle_release("java {\n  sourceCompatibility = JavaVersion.VERSION_17\n}\n"),
           gradle_release("java {\n  targetCompatibility = '11'\n}\n"),
           gradle_release("plugins { id 'java' }\n", root_body="subprojects {\n  java {\n    sourceCompatibility = JavaVersion.VERSION_11\n  }\n}\n")],
          [17, 11, 11])
    # 루트 모듈은 subprojects 블록의 선언을 자기 것으로 읽지 않는다
    sub_only = tmp()
    _write(sub_only, "settings.gradle", "include 'sub'\n")
    _write(sub_only, "build.gradle", "subprojects { java { sourceCompatibility = JavaVersion.VERSION_11 } }\n")
    _write(sub_only, "sub/build.gradle", "plugins { id 'java' }\n")
    sub_layout = sl.gradle_layout(sub_only)
    check("REQ-600a: gradle root module ignores subprojects{} declaration; aggregator root is not a target",
          (sub_layout.module(".").java_release, sub_layout.module("sub").java_release, tuple(m.path for m in sub_layout.targets())),
          (None, 11, ("sub",)))

    # ── Layout API ──
    check("REQ-589a: Layout.module KeyError, Module.root(), to_json keys, from_runtime_json round trip",
          (_err(lambda: layout.module("zzz")) is not None, layout.module("a/b").root(Path("/p")).as_posix(), layout.module(".").root(Path("/p")).as_posix(),
           sorted(layout.module("a/b").to_json()), sl.from_runtime_json({"build": "maven", "modules": [m.to_json() for m in layout.modules]}, layout.root).modules == layout.modules,
           sl.from_runtime_json({}, layout.root)),
          (True, "/p/a/b", "/p", ["java_release", "name", "output_dir", "packaging", "path", "resource_roots", "source_roots", "test_resource_root", "test_source_root"],
           True, None))
    dflt = sl.default_layout(Path("/x/proj"), "gradle")
    single = sl.single_module("ant", Path("/x"), "legacy", source_roots=("src",), java_release=8)
    check("REQ-594a: default_layout/single_module defaults (gradle output_dir, bbtg-test roots for ant)",
          (dflt.modules[0].output_dir, dflt.modules[0].name, single.modules[0].test_source_root, single.modules[0].test_resource_root, single.modules[0].java_release),
          ("build/classes/java/main", "proj", sl.BBTG_TEST_ROOT, sl.BBTG_TEST_RESOURCES, 8))

    # ── fixtures ──
    tests_dir = _REPO / "tests"
    spec = importlib.util.spec_from_file_location("_bbtg_expected_java_release", str(tests_dir / "expected_java_release.py"))
    table_mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("_bbtg_expected_java_release", table_mod)
    spec.loader.exec_module(table_mod)

    def build_of(directory):
        if (directory / "pom.xml").is_file():
            return "maven"
        if (directory / "build.gradle").is_file() or (directory / "build.gradle.kts").is_file() or (directory / "settings.gradle").is_file():
            return "gradle"
        return None

    singles = [tests_dir / name for name in table_mod.GOLDEN] + [tests_dir / "java-cron-main" / app for app in table_mod.JCM_APPS] + [tests_dir / "springboot-jpa"]
    single_rows = []
    for directory in singles:
        build = build_of(directory)
        if build is None:
            single_rows.append((directory.name, "no build file"))
            continue
        lay = sl.maven_layout(directory) if build == "maven" else sl.gradle_layout(directory)
        defaults = sl.MAVEN_DEFAULTS if build == "maven" else sl.GRADLE_DEFAULTS
        ok = tuple(m.path for m in lay.modules) == (".",) and lay.modules[0].source_roots == ("src/main/java",) \
            and lay.modules[0].output_dir == defaults["output_dir"]
        if not ok:
            single_rows.append((directory.name, [m.to_json() for m in lay.modules]))
    jpa = sl.gradle_layout(tests_dir / "springboot-jpa").module(".")
    check("REQ-594a: existing fixtures all single module \".\" with MAVEN/GRADLE defaults (green before and after)",
          (single_rows, jpa.output_dir), ([], "build/classes/java/main"))

    mismatches, skipped = [], []
    for key, expected in table_mod.EXPECTED.items():
        directory = tests_dir / key
        build = build_of(directory)
        if build is None:
            skipped.append(key)                    # legacy-ant·legacy-eclipse — Ant·Eclipse 모델(Task 19·20) 전
            continue
        lay = sl.maven_layout(directory) if build == "maven" else sl.gradle_layout(directory)
        module_path = "batch-app" if key.startswith("variants/multimodule") else "."
        got = sl.java_release_of(directory, lay.module(module_path), build)
        want = expected[0] if expected else None
        if got != want:
            mismatches.append("%s: %s != %s" % (key, got, want))
    check("REQ-600a: expected_java_release table matches java_release_of for every fixture", (mismatches, sorted(skipped)),
          ([], ["variants/legacy-ant", "variants/legacy-eclipse"]))

    # ── Carry T14 → Task 18: Gradle 모듈 패키징 — 루트 subprojects{}/allprojects{} 의 java 적용·자체 리터럴 sourceSets 도 jar ──
    from common_lib.selftest_parts import mm_fixture
    mmg = mm_fixture.materialize(tmp() / "mmg", gradle=True)
    mlay = sl.gradle_layout(mmg)
    check("Carry T14: multimodule-gradle copy — batch-app (java via root subprojects{}, own sourceSets srcDirs=['src/java'], no src/main/java) is jar; "
          "root aggregate stays pom; targets = common, batch-app, cron-app",
          ({m.path: m.packaging for m in mlay.modules}, tuple(m.path for m in mlay.targets())),
          ({".": "pom", "common": "jar", "batch-app": "jar", "cron-app": "jar"}, ("common", "batch-app", "cron-app")))
    pk = tmp()
    _write(pk, "settings.gradle", "include 'own', 'bare', 'lib'\n")
    _write(pk, "build.gradle", "allprojects {\n    repositories { mavenCentral() }\n}\n")
    _write(pk, "own/build.gradle", "sourceSets {\n    main {\n        java { srcDir 'src/java' }\n    }\n}\n")
    _write(pk, "bare/build.gradle", "")
    _write(pk, "lib/build.gradle", "")
    plain = {m.path: m.packaging for m in sl.gradle_layout(pk).modules}
    sub = tmp()
    _write(sub, "settings.gradle", "include 'lib'\n")
    _write(sub, "build.gradle", "allprojects {\n    apply plugin: 'java-library'\n}\n")
    _write(sub, "lib/build.gradle", "")
    shared = {m.path: m.packaging for m in sl.gradle_layout(sub).modules}
    check("Carry T14: own literal sourceSets main srcDir → jar; no plugin/sourceSets/src/main/java → pom; root allprojects{} java-library → jar (root too)",
          (plain, shared), ({".": "pom", "own": "jar", "bare": "pom", "lib": "pom"}, {".": "jar", "lib": "jar"}))
