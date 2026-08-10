#!/usr/bin/env python3
"""
assess-mutation 자체 검증 (E2E)

bbtg의 실제 구조를 축소 재현한다:
  - SUT: JDK 내장 com.sun.net.httpserver 로 만든 **별도 프로세스** HTTP 서버
  - 테스트: 별도 프로세스에서 HTTP로만 검증 (내부 접근 없음)
외부 의존(Docker, Maven, DB)이 전혀 없으므로 JDK만 있으면 어디서든 돌아간다.

검증하는 수용 기준 (docs/design/mutation-score-gate.md 7절):
  AC-1  네 가지 고위험 연산자 뮤턴트가 위치와 함께 생성된다
  AC-2  주입 후 복원하면 원본과 바이트 단위로 동일하다
  AC-3  약한 스위트에서 REMOVE_CALL 뮤턴트가 SURVIVED 로 판정된다
  AC-4  강한 스위트에서 같은 뮤턴트가 KILLED 로 판정된다
  AC-5  임계값 미달 시 exit 1, 충족 시 exit 0
  AC-6  베이스라인이 RED면 exit 2로 즉시 중단한다
  AC-7  실행 후 소스가 복원되고 SUT 프로세스가 잔존하지 않는다

사용법:
    python3 skills/assess-mutation/selftest.py [--keep]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import socket
from pathlib import Path

HERE = Path(__file__).resolve().parent
CLI = HERE / "cli.py"

# ─────────────────────────────────────────────
# 픽스처: 감사에서 실패한 4개 결함 유형을 모두 포함하는 SUT
# ─────────────────────────────────────────────

SUT_JAVA = r"""
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;

import java.io.IOException;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.nio.file.StandardOpenOption;
import java.util.HashMap;
import java.util.Map;

/** 축소 SUT: 주문 생성 API. 감사에서 검출 실패한 4개 결함 유형을 모두 담고 있다. */
public class OrderApi {

    static Path auditLog;

    public static void main(String[] args) throws IOException {
        int port = Integer.parseInt(System.getenv().getOrDefault("SUT_PORT", "18080"));
        auditLog = Paths.get(System.getenv().getOrDefault("SUT_AUDIT", "audit.log"));
        HttpServer server = HttpServer.create(new InetSocketAddress(port), 0);
        server.createContext("/health", ex -> respond(ex, 200, "ok"));
        server.createContext("/order/create", OrderApi::handleCreate);
        server.setExecutor(null);
        server.start();
    }

    static void handleCreate(HttpExchange ex) throws IOException {
        Map<String, String> q = parseQuery(ex.getRequestURI().getRawQuery());
        String token = ex.getRequestHeaders().getFirst("Access-Token");

        if (!validateToken(token)) {
            respond(ex, 401, "{\"code\":\"9001\"}");
            return;
        }

        String phone = q.get("phone");
        if (phone == null || phone.isEmpty()) {
            respond(ex, 400, "{\"code\":\"3010\"}");
            return;
        }

        int amount = Integer.parseInt(q.getOrDefault("amount", "0"));
        String mode = q.getOrDefault("mode", "STOCK");
        String fulfillment = "BACKORDER";
        switch (mode) {
            case "STOCK":
                fulfillment = "SHIP_FROM_STOCK";
                break;
            case "DROP":
                fulfillment = "DROP_SHIP";
                break;
            default:
                break;
        }

        int total = amount * 2;

        // 부수효과: 감사 로그 기록 (Kafka 이벤트 발행 / SMS 발송의 축소판).
        // 이 호출이 사라져도 응답 본문은 그대로다 — 약한 스위트는 검출하지 못한다.
        writeAudit(phone, fulfillment);

        respond(ex, 200, "{\"phone\":\"" + phone + "\",\"fulfillment\":\"" + fulfillment
                + "\",\"total\":" + total + "}");
    }

    static boolean validateToken(String token) {
        return "GOOD-TOKEN".equals(token);
    }

    static void writeAudit(String phone, String fulfillment) {
        try {
            Files.write(auditLog, (phone + "|" + fulfillment + "\n").getBytes(StandardCharsets.UTF_8),
                    StandardOpenOption.CREATE, StandardOpenOption.APPEND);
        } catch (IOException e) {
            throw new RuntimeException(e);
        }
    }

    static Map<String, String> parseQuery(String raw) {
        Map<String, String> out = new HashMap<>();
        if (raw == null) {
            return out;
        }
        for (String pair : raw.split("&")) {
            int i = pair.indexOf('=');
            if (i > 0) {
                out.put(pair.substring(0, i), pair.substring(i + 1));
            }
        }
        return out;
    }

    static void respond(HttpExchange ex, int status, String body) throws IOException {
        byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
        ex.getResponseHeaders().add("Content-Type", "application/json");
        ex.sendResponseHeaders(status, bytes.length);
        try (OutputStream os = ex.getResponseBody()) {
            os.write(bytes);
        }
    }
}
"""

# 약한 스위트: happy path만, 부수효과·인증실패·분기별 결과를 단언하지 않는다.
# 실제 감사에서 문제가 된 스위트의 축소판.
WEAK_SUITE = r'''
import json, os, sys, urllib.request, urllib.error

BASE = "http://127.0.0.1:" + os.environ["SUT_PORT"]

def get(path, token="GOOD-TOKEN"):
    req = urllib.request.Request(BASE + path)
    if token:
        req.add_header("Access-Token", token)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode())

def main():
    # happyPath_주문생성_정상응답
    st, body = get("/order/create?phone=01012345678&amount=10&mode=STOCK")
    assert st == 200, st
    assert body["phone"] == "01012345678"
    print("weak suite: OK")
    return 0

if __name__ == "__main__":
    sys.exit(main())
'''

# 강한 스위트: 부수효과 + 인증 실패 + 분기별 결과 + 계산값까지 단언한다.
STRONG_SUITE = r'''
import json, os, sys, urllib.request, urllib.error

BASE = "http://127.0.0.1:" + os.environ["SUT_PORT"]
AUDIT = os.environ["SUT_AUDIT"]

def get(path, token="GOOD-TOKEN"):
    req = urllib.request.Request(BASE + path)
    if token:
        req.add_header("Access-Token", token)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode())

def audit_lines():
    if not os.path.exists(AUDIT):
        return []
    with open(AUDIT, encoding="utf-8") as f:
        return [l.strip() for l in f if l.strip()]

def main():
    before = len(audit_lines())

    # happyPath_주문생성_재고출고
    st, body = get("/order/create?phone=01012345678&amount=10&mode=STOCK")
    assert st == 200, st
    assert body["fulfillment"] == "SHIP_FROM_STOCK", body
    assert body["total"] == 20, body

    # happyPath_주문생성_직배송
    st, body = get("/order/create?phone=01012345679&amount=3&mode=DROP")
    assert st == 200, st
    assert body["fulfillment"] == "DROP_SHIP", body

    # happyPath_주문생성_미지정모드는_백오더
    st, body = get("/order/create?phone=01012345670&amount=1&mode=UNKNOWN")
    assert st == 200, st
    assert body["fulfillment"] == "BACKORDER", body

    # 부수효과 단언: 감사 로그가 요청 수만큼 늘어야 한다
    after = audit_lines()
    assert len(after) == before + 3, "audit log not written: %d -> %d" % (before, len(after))
    assert after[-1].endswith("|BACKORDER"), after[-1]

    # errorPath_잘못된토큰_401
    st, body = get("/order/create?phone=01012345678&amount=1", token="BAD-TOKEN")
    assert st == 401, st
    assert body["code"] == "9001", body

    # invalidInput_전화번호없음_400
    st, body = get("/order/create?phone=&amount=1")
    assert st == 400, st
    assert body["code"] == "3010", body

    print("strong suite: OK")
    return 0

if __name__ == "__main__":
    sys.exit(main())
'''


# ─────────────────────────────────────────────
# 하네스
# ─────────────────────────────────────────────

class Harness:
    def __init__(self, root: Path, python: str):
        self.root = root
        self.python = python
        self.port = _free_port()
        self.src = root / "OrderApi.java"
        self.classes = root / "classes"
        self.audit = root / "audit.log"
        self.pidfile = root / "sut.pid"
        self.classes.mkdir(parents=True, exist_ok=True)
        self.src.write_text(SUT_JAVA, encoding="utf-8")
        (root / "weak_suite.py").write_text(WEAK_SUITE, encoding="utf-8")
        (root / "strong_suite.py").write_text(STRONG_SUITE, encoding="utf-8")
        (root / "broken_suite.py").write_text(
            "import sys\nprint('deliberately RED')\nsys.exit(1)\n", encoding="utf-8")
        self._write_restart_script()

    def _write_restart_script(self):
        script = """#!/bin/bash
# SUT 재기동: 이전 PID만 종료하고(광범위 pkill 금지) 새로 띄운 뒤 health 대기
set -u
PIDFILE="{pidfile}"
if [ -f "$PIDFILE" ]; then
  OLD=$(cat "$PIDFILE")
  if kill -0 "$OLD" 2>/dev/null; then
    kill -TERM "$OLD" 2>/dev/null
    for i in $(seq 1 20); do kill -0 "$OLD" 2>/dev/null || break; sleep 0.2; done
  fi
  rm -f "$PIDFILE"
fi
SUT_PORT={port} SUT_AUDIT="{audit}" nohup java -cp "{classes}" OrderApi > "{log}" 2>&1 &
echo $! > "$PIDFILE"
for i in $(seq 1 50); do
  if curl -sf "http://127.0.0.1:{port}/health" > /dev/null; then exit 0; fi
  sleep 0.2
done
echo "SUT health check failed"; cat "{log}"; exit 1
""".format(pidfile=self.pidfile, port=self.port, audit=self.audit,
           classes=self.classes, log=self.root / "sut.out")
        path = self.root / "restart.sh"
        path.write_text(script, encoding="utf-8")
        path.chmod(0o755)

    @property
    def build_cmd(self) -> str:
        return 'javac -d "{}" "{}"'.format(self.classes, self.src)

    @property
    def restart_cmd(self) -> str:
        return '"{}"'.format(self.root / "restart.sh")

    def test_cmd(self, suite: str) -> str:
        return 'SUT_PORT={} SUT_AUDIT="{}" "{}" "{}"'.format(
            self.port, self.audit, self.python, self.root / suite)

    def run_gate(self, suite: str, extra_args=None):
        cmd = [self.python, str(CLI), "run",
               "--file", str(self.src),
               "--method", "handleCreate",
               "--max-mutants", "8",
               "--build-cmd", self.build_cmd,
               "--restart-cmd", self.restart_cmd,
               "--test-cmd", self.test_cmd(suite),
               "--work-dir", str(self.root),
               "--artifact-dir", str(self.root / "artifacts"),
               "--allow-dirty"]
        cmd += extra_args or []
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
        return r

    def teardown(self) -> bool:
        """이 하네스가 띄운 PID만 종료한다. **아직 살아 있으면 True** 를 반환한다.

        주의: pidfile 을 지운 뒤 생존 여부를 판정하면 안 된다. pidfile 부재를
        '죽었다'로 해석하게 되어, SIGTERM을 무시하고 살아 있는 프로세스가 있어도
        누수 검증이 항상 통과해 버린다(검증이 무의미해짐).
        """
        pid = self.read_pid()
        if pid is None:
            return False
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            self.pidfile.unlink(missing_ok=True)
            return False
        for _ in range(25):
            if not _pid_alive(pid):
                break
            time.sleep(0.2)
        if _pid_alive(pid):
            # SIGTERM 무시 — 강제 종료하고 누수로 보고한다
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
            self.pidfile.unlink(missing_ok=True)
            return True
        self.pidfile.unlink(missing_ok=True)
        return False

    def read_pid(self):
        if not self.pidfile.exists():
            return None
        try:
            return int(self.pidfile.read_text().strip())
        except (OSError, ValueError):
            return None


# ─────────────────────────────────────────────
# Docker 레시피 A 검증 (exploded classpath + docker cp + compose restart)
# ─────────────────────────────────────────────

DOCKER_PROJECT = "bbtg-q2-selftest"

DOCKERFILE = """FROM eclipse-temurin:17-jre
WORKDIR /app
COPY classes /app/classes
ENV SUT_PORT=18080
ENV SUT_AUDIT=/app/audit/audit.log
CMD ["java", "-cp", "/app/classes", "OrderApi"]
"""

COMPOSE_YML = """services:
  app:
    build: .
    ports:
      - "{port}:18080"
    volumes:
      - ./audit:/app/audit
"""

DOCKER_RESTART_SH = """#!/bin/bash
# 레시피 A: 클래스 디렉토리를 통째로 복사(내부/익명 클래스 포함) + app 컨테이너만 재시작
set -euo pipefail
cd "$(dirname "$0")"
CID=$(docker compose -p {project} ps -q app)
docker cp ./classes/. "$CID":/app/classes
docker compose -p {project} restart app > /dev/null
for i in $(seq 1 60); do
  if curl -sf http://127.0.0.1:{port}/health > /dev/null; then exit 0; fi
  sleep 0.5
done
echo "health check failed"
docker compose -p {project} logs --tail 30 app
exit 1
"""


def _docker_available() -> bool:
    if not shutil.which("docker"):
        return False
    try:
        r = subprocess.run(["docker", "info", "--format", "{{.ServerVersion}}"],
                           capture_output=True, text=True, timeout=30)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _docker_compose_down(work_dir: Path):
    """이 셀프테스트가 만든 compose 프로젝트만 정리한다 (무차별 정리 금지)."""
    subprocess.run(
        ["docker", "compose", "-p", DOCKER_PROJECT, "down", "-v", "--remove-orphans"],
        cwd=str(work_dir), capture_output=True, timeout=180)


def run_docker_case(root: Path, python: str, check):
    """AC-16: Docker 컨테이너 SUT에 뮤턴트가 실제로 반영되는지 검증."""
    d = root / "docker"
    (d / "classes").mkdir(parents=True, exist_ok=True)
    (d / "audit").mkdir(parents=True, exist_ok=True)
    port = _free_port()
    (d / "OrderApi.java").write_text(SUT_JAVA, encoding="utf-8")
    (d / "strong_suite.py").write_text(STRONG_SUITE, encoding="utf-8")
    (d / "Dockerfile").write_text(DOCKERFILE, encoding="utf-8")
    (d / "docker-compose.yml").write_text(COMPOSE_YML.format(port=port), encoding="utf-8")
    restart = d / "restart.sh"
    restart.write_text(DOCKER_RESTART_SH.format(project=DOCKER_PROJECT, port=port),
                       encoding="utf-8")
    restart.chmod(0o755)

    build_cmd = 'javac -d "{}" "{}"'.format(d / "classes", d / "OrderApi.java")
    try:
        r = subprocess.run(build_cmd, shell=True, cwd=str(d), capture_output=True, text=True,
                           timeout=300)
        if r.returncode != 0:
            check("AC-16 Docker 픽스처 컴파일", False, r.stderr[-300:])
            return
        up = subprocess.run(
            ["docker", "compose", "-p", DOCKER_PROJECT, "up", "-d", "--build"],
            cwd=str(d), capture_output=True, text=True, timeout=600)
        if up.returncode != 0:
            check("AC-16 Docker SUT 기동", False, (up.stdout + up.stderr)[-300:])
            return

        test_cmd = 'SUT_PORT={} SUT_AUDIT="{}" "{}" "{}"'.format(
            port, d / "audit" / "audit.log", python, d / "strong_suite.py")
        gate = subprocess.run(
            [python, str(CLI), "run",
             "--file", str(d / "OrderApi.java"), "--method", "handleCreate",
             "--max-mutants", "3",
             "--operators", "REMOVE_CALL,CONDITION_FALSE",
             "--build-cmd", build_cmd,
             "--restart-cmd", str(restart),
             "--reset-state-cmd", 'rm -f "{}"'.format(d / "audit" / "audit.log"),
             "--test-cmd", test_cmd,
             "--work-dir", str(d),
             "--artifact-dir", str(d / "artifacts"),
             "--allow-dirty"],
            capture_output=True, text=True, timeout=900)
        result_path = d / "artifacts" / "OrderApi_handleCreate.result.json"
        if not result_path.exists():
            check("AC-16 Docker 게이트 실행", False, (gate.stdout + gate.stderr)[-600:])
            return
        report = json.loads(result_path.read_text(encoding="utf-8"))
        statuses = {x["status"] for x in report["results"]}
        # 뮤턴트가 컨테이너에 실제로 반영되지 않으면 전부 SURVIVED 가 된다.
        # 강한 스위트에서 KILLED 가 나온다는 것이 곧 '반영되었다'는 증거다.
        check("AC-16 Docker SUT에 뮤턴트가 실제로 반영됨 (KILLED 발생)",
              "KILLED" in statuses,
              "상태: {} — docker cp/restart 로 뮤턴트가 반영되지 않았을 수 있다".format(
                  sorted(statuses)))
        check("AC-16 Docker 경로에서 소스가 복원됨",
              _sha(d / "OrderApi.java") == hashlib.sha256(
                  SUT_JAVA.encode("utf-8")).hexdigest())
    finally:
        _docker_compose_down(d)
        left = subprocess.run(
            ["docker", "ps", "-a", "--filter", "name={}".format(DOCKER_PROJECT),
             "--format", "{{.Names}}"],
            capture_output=True, text=True, timeout=60)
        check("AC-16 컨테이너 잔존 0 (down -v --remove-orphans)",
              not left.stdout.strip(), "잔존: {}".format(left.stdout.strip()))


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load_report(path: Path, proc):
    """결과 산출물 로드. 없으면 게이트 출력을 그대로 보여주고 실패시킨다."""
    if not path.exists():
        print("\n❌ 결과 산출물이 없습니다: {}".format(path))
        print("--- gate stdout ---")
        print(proc.stdout[-4000:])
        print("--- gate stderr ---")
        print(proc.stderr[-2000:])
        raise SystemExit(1)
    return json.loads(path.read_text(encoding="utf-8"))


# ─────────────────────────────────────────────
# 수용 기준 검사
# ─────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser(description="assess-mutation E2E 자체 검증")
    ap.add_argument("--keep", action="store_true", help="작업 디렉토리를 지우지 않음")
    ap.add_argument("--no-docker", action="store_true",
                    help="Docker 레시피 검증(AC-16)을 건너뜀")
    args = ap.parse_args()

    if not shutil.which("javac"):
        print("⚠️  javac 없음 — E2E 자체 검증을 건너뜁니다. (JDK 필요)")
        return 0
    if not shutil.which("curl"):
        print("⚠️  curl 없음 — E2E 자체 검증을 건너뜁니다.")
        return 0

    root = Path(tempfile.mkdtemp(prefix="bbtg-mutation-selftest-"))
    harness = Harness(root, sys.executable)
    passed, failed = [], []

    def check(name, ok, detail=""):
        (passed if ok else failed).append(name)
        print("  {} {}{}".format("✅" if ok else "❌", name, ("  — " + detail) if (detail and not ok) else ""))

    print("=" * 72)
    print("  assess-mutation E2E 자체 검증")
    print("=" * 72)
    print("  작업 디렉토리: {}".format(root))
    print("  SUT 포트: {}".format(harness.port))

    original_sha = _sha(harness.src)

    try:
        # ── AC-1: 고위험 연산자 뮤턴트 생성
        print("\n[AC-1] 고위험 연산자 뮤턴트 생성")
        r = subprocess.run(
            [sys.executable, str(CLI), "plan", "--file", str(harness.src),
             "--method", "handleCreate", "--max-mutants", "12",
             "--artifact-dir", str(root / "artifacts"), "--json"],
            capture_output=True, text=True, timeout=120)
        plan = json.loads(r.stdout)
        ops = {m["operator"] for m in plan["mutants"]}
        engine = plan["engine"]
        full_engine = engine == "tree-sitter"
        if not full_engine:
            print("  ⚠️  엔진이 '{}' 입니다 (tree-sitter 미설치).".format(engine))
            print("     AST가 없으면 SWITCH_COLLAPSE·CONDITION_FALSE 등은 생성할 수 없어")
            print("     축소된 연산자 집합만 검증합니다. 실제 게이트도 같은 제약을 받습니다.")

        # tree-sitter 가 있으면 감사 사례 4종 전부, 폴백이면 폴백이 지원하는 것만 요구한다.
        required_ops = (("REMOVE_CALL", "SWITCH_COLLAPSE", "CONDITION_FALSE", "NEGATE_CONDITIONAL")
                        if full_engine else ("REMOVE_CALL", "NEGATE_CONDITIONAL"))
        for required in required_ops:
            check("AC-1 {} 뮤턴트 생성".format(required), required in ops,
                  "생성된 연산자: {}".format(sorted(ops)))
        has_loc = all(m["line"] > 0 and m["column"] > 0 for m in plan["mutants"])
        check("AC-1 모든 뮤턴트가 line/column 위치를 가짐", has_loc)

        # validateToken 은 boolean 메서드 — RETURN_TRUE 대상
        r2 = subprocess.run(
            [sys.executable, str(CLI), "plan", "--file", str(harness.src),
             "--method", "validateToken", "--artifact-dir", str(root / "artifacts"), "--json"],
            capture_output=True, text=True, timeout=120)
        ops2 = {m["operator"] for m in json.loads(r2.stdout)["mutants"]}
        check("AC-1 RETURN_TRUE 뮤턴트 생성 (인증 우회)", "RETURN_TRUE" in ops2,
              "생성된 연산자: {}".format(sorted(ops2)))

        # ── AC-3 / AC-5: 약한 스위트 → REMOVE_CALL SURVIVED, exit 1
        print("\n[AC-3/AC-5] 약한 스위트 (happy path만, 부수효과 미단언)")
        weak = harness.run_gate("weak_suite.py")
        weak_report = _load_report(
            root / "artifacts" / "OrderApi_handleCreate.result.json", weak)
        survived_ops = {x["operator"] for x in weak_report["results"] if x["status"] == "SURVIVED"}
        check("AC-3 REMOVE_CALL 뮤턴트가 SURVIVED", "REMOVE_CALL" in survived_ops,
              "생존 연산자: {}".format(sorted(survived_ops)))
        if full_engine:
            check("AC-5 약한 스위트에서 게이트 FAIL (exit 1)", weak.returncode == 1,
                  "exit={} verdict={}".format(weak.returncode, weak_report["verdict"]))
        else:
            # 폴백은 뮤턴트 수가 적어 UNDETERMINED(2)로 퇴화할 수 있다.
            # 어느 쪽이든 PASS(0)여서는 안 된다.
            check("AC-5 약한 스위트에서 PASS를 반환하지 않음", weak.returncode != 0,
                  "exit={} verdict={}".format(weak.returncode, weak_report["verdict"]))
        print("       약한 스위트 스코어: {}% ({})".format(
            weak_report["sample_mutation_score"], weak_report["counts"]))

        # ── AC-4 / AC-5: 강한 스위트 → 전부 KILLED, exit 0
        print("\n[AC-4/AC-5] 강한 스위트 (부수효과·인증·분기·계산값 단언)")
        strong = harness.run_gate("strong_suite.py")
        strong_report = _load_report(
            root / "artifacts" / "OrderApi_handleCreate.result.json", strong)
        killed_ops = {x["operator"] for x in strong_report["results"] if x["status"] == "KILLED"}
        check("AC-4 REMOVE_CALL 뮤턴트가 KILLED", "REMOVE_CALL" in killed_ops,
              "KILLED 연산자: {}".format(sorted(killed_ops)))
        if full_engine:
            check("AC-5 강한 스위트에서 게이트 PASS (exit 0)", strong.returncode == 0,
                  "exit={} verdict={}".format(strong.returncode, strong_report["verdict"]))
        else:
            check("AC-5 강한 스위트에서 FAIL(1)을 반환하지 않음", strong.returncode != 1,
                  "exit={} verdict={}".format(strong.returncode, strong_report["verdict"]))
        # 엔진과 무관한 핵심 성질: 약한 스위트의 검출률이 강한 스위트보다 낮아야 한다
        check("AC-5 약한 스위트 스코어 < 강한 스위트 스코어",
              weak_report["sample_mutation_score"] < strong_report["sample_mutation_score"],
              "weak={} strong={}".format(weak_report["sample_mutation_score"],
                                         strong_report["sample_mutation_score"]))
        print("       강한 스위트 스코어: {}% ({})".format(
            strong_report["sample_mutation_score"], strong_report["counts"]))
        print("       뮤턴트당 평균 소요: {}초".format(strong_report["elapsed_per_mutant_sec"]))

        # ── AC-6: 베이스라인 RED → exit 2
        print("\n[AC-6] 베이스라인 RED 감지")
        broken = harness.run_gate("broken_suite.py")
        check("AC-6 베이스라인 RED면 exit 2", broken.returncode == 2,
              "exit={}".format(broken.returncode))
        check("AC-6 베이스라인 RED 사유를 출력", "베이스라인 스위트가 RED" in broken.stdout)

        # ── AC-11: 크래시 후 restore 로 복원
        # 복원 핸들러를 우회하는 강제 종료(os._exit)로 소스가 변형된 채 남는 상황을
        # 만들고, 다른 cwd에서 restore 를 돌려도 바이트 단위로 복원되는지 확인한다.
        print("\n[AC-11] 크래시 후 restore 복원")
        crash_dir = root / "crash"
        crash_dir.mkdir(exist_ok=True)
        crash_src = crash_dir / "Sample.java"
        # 여러 줄로 둔다 — 정규식 폴백은 줄 시작에 오는 호출문만 매칭한다
        crash_src.write_text(
            "class Sample {\n"
            "    void a() {\n"
            "        b();\n"
            "    }\n"
            "    void b() {}\n"
            "}\n", encoding="utf-8")
        crash_sha = _sha(crash_src)
        crash_script = (
            "import sys, pathlib, os\n"
            "sys.path.insert(0, {cli_dir!r})\n"
            "import cli, mutators\n"
            "p = pathlib.Path({src!r})\n"
            "g = cli.SourceGuard(p, pathlib.Path({bak!r}))\n"
            "ms, _ = mutators.generate_mutants(p, 'a')\n"
            "g.apply(mutators.select_mutants(ms, 1)[0])\n"
            "os._exit(9)\n"
        ).format(cli_dir=str(HERE), src=str(crash_src),
                 bak=str(crash_dir / "artifacts" / ".backup"))
        subprocess.run([sys.executable, "-c", crash_script], capture_output=True, timeout=120)
        check("AC-11 강제 종료 시 소스가 변형된 채 남음(전제)", _sha(crash_src) != crash_sha)

        # 백업 디렉토리와 무관한 cwd에서 실행 — 절대 경로 기록 여부를 검증한다
        rr = subprocess.run(
            [sys.executable, str(CLI), "restore",
             "--artifact-dir", str(crash_dir / "artifacts")],
            capture_output=True, text=True, cwd=str(root), timeout=120)
        check("AC-11 restore 로 바이트 단위 복원", _sha(crash_src) == crash_sha,
              "restore 출력: {}".format(rr.stdout.strip()[:200]))
        check("AC-11 restore 가 .class/SUT 재빌드 필요를 경고", "재빌드" in rr.stdout)

        # ── AC-12: 루프 중간 SIGTERM — 소스 복원 + SUT 원복 재기동
        # 최종 원복이 정상 경로에만 있으면 중단 시 변형된 바이트코드가 SUT에 남는다.
        print("\n[AC-12] 루프 중간 SIGTERM 시 원본 소스·SUT 원복")
        subprocess.run(harness.build_cmd, shell=True, cwd=str(root), capture_output=True)
        class_sha_before = _sha(harness.classes / "OrderApi.class")
        slow_test = root / "slow_suite.py"
        slow_test.write_text(
            "import time, sys\ntime.sleep(4)\nsys.exit(0)\n", encoding="utf-8")
        proc = subprocess.Popen(
            [sys.executable, str(CLI), "run",
             "--file", str(harness.src), "--method", "handleCreate",
             "--max-mutants", "8",
             "--build-cmd", harness.build_cmd,
             "--restart-cmd", harness.restart_cmd,
             "--test-cmd", harness.test_cmd("slow_suite.py"),
             "--work-dir", str(root),
             "--artifact-dir", str(root / "artifacts-sig"),
             "--skip-baseline", "--allow-dirty"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        # 뮤턴트가 실제로 주입될 때까지 기다렸다가 시그널을 보낸다
        mutated_seen = False
        for _ in range(200):
            if _sha(harness.src) != original_sha:
                mutated_seen = True
                break
            if proc.poll() is not None:
                break
            time.sleep(0.05)
        check("AC-12 루프 중간에 소스가 변형된 상태를 포착(전제)", mutated_seen)
        proc.send_signal(signal.SIGTERM)
        try:
            sig_out, _ = proc.communicate(timeout=120)
        except subprocess.TimeoutExpired:
            proc.kill()
            sig_out = proc.communicate()[0] or ""
        check("AC-12 SIGTERM 후 소스가 바이트 단위로 복원됨",
              _sha(harness.src) == original_sha)
        check("AC-12 SIGTERM 후 SUT가 원본 클래스로 재빌드됨",
              _sha(harness.classes / "OrderApi.class") == class_sha_before,
              "클래스 해시 불일치 — 변형된 바이트코드가 남았다")
        check("AC-12 중단 시 PASS(0)를 반환하지 않음", proc.returncode != 0,
              "exit={}".format(proc.returncode))
        sig_backups = list((root / "artifacts-sig" / ".backup").glob("*.bak"))
        sig_locks = list((root / "artifacts-sig" / ".backup").glob("*.lock"))
        check("AC-12 중단 후 백업·잠금 잔존 없음", not sig_backups and not sig_locks,
              "잔존: {}".format([p.name for p in sig_backups + sig_locks]))

        # ── AC-13: restore 실패는 비영 종료 + 잠금 유지
        print("\n[AC-13] 복원 불가 항목에 대한 restore 실패 신호")
        bad_dir = root / "artifacts-bad" / ".backup"
        bad_dir.mkdir(parents=True, exist_ok=True)
        bad_target = root / "Ghost.java"
        bad_target.write_text("class Ghost {}\n", encoding="utf-8")
        bad_lock = bad_dir / "Ghost.java__deadbeef1234.lock"
        bad_lock.write_text("1", encoding="utf-8")
        (bad_dir / "manifest.json").write_text(json.dumps({
            str(bad_target): {
                "backup": str(bad_dir / "missing.bak"),
                "lock": str(bad_lock),
                "sha256": "0" * 64, "pid": 1, "ts": 0,
            }
        }), encoding="utf-8")
        rb = subprocess.run(
            [sys.executable, str(CLI), "restore", "--artifact-dir", str(root / "artifacts-bad")],
            capture_output=True, text=True, cwd=str(root), timeout=120)
        check("AC-13 복원 실패 시 비영 종료", rb.returncode != 0,
              "exit={}".format(rb.returncode))
        check("AC-13 미복원 대상의 잠금 파일 유지", bad_lock.exists())

        # ── AC-14: 오래된 plan 거부 (바이트 오프셋 어긋남)
        print("\n[AC-14] stale plan 거부")
        stale_dir = root / "artifacts-stale"
        subprocess.run(
            [sys.executable, str(CLI), "plan", "--file", str(harness.src),
             "--method", "handleCreate", "--max-mutants", "3",
             "--artifact-dir", str(stale_dir)],
            capture_output=True, text=True, timeout=120)
        plan_path = stale_dir / "OrderApi_handleCreate.plan.json"
        # 소스 앞에 주석 한 줄을 넣어 모든 바이트 오프셋을 민다
        harness.src.write_text("// shifted\n" + SUT_JAVA, encoding="utf-8")
        try:
            sp = subprocess.run(
                [sys.executable, str(CLI), "run", "--plan", str(plan_path),
                 "--build-cmd", harness.build_cmd,
                 "--restart-cmd", harness.restart_cmd,
                 "--test-cmd", harness.test_cmd("weak_suite.py"),
                 "--work-dir", str(root),
                 "--artifact-dir", str(stale_dir),
                 "--skip-baseline", "--allow-dirty"],
                capture_output=True, text=True, timeout=300)
            check("AC-14 소스가 바뀐 plan 재사용을 거부 (exit 2)", sp.returncode == 2,
                  "exit={}".format(sp.returncode))
            check("AC-14 거부 사유를 명시", "소스가 변경되었습니다" in sp.stdout)
        finally:
            harness.src.write_text(SUT_JAVA, encoding="utf-8")
            subprocess.run(harness.build_cmd, shell=True, cwd=str(root), capture_output=True)

        # ── AC-15: 존재하지 않는 메서드는 명시적 실패
        print("\n[AC-15] 대상 메서드 미존재 시 명시적 실패")
        nm = subprocess.run(
            [sys.executable, str(CLI), "plan", "--file", str(harness.src),
             "--method", "noSuchMethodHere",
             "--artifact-dir", str(root / "artifacts-nm")],
            capture_output=True, text=True, timeout=120)
        check("AC-15 미존재 메서드는 비영 종료", nm.returncode != 0,
              "exit={}".format(nm.returncode))
        check("AC-15 파일 전체로 조용히 폴백하지 않음",
              "메서드를 찾지 못했습니다" in nm.stdout)

        # ── AC-16: Docker 레시피 A (Docker 없으면 skip)
        print("\n[AC-16] Docker 컨테이너 SUT 뮤턴트 반영 (레시피 A)")
        if args.no_docker:
            print("  ⏭️  --no-docker 지정 — 건너뜁니다.")
        elif not _docker_available():
            print("  ⏭️  Docker 데몬을 사용할 수 없어 건너뜁니다.")
        else:
            run_docker_case(root, sys.executable, check)

        # ── AC-2 / AC-7: 원본 복원
        print("\n[AC-2/AC-7] 원본 복원 및 자원 정리")
        check("AC-2 소스가 바이트 단위로 복원됨", _sha(harness.src) == original_sha)
        backup_left = list((root / "artifacts" / ".backup").glob("*.bak"))
        check("AC-7 백업/잠금 파일이 남지 않음", not backup_left,
              "잔존: {}".format([p.name for p in backup_left]))

    finally:
        # teardown() 은 pidfile 이 아니라 **PID 로** 생존을 판정한다.
        # (pidfile 삭제 후 판정하면 SIGTERM 을 무시한 프로세스도 '정리됨'이 된다)
        leaked = harness.teardown()
        print("  {} AC-7 SUT 프로세스 잔존 0".format("✅" if not leaked else "❌"))
        if leaked:
            failed.append("AC-7 SUT 프로세스 잔존 0")
        else:
            passed.append("AC-7 SUT 프로세스 잔존 0")
        if args.keep:
            print("  작업 디렉토리 유지: {}".format(root))
        else:
            shutil.rmtree(root, ignore_errors=True)

    print("\n" + "=" * 72)
    print("  Results: {}/{} passed, {} failed".format(
        len(passed), len(passed) + len(failed), len(failed)))
    if failed:
        for f in failed:
            print("   ❌ {}".format(f))
    print("=" * 72)
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
