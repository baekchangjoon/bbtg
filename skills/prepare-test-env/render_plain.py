"""비 Boot batch·scheduled 서비스·Dockerfile·샌드박스 네트워크·WireMock 별칭 렌더링 (4a spec §7.2·§7.3, 4b spec §6.2·§6.3).

이 모듈은 런타임 lint 대상이다 — Boot 로더·패키징 리터럴을 쓰지 않는다. db·wiremock 머리는 cli._compose_head 가 만든 것을 받는다.
비 Boot batch·scheduled 서비스는 외부 송신이 막힌 bbtg-sandbox(internal) 네트워크에만 붙는다 — 설정 주입이 실패해도 원래 DB·실제 외부 시스템에 닿지 않는다.
/bbtg-overlay 는 classpath 맨 앞 항목이다. 기본 볼륨을 두지 않는다(JVM 은 없는 classpath 항목을 무시하고, 실행기가 run -v 로 테스트별 디렉터리를 붙인다).
"""
from __future__ import annotations

import re

from common_lib.config_sources import alias_ok

SANDBOX = "bbtg-sandbox"


class SandboxError(ValueError):
    """샌드박스 네트워크를 붙일 수 없을 때 — 호출자가 이것만 골라 잡는다(무관한 ValueError 는 그대로 전파)."""


DEFAULT_IMAGE = "eclipse-temurin:17-jre"                # runtime_image 가 없을 때(4a~4c runtime.json) — 지금과 같은 줄


def render_dockerfile(runtime: dict, artifact_file: str) -> str:
    """비 Boot Dockerfile (4d spec §9.2, R-22). COPY 원본은 runtime.json 값을 그대로 쓴다 — 모듈 접두는 이미 값에 들어 있다.
    `FROM runtime_image` · 앱 산출물(`app_artifact`, 없으면 `target/<artifact_file>`; strategy classes_dir 이면 `/app/classes/`) ·
    `lib_dir` → `/app/lib`. 모듈 "." Maven 은 4a~4c 와 바이트 동일하다. runtime["app_artifact"] 가 있으면 artifact_file 인자보다 우선한다."""
    lines = ["FROM %s" % (runtime.get("runtime_image") or DEFAULT_IMAGE)]
    artifact = runtime.get("app_artifact") or "target/%s" % artifact_file
    if runtime.get("strategy") == "classes_dir":
        lines.append("COPY %s/ /app/classes/" % artifact.rstrip("/"))
    else:
        lines.append("COPY %s /app/app.jar" % artifact)
    lib_dir = None
    if runtime.get("strategy") in ("copy_dependencies", "classes_dir"):
        lib_dir = runtime.get("lib_dir") or ("target/bbtg-lib" if runtime.get("strategy") == "copy_dependencies" else None)   # lib_dir 없는 4a 입력 호환
    if lib_dir:
        lines.append("COPY %s /app/lib" % lib_dir)
    return "\n".join(lines) + "\n"


def render_entrypoint(runtime: dict, entries=()) -> list:
    """compose entrypoint (spec §9.2·§4.6). entries(Ant·Eclipse 순서 보존 항목 — `classes`|`app.jar` 뒤 `lib/000-a.jar` …)가 있으면
    와일드카드 없는 명시 `-cp`, 없으면 Maven·Gradle 의 `/app/app.jar:/app/lib/*`(runtime_path 가 있으면 그 값 — 어댑터 compose_entrypoint 와 같다)."""
    if entries:
        return ["java", "-cp", "/bbtg-overlay:" + ":".join("/app/" + str(e) for e in entries)]
    return ["java", "-cp", "/bbtg-overlay:" + (runtime.get("runtime_path") or "/app/app.jar:/app/lib/*")]


def _yaml_list(items) -> str:
    return "[" + ", ".join('"%s"' % x for x in items) + "]"


SERVICES = ("batch", "scheduled")          # 비 Boot 서비스 — 종료형(batch)·상주형(scheduled, spec §6.2). scheduled-inject 는 Boot 만


def _render_service(name: str, entrypoint: list) -> str:
    return ("  %s:\n"
            "    build: { context: .., dockerfile: docker/Dockerfile }\n"
            "    profiles: [%s]\n"
            "    restart: \"no\"\n"
            "    depends_on: { db: { condition: service_healthy }, wiremock: { condition: service_started } }\n"
            "    environment:\n"
            "      TZ: UTC\n"
            "      JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}\n"
            "    volumes: [\"./jacoco-agent:/jacoco\", \"./jacoco-output:/jacoco-output\"]\n"
            "    networks: [%s]\n"
            "    entrypoint: %s\n" % (name, name, SANDBOX, _yaml_list(entrypoint)))


def render_batch_service(entrypoint: list) -> str:
    return _render_service("batch", entrypoint)


def render_scheduled_service(entrypoint: list) -> str:
    """비 Boot 상주형 서비스 (spec §6.2). agent jar·cfg·overlay 는 compose 에 두지 않고 실행기가 run -v 로 붙인다(4a E-2 와 같음)."""
    return _render_service("scheduled", entrypoint)


def attach_sandbox(head: str) -> str:
    out = []
    for line in head.splitlines(keepends=True):
        out.append(line)
        if line in ("  db:\n", "  wiremock:\n"):
            out.append("    networks: [default, %s]\n" % SANDBOX)
    text = "".join(out)
    if text.count("    networks: [default, %s]\n" % SANDBOX) != 2:
        raise SandboxError("compose 머리에서 db·wiremock 서비스를 찾지 못함 — 샌드박스 네트워크를 붙일 수 없어 비 Boot 서비스를 만들지 않는다")
    return text


_WIREMOCK_SANDBOX = "    networks: [default, %s]\n" % SANDBOX


def attach_wiremock_aliases(head: str, hosts) -> str:
    """하드코딩 외부 호스트를 WireMock 으로 보내는 샌드박스 네트워크 별칭 (spec §6.3, REQ-541b). head 는 attach_sandbox 를 거친 머리.
    별칭은 bbtg-sandbox 에만 붙는다 — default 네트워크(호스트 쪽)의 이름 해석은 바꾸지 않는다."""
    hosts = list(hosts or [])
    if not hosts:
        return head
    for h in hosts:
        if not alias_ok(h):                                   # 거부 목록·이름 꼴의 정본은 config_sources (inspect-batch 와 공유)
            raise SandboxError("WireMock 별칭으로 쓸 수 없는 호스트 이름: %r" % (h,))
    m = re.search(r"(?m)^  wiremock:\n((?:    .*\n)*)", head)
    if not m or _WIREMOCK_SANDBOX not in m.group(1):
        raise SandboxError("compose 머리의 wiremock 서비스에 bbtg-sandbox 네트워크가 없음 — 별칭을 붙일 수 없다")
    block = m.group(1).replace(_WIREMOCK_SANDBOX, "    networks:\n      default: {}\n      %s: { aliases: [%s] }\n" % (SANDBOX, ", ".join('"%s"' % h for h in hosts)), 1)   # 따옴표 — null·true·1e5 같은 이름도 문자열
    return head[:m.start(1)] + block + head[m.end(1):]


def render_compose(head: str, entrypoint: list, services=("batch",), aliases=()) -> str:
    """db·wiremock 머리 + 비 Boot 서비스(들) + internal 샌드박스 네트워크. 한 앱에 종료형·상주형이 같이 있으면 services=("batch", "scheduled")."""
    unknown = [s for s in services if s not in SERVICES]
    if unknown or not services:
        raise ValueError("비 Boot 서비스는 %s 중에서만: %r" % (", ".join(SERVICES), list(services)))
    body = "".join(_render_service(name, entrypoint) for name in SERVICES if name in services)
    return attach_wiremock_aliases(attach_sandbox(head), aliases) + body + "networks:\n  %s: { internal: true }\n" % SANDBOX
