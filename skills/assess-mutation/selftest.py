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

라운드2 감사 결함 재현 (docs/design/mutation-score-gate.md 8절):
  AC-17 (A1) 실행하지 못한 뮤턴트가 사유와 함께 남고 분모 축소가 명시된다
  AC-18 (A1) result 가 plan 의 ID·지문을 재부여 없이 보존한다
  AC-19 (A2) --test-cmd 등 실행 커맨드가 산출물에 기록된다
  AC-20 (A1) --max-mutants 로 잘린 뮤턴트도 NOT_RUN 으로 남는다
  AC-21 (A3/A9) 죽인 테스트명이 기록되고 베이스라인 리포트가 보존된다
  AC-22 (A3) 실패한 테스트가 없는 RED 는 KILLED 로 세지 않는다
  AC-23 (A6) 후보를 만들지 못한 연산자를 사유와 함께 보고한다
  AC-24 (A5) 신규 연산자가 실제 Java 코드에서 후보를 만든다
  AC-25 (A8) 한 연산자가 표본을 독점하지 못한다
  AC-26 (A7) 인증·암호 클래스가 대상으로 선정된다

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

    # happyPath_수량미지정_기본값0 — 기본값 리터럴("0") 변조를 잡는 케이스
    st, body = get("/order/create?phone=01012345671&mode=STOCK")
    assert st == 200, st
    assert body["total"] == 0, body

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
    assert len(after) == before + 4, "audit log not written: %d -> %d" % (before, len(after))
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


# A1 재현 픽스처: 후보가 **두 엔진 모두에서 8개** 나오는 단순 호출문 나열.
# (tree-sitter/정규식 폴백 어느 쪽이든 REMOVE_CALL 8건 — 미실행 기록 검증이
#  엔진에 따라 흔들리지 않게 한다)
ABORT_PROBE_JAVA = r"""
public class AbortProbe {

    static void run() {
        stepOne();
        stepTwo();
        stepThree();
        stepFour();
        stepFive();
        stepSix();
        stepSeven();
        stepEight();
    }

    static void stepOne() {}
    static void stepTwo() {}
    static void stepThree() {}
    static void stepFour() {}
    static void stepFive() {}
    static void stepSix() {}
    static void stepSeven() {}
    static void stepEight() {}
}
"""

# A5 재현 픽스처: 1라운드 감사에서 "생성 불가"로 지적된 구문들을 한 파일에 모았다.
#   - `Owner savedOwner = ownerRepository.save(owner);`  대입문 RHS 호출 (petclinic 실측)
#   - `@Transactional` / `@Valid`                        어노테이션 (community 실측)
#   - 인접 dual-write 호출 두 개                          문장 순서 교환
#   - 리터럴, 인자 스왑, 경계 비교
SPRING_LIKE_JAVA = r"""
package com.example.owner;

import org.springframework.transaction.annotation.Transactional;

public class OwnerService {

    private final OwnerRepository ownerRepository;
    private final EventPublisher publisher;
    private final AuditLog auditLog;

    public OwnerService(OwnerRepository ownerRepository, EventPublisher publisher,
                        AuditLog auditLog) {
        this.ownerRepository = ownerRepository;
        this.publisher = publisher;
        this.auditLog = auditLog;
    }

    @Transactional
    public Owner createOwner(@Valid Owner owner) {
        if (owner.getAge() < 18) {
            throw new IllegalArgumentException("owner too young");
        }
        Owner savedOwner = ownerRepository.save(owner);
        publisher.publish(savedOwner);
        auditLog.write(savedOwner);
        auditLog.link(savedOwner, owner);
        auditLog.tag("created", "owner");
        return savedOwner;
    }
}
"""

# A8 재현 픽스처: 참조형 반환(RETURN_NULL) 후보가 압도적으로 많은 클래스.
# 이전 샘플링은 이런 파일에서 표본의 60%를 RETURN_NULL 로 채웠다.
NULL_HEAVY_JAVA = r"""
package com.example.owner;

public class OwnerRestController {

    private final OwnerService ownerService;

    public ResponseEntity getOne(String id) {
        if (id == null) {
            return ResponseEntity.badRequest().build();
        }
        return ownerService.findOne(id);
    }

    public ResponseEntity getAll(int page) {
        return ownerService.findAll(page);
    }

    public ResponseEntity search(String city) {
        return ownerService.search(city);
    }

    public ResponseEntity listPets(String id) {
        return ownerService.pets(id);
    }

    public ResponseEntity listVisits(String id) {
        return ownerService.visits(id);
    }

    public ResponseEntity update(String id, Owner owner) {
        if (id == null) {
            return ResponseEntity.badRequest().build();
        }
        Owner savedOwner = ownerService.save(owner);
        publisher.publish(savedOwner);
        return ResponseEntity.ok(savedOwner);
    }

    public ResponseEntity remove(String id) {
        ownerService.delete(id);
        return ResponseEntity.noContent().build();
    }
}
"""

# A3/A9 검증용 스위트: 표준 JUnit XML(TEST-*.xml)을 실제로 써서
# "어떤 테스트가 죽였는가" 근거 파싱과 베이스라인 리포트 보존을 검증한다.
JUNIT_SUITE = r'''
import json, os, sys, urllib.request, urllib.error, xml.sax.saxutils as sx

BASE = "http://127.0.0.1:" + os.environ["SUT_PORT"]
REPORT_DIR = os.environ["REPORT_DIR"]
FORCE_RC = os.environ.get("FORCE_RC", "")

def get(path, token="GOOD-TOKEN"):
    req = urllib.request.Request(BASE + path)
    if token:
        req.add_header("Access-Token", token)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode())

def happyPath_orderCreate_stock():
    st, body = get("/order/create?phone=01012345678&amount=10&mode=STOCK")
    assert st == 200, "status=%s" % st
    assert body["fulfillment"] == "SHIP_FROM_STOCK", body
    assert body["total"] == 20, body

def errorPath_badToken_401():
    st, body = get("/order/create?phone=01012345678&amount=1", token="BAD-TOKEN")
    assert st == 401, "status=%s" % st

def infraSmoke_noSutAccess():
    # FORCE_RC 모드 전용: SUT를 건드리지 않고 반드시 통과한다.
    # "테스트는 전부 통과했는데 스위트가 비영 종료" 상황을 결정론적으로 만든다.
    assert True

CASES = ([infraSmoke_noSutAccess] if FORCE_RC
         else [happyPath_orderCreate_stock, errorPath_badToken_401])

def main():
    results = []
    for fn in CASES:
        try:
            fn()
            results.append((fn.__name__, None))
        except BaseException as e:
            results.append((fn.__name__, "%s: %s" % (type(e).__name__, e)))
    failures = [r for r in results if r[1]]
    os.makedirs(REPORT_DIR, exist_ok=True)
    lines = ['<?xml version="1.0" encoding="UTF-8"?>']
    lines.append('<testsuite name="OrderApiBlackBoxIT" tests="%d" failures="%d" errors="0" skipped="0">'
                 % (len(results), len(failures)))
    for name, err in results:
        if err:
            lines.append('  <testcase classname="com.example.OrderApiBlackBoxIT" name="%s">' % name)
            lines.append('    <failure type="AssertionError" message=%s/>'
                         % sx.quoteattr(err[:200]))
            lines.append('  </testcase>')
        else:
            lines.append('  <testcase classname="com.example.OrderApiBlackBoxIT" name="%s"/>' % name)
    lines.append('</testsuite>')
    with open(os.path.join(REPORT_DIR, "TEST-OrderApiBlackBoxIT.xml"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    if FORCE_RC:
        # 테스트는 전부 통과했는데 스위트가 비영 종료하는 상황(컴파일/인프라 실패).
        # 종료코드만 보면 KILLED 로 오판하게 된다 — A3.
        return int(FORCE_RC)
    return 1 if failures else 0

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
        (root / "junit_suite.py").write_text(JUNIT_SUITE, encoding="utf-8")
        self.report_dir = root / "target" / "surefire-reports"
        self._write_restart_script()
        # 항상 실패하는 재기동 스크립트 — ERROR 재시도/미실행 기록 검증용
        fail = root / "restart_fail.sh"
        fail.write_text("#!/bin/bash\necho 'SUT boot failed (fixture)' >&2\nexit 1\n",
                        encoding="utf-8")
        fail.chmod(0o755)
        self.restart_fail_cmd = '"{}"'.format(fail)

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

    def junit_test_cmd(self, force_rc: str = "") -> str:
        return ('SUT_PORT={} SUT_AUDIT="{}" REPORT_DIR="{}" FORCE_RC="{}" "{}" "{}"'.format(
            self.port, self.audit, self.report_dir, force_rc,
            self.python, self.root / "junit_suite.py"))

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

# 실행별 고유 접미어 — 동시 실행(여러 세션·CI 병렬)이 같은 compose 프로젝트를
# 공유하면 down -v 가 서로의 컨테이너를 지우고 포트가 충돌한다. 접두어는 고정해
# 러너/사후 sweep 이 name=bbtg-q2-selftest 프리픽스로 안전하게 스코프할 수 있게 한다.
DOCKER_PROJECT = "bbtg-q2-selftest-{:06x}".format(os.getpid() ^ int.from_bytes(os.urandom(3), "big"))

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


def mutators_opt_in():
    """mutators.OPT_IN_OPERATORS 를 CLI 프로세스와 같은 인터프리터로 읽는다."""
    sys.path.insert(0, str(HERE))
    import mutators  # noqa: E402  (지연 임포트 — tree-sitter 유무와 무관)
    return list(mutators.OPT_IN_OPERATORS)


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
            "ms, _engine, _cov = mutators.generate_mutants(p, 'a')\n"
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

        # ══════════════════════════════════════════════════════════════════
        # 라운드2 감사 결함 재현 (A1~A6)
        # ══════════════════════════════════════════════════════════════════

        # ── AC-17 (A1): 실행하지 못한 뮤턴트가 사유와 함께 남고, 분모가 조용히 줄지 않는다
        # 재기동을 항상 실패시켜 3연속 ERROR 로 루프를 중단시킨다 → 나머지는 NOT_RUN.
        print("\n[AC-17] (A1) 미실행 뮤턴트 기록 + 분모 축소 명시")
        a1_dir = root / "artifacts-a1"
        probe_src = root / "AbortProbe.java"
        probe_src.write_text(ABORT_PROBE_JAVA, encoding="utf-8")
        probe_build = 'javac -d "{}" "{}"'.format(root / "probe-classes", probe_src)
        a1 = subprocess.run(
            [sys.executable, str(CLI), "run",
             "--file", str(probe_src), "--method", "run",
             "--max-mutants", "8",
             "--build-cmd", probe_build,
             "--restart-cmd", harness.restart_fail_cmd,
             "--test-cmd", harness.test_cmd("weak_suite.py"),
             "--work-dir", str(root), "--artifact-dir", str(a1_dir),
             "--error-retries", "0",
             "--skip-baseline", "--allow-dirty"],
            capture_output=True, text=True, timeout=600)
        a1_plan_path = a1_dir / "AbortProbe_run.plan.json"
        a1_result_path = a1_dir / "AbortProbe_run.result.json"
        check("AC-17 run 이 실제로 사용한 plan 을 산출물로 남김", a1_plan_path.exists(),
              "출력: {}".format(a1.stdout[-500:]))
        if a1_result_path.exists():
            a1_plan = json.loads(a1_plan_path.read_text(encoding="utf-8"))
            a1_report = json.loads(a1_result_path.read_text(encoding="utf-8"))
            planned_ids = [m["id"] for m in a1_plan["mutants"]]
            result_ids = [r["id"] for r in a1_report["results"]]
            not_run = [r for r in a1_report["results"] if r["status"] == "NOT_RUN"]
            check("AC-17 계획된 뮤턴트가 전부 결과에 존재 (누락 0)",
                  set(planned_ids) == set(result_ids) and len(planned_ids) > 3,
                  "plan={} result={}".format(planned_ids, result_ids))
            check("AC-17 미실행 뮤턴트가 NOT_RUN 으로 기록됨", len(not_run) > 0,
                  "counts={}".format(a1_report["counts"]))
            check("AC-17 미실행 뮤턴트마다 사유가 있음",
                  all(r.get("excluded_reason") for r in not_run),
                  "사유 없는 항목: {}".format(
                      [r["id"] for r in not_run if not r.get("excluded_reason")]))
            check("AC-17 분모 축소를 명시적으로 표기 (denominator_note)",
                  "NOT_RUN" in a1_report.get("denominator_note", ""),
                  a1_report.get("denominator_note", ""))
            check("AC-17 계획 대비 실행률이 산출물에 있음",
                  a1_report["plan_coverage"]["planned"] == len(planned_ids)
                  and a1_report["plan_coverage"]["not_run"] == len(not_run),
                  str(a1_report.get("plan_coverage")))
            check("AC-17 미실행이 있으면 PASS 를 주지 않음",
                  a1_report["verdict"] != "PASS" and a1.returncode != 0,
                  "verdict={} exit={}".format(a1_report["verdict"], a1.returncode))
            check("AC-17 판정되지 않은 최고위험 뮤턴트를 별도로 보고",
                  isinstance(a1_report.get("high_risk_unmeasured"), list)
                  and len(a1_report["high_risk_unmeasured"]) > 0,
                  str(a1_report.get("high_risk_unmeasured"))[:200])
            # ── AC-18 (A1): plan ID 재부여 금지 — 지문까지 일치해야 한다
            plan_fp = {m["id"]: m["fingerprint"] for m in a1_plan["mutants"]}
            result_fp = {r["id"]: r["fingerprint"] for r in a1_report["results"]}
            check("AC-18 result 가 plan 의 ID·지문을 그대로 보존 (재부여 금지)",
                  plan_fp == result_fp,
                  "plan={} result={}".format(plan_fp, result_fp))
            # ── AC-19 (A2): 실행 커맨드 기록
            cmds = a1_report.get("commands", {})
            check("AC-19 --test-cmd 가 산출물에 기록됨",
                  cmds.get("test_cmd") == harness.test_cmd("weak_suite.py"),
                  "기록값: {}".format(cmds.get("test_cmd")))
            check("AC-19 build/restart 커맨드도 기록됨",
                  bool(cmds.get("build_cmd")) and bool(cmds.get("restart_cmd")))
            check("AC-19 test-cmd 범위(대상 한정 여부)를 판정해 기록",
                  cmds.get("test_scope", {}).get("scope") in ("targeted", "unrestricted"),
                  str(cmds.get("test_scope")))
            md = (a1_dir / "AbortProbe_run.md").read_text(encoding="utf-8")
            check("AC-19 마크다운 리포트에 --test-cmd 가 포함됨", "--test-cmd" in md)
            check("AC-19 ERROR 뮤턴트의 실패 로그가 보존됨",
                  any(a.get("log") for r in a1_report["results"]
                      for a in r.get("attempt_log", [])),
                  "로그 경로 없음")
        else:
            check("AC-17 결과 산출물 생성", False, (a1.stdout + a1.stderr)[-800:])

        # ── AC-20 (A1): --max-mutants 로 잘린 뮤턴트도 NOT_RUN 으로 남는다
        print("\n[AC-20] (A1) plan 절삭분도 결과에 남는다")
        trunc_dir = root / "artifacts-trunc"
        subprocess.run(
            [sys.executable, str(CLI), "plan", "--file", str(probe_src),
             "--method", "run", "--max-mutants", "5",
             "--artifact-dir", str(trunc_dir)],
            capture_output=True, text=True, timeout=120)
        subprocess.run(
            [sys.executable, str(CLI), "run",
             "--plan", str(trunc_dir / "AbortProbe_run.plan.json"),
             "--max-mutants", "2",
             "--build-cmd", probe_build,
             "--restart-cmd", harness.restart_fail_cmd,
             "--test-cmd", harness.test_cmd("weak_suite.py"),
             "--work-dir", str(root), "--artifact-dir", str(trunc_dir),
             "--error-retries", "0", "--skip-baseline", "--allow-dirty"],
            capture_output=True, text=True, timeout=600)
        trunc_result = trunc_dir / "AbortProbe_run.result.json"
        if trunc_result.exists():
            tr = json.loads(trunc_result.read_text(encoding="utf-8"))
            truncated = [r for r in tr["results"]
                         if r["status"] == "NOT_RUN" and "max-mutants" in r.get("detail", "")]
            check("AC-20 --max-mutants 로 잘린 뮤턴트가 사유와 함께 남음",
                  len(truncated) >= 1,
                  "counts={}".format(tr["counts"]))
            check("AC-20 계획 총량(planned)이 절삭 전 기준으로 보고됨",
                  tr["counts"]["planned"] >= 5, str(tr["counts"]))
        else:
            check("AC-20 절삭 결과 산출물 생성", False, "result.json 없음")

        # ── AC-21 (A3/A9): KILLED 근거로 실패 테스트명을 기록 + 베이스라인 보존
        print("\n[AC-21] (A3/A9) 실패 테스트명 근거 + 베이스라인 리포트 보존")
        ev_dir = root / "artifacts-evidence"
        # validateToken 은 정규식 폴백에서도 RETURN_TRUE 를 만들 수 있어 두 엔진 모두에서
        # 결정적으로 KILLED 가 나온다 (인증 우회 뮤턴트 → 401 테스트가 실패).
        ev = subprocess.run(
            [sys.executable, str(CLI), "run",
             "--file", str(harness.src), "--method", "validateToken",
             "--max-mutants", "2", "--operators", "RETURN_TRUE,RETURN_FALSE",
             "--build-cmd", harness.build_cmd,
             "--restart-cmd", harness.restart_cmd,
             "--test-cmd", harness.junit_test_cmd(),
             "--report-glob", "target/surefire-reports/TEST-*.xml",
             "--work-dir", str(root), "--artifact-dir", str(ev_dir),
             "--allow-dirty"],
            capture_output=True, text=True, timeout=900)
        ev_result = ev_dir / "OrderApi_validateToken.result.json"
        if ev_result.exists():
            evr = json.loads(ev_result.read_text(encoding="utf-8"))
            killed = [r for r in evr["results"] if r["status"] == "KILLED"]
            check("AC-21 KILLED 뮤턴트가 JUnit 리포트를 근거로 판정됨",
                  bool(killed) and all(
                      r["kill_evidence"]["source"] == "junit-report" for r in killed),
                  "근거: {}".format([r["kill_evidence"]["source"] for r in evr["results"]]))
            check("AC-21 어떤 테스트가 죽였는지 기록됨",
                  bool(killed) and all(r["kill_evidence"]["failing_tests"] for r in killed),
                  "실패 테스트 목록이 비어 있음")
            baseline = evr.get("baseline", {})
            check("AC-21 베이스라인이 GREEN 으로 기록됨", baseline.get("green") is True,
                  str(baseline)[:200])
            check("AC-21 베이스라인 리포트가 별도 경로에 보존됨",
                  bool(baseline.get("preserved_reports"))
                  and Path(baseline["preserved_reports"][0]).exists(),
                  str(baseline.get("preserved_reports")))
            check("AC-21 베이스라인 리포트가 failures=0 임을 증거로 남김",
                  baseline.get("report_summary", {}).get("failures") == 0,
                  str(baseline.get("report_summary")))
        else:
            check("AC-21 결과 산출물 생성", False, (ev.stdout + ev.stderr)[-800:])

        # ── AC-22 (A3): rc != 0 이지만 실패한 테스트가 없으면 KILLED 로 세지 않는다
        print("\n[AC-22] (A3) 테스트 실패 없는 RED 는 KILLED 가 아니다")
        infra_dir = root / "artifacts-infra"
        subprocess.run(
            [sys.executable, str(CLI), "run",
             "--file", str(harness.src), "--method", "handleCreate",
             "--max-mutants", "1",
             "--build-cmd", harness.build_cmd,
             "--restart-cmd", harness.restart_cmd,
             "--test-cmd", harness.junit_test_cmd(force_rc="1"),
             "--report-glob", "target/surefire-reports/TEST-*.xml",
             "--work-dir", str(root), "--artifact-dir", str(infra_dir),
             "--error-retries", "0", "--skip-baseline", "--allow-dirty"],
            capture_output=True, text=True, timeout=900)
        infra_result = infra_dir / "OrderApi_handleCreate.result.json"
        if infra_result.exists():
            ir = json.loads(infra_result.read_text(encoding="utf-8"))
            statuses = [r["status"] for r in ir["results"]]
            check("AC-22 실패 테스트가 없는 RED 를 ERROR 로 분류 (KILLED 오판 방지)",
                  "KILLED" not in statuses and "ERROR" in statuses,
                  "상태: {}".format(statuses))
        else:
            check("AC-22 결과 산출물 생성", False, "result.json 없음")

        # ── AC-23 (A6): 후보를 못 만든 연산자를 리포트한다
        print("\n[AC-23] (A6) uncovered_operators 보고")
        unc = subprocess.run(
            [sys.executable, str(CLI), "plan", "--file", str(harness.src),
             "--method", "validateToken", "--max-mutants", "8",
             "--artifact-dir", str(root / "artifacts-unc")],
            capture_output=True, text=True, timeout=120)
        unc_plan = json.loads(
            (root / "artifacts-unc" / "OrderApi_validateToken.plan.json").read_text(
                encoding="utf-8"))
        check("AC-23 후보 0건 연산자를 사유와 함께 나열",
              bool(unc_plan["uncovered_operators"])
              and all(e["reason"] for e in unc_plan["uncovered_operators"]),
              str(unc_plan["uncovered_operators"])[:200])
        check("AC-23 plan 출력에 미커버 연산자 경고가 보임",
              "후보를 만들지 못한 연산자" in unc.stdout, unc.stdout[-300:])
        check("AC-23 연산자별 후보 수(operator_coverage)를 기록",
              len(unc_plan["operator_coverage"]) >= 9)
        if a1_result_path.exists():
            a1_report = json.loads(a1_result_path.read_text(encoding="utf-8"))
            check("AC-23 result.json 에도 uncovered_operators 가 전달됨",
                  "uncovered_operators" in a1_report)

        # ── AC-24 (A5): 신규 연산자가 실제 Java 코드에서 후보를 만든다
        print("\n[AC-24] (A5) 신규 연산자 후보 생성 (Spring 유사 코드)")
        spring_src = root / "OwnerService.java"
        spring_src.write_text(SPRING_LIKE_JAVA, encoding="utf-8")
        sp = subprocess.run(
            [sys.executable, str(CLI), "plan", "--file", str(spring_src),
             "--method", "createOwner", "--max-mutants", "40",
             "--operators", ",".join([
                 "REMOVE_CALL", "REMOVE_CALL_ASSIGN", "REMOVE_ANNOTATION",
                 "SWAP_STATEMENTS", "LITERAL", "SWAP_ARGS", "BOUNDARY"]),
             "--artifact-dir", str(root / "artifacts-a5"), "--json"],
            capture_output=True, text=True, timeout=120)
        sp_plan = json.loads(sp.stdout)
        sp_ops = {m["operator"] for m in sp_plan["mutants"]}
        assign_mutants = [m for m in sp_plan["mutants"]
                          if m["operator"] == "REMOVE_CALL_ASSIGN"]
        check("AC-24 @Transactional 제거 후보가 생성됨",
              any(m["operator"] == "REMOVE_ANNOTATION" and "Transactional" in m["description"]
                  for m in sp_plan["mutants"]),
              "생성된 연산자: {}".format(sorted(sp_ops)))
        if full_engine:
            check("AC-24 대입문 RHS 호출 제거 후보가 생성됨 (repository.save)",
                  any("ownerRepository.save(owner)" in m["original"] for m in assign_mutants),
                  "REMOVE_CALL_ASSIGN: {}".format([m["original"] for m in assign_mutants]))
            check("AC-24 대입문 치환이 인자 통과 형태 (타입 유지)",
                  any(m["replacement"] == "owner" for m in assign_mutants),
                  "치환: {}".format([m["replacement"] for m in assign_mutants]))
            check("AC-24 @Valid(파라미터 어노테이션) 제거 후보가 생성됨",
                  any("@Valid" in m["description"] for m in sp_plan["mutants"]))
            for op in ("SWAP_STATEMENTS", "LITERAL", "SWAP_ARGS", "BOUNDARY"):
                check("AC-24 {} 후보 생성".format(op), op in sp_ops,
                      "생성된 연산자: {}".format(sorted(sp_ops)))
            check("AC-24 SWAP_STATEMENTS 는 기본 표본에서 제외(옵트인)",
                  "SWAP_STATEMENTS" in mutators_opt_in(),
                  "옵트인 목록: {}".format(mutators_opt_in()))

        # ── AC-25 (A8): 한 연산자가 표본을 독점하지 못한다
        print("\n[AC-25] (A8) 연산자 쿼터 — RETURN_NULL 과대표집 방지")
        if full_engine:
            null_src = root / "OwnerRestController.java"
            null_src.write_text(NULL_HEAVY_JAVA, encoding="utf-8")
            nh = subprocess.run(
                [sys.executable, str(CLI), "plan", "--file", str(null_src),
                 "--max-mutants", "10",
                 "--artifact-dir", str(root / "artifacts-a8"), "--json"],
                capture_output=True, text=True, timeout=120)
            nh_plan = json.loads(nh.stdout)
            ops_count = {}
            for m in nh_plan["mutants"]:
                ops_count[m["operator"]] = ops_count.get(m["operator"], 0) + 1
            share = nh_plan["sampling"]["max_single_operator_share_pct"]
            classes = {m["assertion_class"] for m in nh_plan["mutants"]}
            check("AC-25 최다 연산자 점유율이 40% 이하", share <= 40.0,
                  "점유율 {}% / 분포 {}".format(share, ops_count))
            check("AC-25 RETURN_NULL 이 표본의 과반을 넘지 않음",
                  ops_count.get("RETURN_NULL", 0) * 2 <= len(nh_plan["mutants"]),
                  "분포: {}".format(ops_count))
            check("AC-25 서로 다른 단언 종류가 2개 이상 표본에 포함", len(classes) >= 2,
                  "단언 종류: {}".format(sorted(classes)))
            check("AC-25 부수효과(side_effect) 단언 뮤턴트가 표본에 포함",
                  "side_effect" in classes, "단언 종류: {}".format(sorted(classes)))

        # ── AC-26 (A7): 인증·암호 클래스를 대상으로 선정한다
        print("\n[AC-26] (A7) 보안 임계 클래스 대상 선정")
        t_root = root / "targetproj"
        (t_root / "src" / "main" / "java" / "com" / "example").mkdir(parents=True, exist_ok=True)
        pkg = t_root / "src" / "main" / "java" / "com" / "example"
        (pkg / "JwtTokenInterceptor.java").write_text(
            "package com.example;\npublic class JwtTokenInterceptor {}\n", encoding="utf-8")
        (pkg / "EnvelopeCryptoService.java").write_text(
            "package com.example;\npublic class EnvelopeCryptoService {}\n", encoding="utf-8")
        (pkg / "OwnerRestController.java").write_text(
            "package com.example;\npublic class OwnerRestController {}\n", encoding="utf-8")
        auth_json = t_root / "auth.json"
        auth_json.write_text(json.dumps({
            "auth_type": "interceptor",
            "interceptors": [{"class_name": "JwtTokenInterceptor",
                              "file": str(pkg / "JwtTokenInterceptor.java")}],
        }, ensure_ascii=False), encoding="utf-8")
        dep_md = t_root / "OwnerRestController.md"
        dep_md.write_text(
            "# OwnerRestController Dependency Tree\n\n"
            "## 암복호화 패턴 요약\n\n"
            "| 위치 | 알고리즘 |\n|---|---|\n"
            "| EnvelopeCryptoService.encrypt | AES-GCM |\n", encoding="utf-8")
        tg = subprocess.run(
            [sys.executable, str(CLI), "targets",
             "--controller-file", str(pkg / "OwnerRestController.java"),
             "--src-root", str(t_root / "src" / "main" / "java"),
             "--auth-artifact", str(auth_json),
             "--dependency-map", str(dep_md),
             "--artifact-dir", str(t_root / "artifacts"), "--json"],
            capture_output=True, text=True, timeout=120)
        tg_result = json.loads(tg.stdout)
        tiers = {t["class"]: t["tier"] for t in tg_result["targets"]}
        check("AC-26 inspect-auth 의 인터셉터가 T0 대상에 포함",
              tiers.get("JwtTokenInterceptor") == "T0-auth", str(tiers))
        check("AC-26 dependency-map 의 암복호화 클래스가 T0 대상에 포함",
              tiers.get("EnvelopeCryptoService") == "T0-crypto", str(tiers))
        check("AC-26 컨트롤러는 T2 로 분류 (유일 대상이 되지 않음)",
              tiers.get("OwnerRestController") == "T2-controller", str(tiers))
        check("AC-26 인증 대상에 RETURN_TRUE 연산자를 지시",
              "RETURN_TRUE" in next(
                  (t["operators"] for t in tg_result["targets"]
                   if t["class"] == "JwtTokenInterceptor"), []),
              str(tg_result["targets"])[:300])
        check("AC-26 대상 파일 경로가 소스 루트에서 해석됨",
              all(t["file"] for t in tg_result["targets"]),
              str([(t["class"], t["file"]) for t in tg_result["targets"]]))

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
