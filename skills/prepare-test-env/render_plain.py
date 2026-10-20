"""비 Boot batch 서비스·Dockerfile·샌드박스 네트워크 렌더링 (spec §7.2·§7.3).

이 모듈은 런타임 lint 대상이다 — Boot 로더·패키징 리터럴을 쓰지 않는다. db·wiremock 머리는 cli._compose_head 가 만든 것을 받는다.
비 Boot batch 서비스는 외부 송신이 막힌 bbtg-sandbox(internal) 네트워크에만 붙는다 — 설정 주입이 실패해도 원래 DB·실제 외부 시스템에 닿지 않는다.
/bbtg-overlay 는 classpath 맨 앞 항목이다. 기본 볼륨을 두지 않는다(JVM 은 없는 classpath 항목을 무시하고, 실행기가 run -v 로 테스트별 디렉터리를 붙인다).
"""
from __future__ import annotations

SANDBOX = "bbtg-sandbox"


class SandboxError(ValueError):
    """샌드박스 네트워크를 붙일 수 없을 때 — 호출자가 이것만 골라 잡는다(무관한 ValueError 는 그대로 전파)."""


def render_dockerfile(runtime: dict, artifact_file: str) -> str:
    lines = ["FROM eclipse-temurin:17-jre", "COPY target/%s /app/app.jar" % artifact_file]
    if runtime.get("strategy") == "copy_dependencies":
        lines.append("COPY target/bbtg-lib /app/lib")
    return "\n".join(lines) + "\n"


def _yaml_list(items) -> str:
    return "[" + ", ".join('"%s"' % x for x in items) + "]"


def render_batch_service(entrypoint: list) -> str:
    return ("  batch:\n"
            "    build: { context: .., dockerfile: docker/Dockerfile }\n"
            "    profiles: [batch]\n"
            "    restart: \"no\"\n"
            "    depends_on: { db: { condition: service_healthy }, wiremock: { condition: service_started } }\n"
            "    environment:\n"
            "      TZ: UTC\n"
            "      JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}\n"
            "    volumes: [\"./jacoco-agent:/jacoco\", \"./jacoco-output:/jacoco-output\"]\n"
            "    networks: [%s]\n"
            "    entrypoint: %s\n" % (SANDBOX, _yaml_list(entrypoint)))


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


def render_compose(head: str, entrypoint: list) -> str:
    return attach_sandbox(head) + render_batch_service(entrypoint) + "networks:\n  %s: { internal: true }\n" % SANDBOX
