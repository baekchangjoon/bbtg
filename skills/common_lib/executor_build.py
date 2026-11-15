# -*- coding: utf-8 -*-
"""네 실행기(run-batch-job·run-scheduled-job·run-listener-tests·run-dbjob-tests)의 공통 빌드 흐름 (4d spec §10.1, Task 16).

  classify → (사유면 ❌ + EXIT_PRECHECK) → adapter.layout → module(--module | runtime.json module | ".") → opts.run_id·dialect
  → java_release(어댑터 값, --java-release 우선) → 도구 JDK 사전 검사(ant·eclipse 만 — bbtg 가 javac·런처를 직접 쓰는 빌드, spec §6.4) → package(runtime_adapter.packaging()) → test_step → 결과 파싱·리포트(모듈 인지)

빌드 도구 명령은 여기 없다 — 빌드 어댑터(build_adapters/)가 만든다(빌드 lint, spec §3.2). 실패 매핑:
  · build_unsupported: 사유·레이아웃 오류·도구 JDK 부족 → BuildPrecheck(문구) → 실행기가 `❌ <문구>` + EXIT_PRECHECK(3)
  · 패키징·classpath 실행 실패(BuildFailed·ClasspathError) → EXIT_BUILD(2) (package_or_exit)
selftest 훅: TRACE(list 면 ("package"|"test"|"server_dir"|"opts", 값) 기록), CLASSPATH_RUNNER(재패키징 뒤 runtime_classpath(resolve=True) 의 runner).
"""
from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from common_lib import forms, source_layout
from common_lib.build_adapters import reasons, registry
from common_lib.build_adapters.base import BuildFailed, BuildOptions, BuildStep, BuildUnsupported, run_build_step
from common_lib.java_level import MIN_TOOL_JAVAC, resolve_release
from common_lib.toolchain import TOOL_JDK_BUILDS, build_jdk, jdk_env, tool_jdk, tool_jdk_reason   # TOOL_JDK_BUILDS 정본은 toolchain (Task 20)

EXIT_BUILD = 2                                 # 패키징·classpath 실행 실패 (prepare-test-env 의 ClasspathError exit 2 와 같은 값)
RUNTIME_JSON = Path(".bbtg") / "artifacts" / "test-env" / "runtime.json"
PACKAGE_LABEL = "패키징"
TRACE: Optional[list] = None
CLASSPATH_RUNNER = None
MODULE_MISMATCH = "--module %s differs from runtime.json module %s — re-run prepare-test-env --module %s"


class BuildPrecheck(Exception):
    """str(exc) = 사용자에게 보일 문구 (build_unsupported: 사유·--module 오류·도구 JDK 사유)."""


def _trace(kind, value):
    if TRACE is not None:
        TRACE.append((kind, value))


def build_id(root, opts: Optional[BuildOptions] = None) -> Optional[str]:
    """forms_precheck 등 범위 축 판정용 빌드 id (4d P-8: classify(project_dir, opts.build, opts)["build"]) — 빌드 파일이 없으면 None."""
    opts = opts or BuildOptions()
    return registry.classify(Path(root), opts.build, opts)["build"]


def resource_root_props(module) -> list:
    """`-Dbbtg.resource.roots=<모듈 접두 포함 리소스 루트, os.pathsep 연결>` (Task 15 J8.resourceRoots). 모듈 "." 은 접두 없이(런처 폴백과 같은 문자열)."""
    def rel(root):
        return root if module.path in (".", "") else module.path.rstrip("/") + "/" + root
    return ["-Dbbtg.resource.roots=" + os.pathsep.join(rel(r) for r in module.resource_roots)]


def load_runtime(root) -> dict:
    path = Path(root) / RUNTIME_JSON
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (OSError, ValueError):
        return {}


@dataclass
class BuildContext:
    root: Path
    build: str
    adapter_cls: type
    adapter: object
    layout: object
    module: object
    opts: BuildOptions
    runtime: dict
    java_release: Optional[int]
    warnings: list = field(default_factory=list)
    _package: Optional[BuildStep] = None

    # ── 런타임 ──
    def runtime_adapter(self):
        from common_lib.runtime_adapters import registry as runtime_registry
        rt = self.runtime or {}
        cls = (runtime_registry.by_id(rt.get("adapter")) if rt.get("adapter") else None) or runtime_registry.by_runtime(rt.get("runtime") or "boot") \
            or runtime_registry.by_runtime("boot")
        return cls()

    def packaging(self) -> str:
        return self.runtime_adapter().packaging()

    def nonboot(self) -> bool:
        return forms.is_nonboot(self.runtime or {})

    # ── 패키징 ──
    def package_step(self) -> BuildStep:
        """adapter.package(root, module, runtime_adapter.packaging(), opts) + 빌드 JDK env. 사유(gradle 없음·Boot×Ant 등)는 BuildPrecheck."""
        if self._package is None:
            try:
                step = self.adapter.package(self.root, self.module, self.packaging(), self.opts)
            except BuildUnsupported as exc:
                raise BuildPrecheck(str(exc))
            env = jdk_env(build_jdk(self.opts.build_java_home))
            env["MAVEN_OPTS"] = os.environ.get("MAVEN_OPTS", "")
            step.env = {**env, **(step.env or {})}
            step.label = PACKAGE_LABEL
            self._package = step
            _trace("package", list(step.argv) if step.argv is not None else "<call>")
        return self._package

    def package_text(self) -> str:
        """오류 안내용 패키징 명령 문자열 (만들 수 없으면 사유 문구)."""
        try:
            step = self.package_step()
        except BuildPrecheck as exc:
            return str(exc)
        return " ".join(str(a) for a in step.argv) if step.argv is not None else "bbtg internal build (%s)" % self.build

    def run_package(self) -> None:
        """패키징 실행 + 비 Boot 면 runtime.json jar_digest·lib_dir 갱신 (M-I5). 실패는 BuildFailed·ClasspathError 가 그대로 올라간다."""
        step = self.package_step()
        from common_lib.coverage_tools import redact_text                # final-fix m-1: -D 비밀값(ant_properties 등)을 그대로 찍지 않는다
        print("  패키징: %s" % redact_text(self.package_text()))
        run_build_step(step)
        refresh_runtime_json(self)

    # ── 산출물 ──
    def cp_result(self):
        try:
            return self.adapter.runtime_classpath(self.root, self.module, self.opts, False)
        except (BuildUnsupported, OSError):
            return None

    def artifact_dir(self) -> Optional[str]:
        cp = self.cp_result()
        if cp is None or not cp.app_artifact or cp.strategy == "classes_dir":
            return None
        return Path(cp.app_artifact).parent.as_posix()

    def find_jar(self):
        """앱 jar (classes_dir 전략은 jar 가 없다 → None 이 아니라 검사 생략을 호출자가 정한다)."""
        from common_lib.startup_probe import find_app_jar
        return find_app_jar(self.root, module=self.module, artifact_dir=self.artifact_dir())

    def artifact_hint(self) -> str:
        """오류 문구의 산출물 경로 — adapter.runtime_classpath(resolve=False).app_artifact (모르면 <모듈>/target 또는 build/libs 의 *.jar)."""
        cp = self.cp_result()
        if cp is not None and cp.app_artifact:
            return cp.app_artifact
        prefix = "" if self.module.path in (".", "") else self.module.path.rstrip("/") + "/"
        return "%starget/*.jar 또는 %sbuild/libs/*.jar" % (prefix, prefix)

    # ── 테스트 ──
    def resource_props(self) -> list:
        return resource_root_props(self.module)

    def test_step(self, test_classes: str, invocation: dict, props: list, env: dict) -> BuildStep:
        _trace("opts", {"run_id": self.opts.run_id, "dialect": self.opts.dialect})
        try:
            step = self.adapter.test_step(self.root, self.module, test_classes, invocation, list(props), dict(env or {}), self.opts)
        except BuildUnsupported as exc:
            raise BuildPrecheck(str(exc))
        if self.opts.build_java_home:                                    # spec §6.4: argv 테스트 단계(Maven·Gradle)는 빌드 JDK 로 (없으면 env 바이트 동일).
            # Ant·Eclipse call 단계는 이 env 를 JUnit Console 에 쓰지 않는다 — junit_runner 는 도구 JDK + javac --release N (설계, E-11 정정)
            step.env = {**(step.env or {}), **jdk_env(build_jdk(self.opts.build_java_home), base={"PATH": os.environ.get("PATH", "")})}
        _trace("test", list(step.argv) if step.argv is not None else "<call>")
        _trace("test_java_home", (step.env or {}).get("JAVA_HOME") if self.opts.build_java_home else None)   # step.env 의 JAVA_HOME (call 단계에서는 Console 의 JDK 가 아니다)
        return step

    def server_dir(self, override: str = "") -> Path:
        """기본 = <모듈 루트>/(build/server | target/server | .bbtg/build/server) (gradle | maven | ant·eclipse)."""
        if override:
            path = self.root / override
        else:
            sub = {"gradle": "build/server", "maven": "target/server"}.get(self.build, ".bbtg/build/server")
            path = self.module.root(self.root) / sub
        _trace("server_dir", str(path))
        return path

    def test_counts(self, output: str, invocation: dict) -> tuple:
        from common_lib.coverage_tools import parse_test_counts
        inv = dict(invocation or {})
        inv.setdefault("run_id", self.opts.run_id)
        return parse_test_counts(output, self.root, inv, self.module, self.adapter)

    def report(self, server_dir: Path, jacoco_cli, base_package: str):
        from common_lib.coverage_tools import generate_report
        return generate_report(self.root, server_dir, jacoco_cli, base_package, self.module, self.adapter)


def resolve(root, opts: Optional[BuildOptions] = None, runtime: Optional[dict] = None, run_id: Optional[str] = None,
            packaging_planned: bool = True, check_tool: bool = True) -> BuildContext:
    """spec §10.1 공통 흐름의 앞부분. 사유가 있으면 BuildPrecheck. packaging_planned 는 호출부 호환용(Task 21 이 임시 사유 탐침을 지운 뒤 쓰지 않는다)."""
    root = Path(root)
    opts = opts or BuildOptions()
    runtime = dict(runtime if runtime is not None else load_runtime(root))
    bres = registry.classify(root, opts.build, opts)
    if bres["reason"]:
        raise BuildPrecheck(bres["reason"])
    cls = bres["adapter"]
    adapter = cls()
    try:
        layout = adapter.layout(root, opts)
    except BuildUnsupported as exc:
        raise BuildPrecheck(str(exc))
    if opts.module and runtime.get("module") and source_layout._norm_rel(str(opts.module)) != source_layout._norm_rel(str(runtime["module"])):
        raise BuildPrecheck(MODULE_MISMATCH % (source_layout._norm_rel(str(opts.module)), source_layout._norm_rel(str(runtime["module"])),
                                               source_layout._norm_rel(str(opts.module))))   # final-fix I-1: runtime.json(compose·jar)은 다른 모듈 것
    wanted = source_layout._norm_rel(str(opts.module or runtime.get("module") or "."))
    try:
        module = layout.module(wanted)
    except KeyError:
        raise BuildPrecheck("--module %s is not in the layout (modules: %s)" % (wanted, ", ".join(m.path for m in layout.modules)))
    opts.run_id = run_id
    opts.dialect = runtime.get("db_type") or "mysql"                     # P-7: runtime.json 키는 db_type
    try:
        detected = adapter.java_release(root, module, opts)
    except BuildUnsupported as exc:
        raise BuildPrecheck(str(exc))
    java_release = resolve_release(detected, opts.java_release)[0]
    if check_tool and cls.id in TOOL_JDK_BUILDS:                        # fix round 1 (spec §6.4): Maven·Gradle 은 bbtg 가 javac 를 부르지 않는다
        reason = tool_jdk_reason(tool_jdk(opts.tool_java_home), java_release or MIN_TOOL_JAVAC)
        if reason:
            raise BuildPrecheck(reason)
    if cls.id in TOOL_JDK_BUILDS and runtime.get("runtime") == "boot":   # final-fix m-3 (spec §4.5, 도구 JDK 사유 뒤): runtime.json boot × Ant·Eclipse
        # runtime.json 이 없을 때는 막지 않는다(run-scheduled-job module_test_root 등 정적 조회가 쓴다) — 그때 Boot 패키징은 package_step 이 같은 사유로 막는다
        raise BuildPrecheck(reasons.reason(reasons.BOOT_REQUIRES_MAVEN_OR_GRADLE, cls.id))
    return BuildContext(root, cls.id, cls, adapter, layout, module, opts, runtime, java_release, list(bres["warnings"]) + list(layout.warnings))


def module_test_root(root, opts: Optional[BuildOptions] = None) -> Optional[Path]:
    """대상 모듈의 테스트 소스 루트(절대 경로) — run-* 사전 검사(stale 지원 클래스)용 (E-31, final-fix I-5). 빌드 판정 사유가 있으면 None
    (그 사유는 뒤의 resolve 가 EXIT_PRECHECK 로 낸다) — 호출자는 기존 기본값(<root>/src/test/java)을 쓴다."""
    try:
        ctx = resolve(root, opts, None, None, check_tool=False)
    except BuildPrecheck:
        return None
    return ctx.module.root(Path(root)) / ctx.module.test_source_root


def compose_for_tests(ctx, compose) -> str:
    """테스트 JVM launch-argv 의 compose 경로 (4d Task 23). 하위 모듈 테스트는 모듈 디렉터리에서 돈다(빌드 도구의 모듈 단위 test 작업 디렉터리) —
    상대 경로면 런처의 `docker compose -f` 가 <module>/docker 를 찾는다. 모듈 "." 은 주어진 값 그대로(4c argv 바이트 동일, REQ-599c)."""
    if ctx is None or getattr(ctx.module, "path", ".") in (".", "") or Path(str(compose)).is_absolute():
        return str(compose)
    return str(Path(ctx.root) / str(compose))


CLASSPATH_CHANGED = "%s classpath changed after build — re-run prepare-test-env --resolve-classpath"


def _check_ordered_entries(ctx: BuildContext, data: dict, cp) -> None:
    """Ant·Eclipse 순서 보존 항목(cp.entries)이 runtime.json(=compose) entrypoint 의 명시 -cp 와 다르면 BuildPrecheck (Task 19 fix round 1).
    compose 파일·Dockerfile 은 prepare-test-env 만 쓰므로 여기서 다시 쓰지 않는다(판정: 고쳐 쓰기 대신 사전 검사 실패). entries 가 없거나
    entrypoint 에 -cp 가 없으면(Maven·Gradle·4c 입력) 검사하지 않는다."""
    entries = tuple(getattr(cp, "entries", ()) or ())
    argv = data.get("entrypoint") if isinstance(data.get("entrypoint"), list) else []
    if not entries or "-cp" not in argv or argv.index("-cp") + 1 >= len(argv):
        return
    stored = argv[argv.index("-cp") + 1]
    fresh = "/bbtg-overlay:" + ":".join("/app/" + str(e) for e in entries)     # render_plain.render_entrypoint 와 같은 꼴
    if stored != fresh:
        raise BuildPrecheck(CLASSPATH_CHANGED % ctx.build)


def refresh_runtime_json(ctx: BuildContext, runner=None) -> Optional[dict]:
    """비 Boot 재패키징 직후 adapter.runtime_classpath(resolve=True) 를 다시 돌려 runtime.json 의 jar_digest·lib_dir 을 갱신한다
    (prepare-test-env --resolve-classpath 와 같은 함수 — M-I5: 그대로 두면 run-scheduled-job 사전 검사가 stale jar 로 막는다). Boot·runtime.json 없음이면 None."""
    path = ctx.root / RUNTIME_JSON
    data = load_runtime(ctx.root)
    if not data or not forms.is_nonboot(data) or data.get("unsupported"):
        return None
    cp = ctx.adapter.runtime_classpath(ctx.root, ctx.module, ctx.opts, True, runner or CLASSPATH_RUNNER)
    _check_ordered_entries(ctx, data, cp)
    from common_lib.coverage_tools import jar_content_digest
    jar = cp.app_artifact if cp.app_artifact and cp.strategy != "classes_dir" and (ctx.root / cp.app_artifact).is_file() else data.get("jar")
    digest = jar_content_digest(ctx.root / jar) if jar else None
    if digest:
        data["jar_digest"] = digest                                      # fix round 1: 새로 해석한 산출물(버전 올림 등 이름이 바뀐 jar) 기준
        if data.get("jar") and data["jar"] != jar:
            data["jar"] = jar
    if cp.lib_dir and data.get("strategy") in ("copy_dependencies", "classes_dir"):
        data["lib_dir"] = cp.lib_dir
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    ctx.runtime = data
    return data


def package_or_exit(ctx) -> None:
    """실행기 경계: 패키징(+ classpath 갱신) 실패 BuildFailed·ClasspathError → `❌ <전문>` + EXIT_BUILD(2), 사유 → EXIT_PRECHECK."""
    from common_lib.coverage_tools import EXIT_PRECHECK, redact_text
    from common_lib.runtime_adapters.base import ClasspathError
    try:
        ctx.run_package()
    except (ClasspathError, BuildFailed) as exc:
        print("❌ %s" % redact_text(str(exc)))
        sys.exit(EXIT_BUILD)
    except (BuildPrecheck, BuildUnsupported) as exc:                    # final-fix I-3: 패키징 뒤 사유(gradle jar ambiguous 등)도 사전 검사 실패
        print("❌ %s" % redact_text(str(exc)))
        sys.exit(EXIT_PRECHECK)


def run_test(step: BuildStep, run_argv, timeout=None, run_id=None, graceful: bool = False):
    """argv 단계 → run_argv(argv) (= 실행기의 run_test_process 래퍼, 5-튜플 그대로), call 단계 → step.call(timeout=timeout) → (rc, "", "", False, []).
    call 단계가 시간 제한을 넘기면(junit_runner.TestTimeout — 프로세스 그룹은 이미 종료) (1, 출력, "", True, leak_check(run_id)) —
    실행기의 기존 timed_out 분기(overlay·스키마 정리)가 그대로 돈다. run_id 가 없으면 누수 정리는 호출자 몫([])."""
    if step.argv is None and step.call is not None:
        from common_lib.junit_runner import TestTimeout
        try:
            rc = step.call(timeout=timeout)
        except TestTimeout as exc:
            leaked = []
            if run_id:
                from common_lib.coverage_tools import leak_check
                leaked = leak_check(run_id, graceful=graceful)
            return 1, exc.output, "", True, leaked
        return (rc if isinstance(rc, int) else 0), "", "", False, []
    return run_argv(step.argv)
