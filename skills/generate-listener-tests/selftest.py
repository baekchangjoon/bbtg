#!/usr/bin/env python3
"""generate-listener-tests JVM 셀프테스트 — 지원 클래스 10종(부록 A.1) + ListenerIsolationConfig 를 실제로 컴파일·실행해 검증한다.

브로커·Docker 없이 돈다: dry-run 출력, 순수 함수, 최소 Spring 컨텍스트(도달 불가 bootstrap/connection — 기동 판정만 본다).
필요: JDK 17+ (javac/java), ~/.m2 의 spring-kafka 3.1.4·spring-rabbit 3.1.4 등(없으면 mvn dependency:get, 그래도 없으면 SKIP).
batch-map 은 실제 `inspect-batch --listener` 산출물을 쓴다(tests/springboot-listener). 소스 정적 검사는 JDK 없이도 돈다.

실행: python3 skills/generate-listener-tests/selftest.py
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
SUPPORT = _SKILL / "selftest_support"
sys.path.insert(0, str(SUPPORT))
import fetch_deps  # noqa: E402

TEMPLATES = _SKILL / "templates"
OVERRIDE = TEMPLATES / "override" / "io" / "bbtg" / "override" / "ListenerIsolationConfig.java"
FIXTURE = _ROOT / "tests" / "springboot-listener"
LPKG = "com.example.order.listener."
PKG = "bbtg.selftest"
# 부록 A.1 정본 매니페스트 순서 (스킬 디렉터리, 클래스)
MANIFEST = (("generate-batch-tests", "BatchLauncher"), ("generate-batch-tests", "Db"),
            ("common_lib", "SchemaDb"), ("common_lib", "TestSchema"), ("common_lib", "J8"),   # 4d: BatchLauncher 가 J8 헬퍼를 쓴다
            ("common_lib", "J8Http"),   # 4d Task 9: WireMockStubs 가 J8Http 로 보낸다
            ("generate-scheduled-tests", "MiniJson"), ("generate-scheduled-tests", "WireMockStubs"),
            ("generate-listener-tests", "ListenerEnv"), ("generate-listener-tests", "KafkaProbe"),
            ("generate-listener-tests", "RabbitProbe"), ("generate-listener-tests", "ListenerLauncher"))
# close 가 listConsumerGroups 로 보는 group 목록 (dry-run 주입): 예약 group + @RetryableTopic 파생 2개 + 다른 tid + 공유
DRY_GROUPS = ("stats-svc.T1", "stats-svc-retry.T1", "stats-svc-dlt.T1", "stats-svc.T2", "shared-g")
TID_SCOPED = re.compile(r"\.T1($|[.\-_])")   # ListenerLauncher.tidScoped 와 같은 규칙 (tid=T1)
NEW_TEMPLATES = ("ListenerEnv", "KafkaProbe", "RabbitProbe", "ListenerLauncher")

_results, _skips = [], []


def check(name, actual, expected):
    _results.append((name, actual == expected, actual, expected))


def skip(name, reason):
    _skips.append((name, reason))


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8") if p.exists() else ""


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


JAVAC, JAVA = _find_jdk_tool("javac"), _find_jdk_tool("java")
_WORK = Path(tempfile.mkdtemp(prefix="bbtg-glt-selftest-"))


def _java_env():
    e = dict(os.environ)
    e.pop("JAVA_TOOL_OPTIONS", None)
    return e


def _cp(*parts) -> str:
    out = []
    for p in parts:
        if isinstance(p, (list, tuple)):
            out += [str(x) for x in p]
        else:
            out.append(str(p))
    return os.pathsep.join(out)


def java_cmd(cp, args, props=()):
    return [JAVA, "-Dfile.encoding=UTF-8", "-Dstdout.encoding=UTF-8", "-cp", cp] + list(props) + list(args)


def run_parallel(cmds, timeout=90):
    """[(key, argv)] 를 동시에 실행 → {key: CompletedProcess 유사 (rc, out, err)}. 시간 예산(러너 120초)을 지키려고 병렬로 돈다."""
    procs = {k: subprocess.Popen(c, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=_java_env()) for k, c in cmds}
    out = {}
    deadline = time.time() + timeout
    for k, p in procs.items():
        try:
            o, e = p.communicate(timeout=max(1, deadline - time.time()))
        except subprocess.TimeoutExpired:
            p.kill()
            o, e = p.communicate()
            e = (e or "") + "\n[TIMEOUT]"
        out[k] = (p.returncode, o or "", e or "")
    return out


def segments(text):
    """'=== name' 머리줄로 나눈 시나리오별 (R dict, 그 밖의 줄 목록)."""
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
        else:
            segs[cur][1].append(line)
    return segs


def containers(lines):
    """'C id=… auto=… group=… reset=…' → [dict]."""
    out = []
    for line in lines:
        if line.startswith("C "):
            out.append(dict(tok.split("=", 1) for tok in line[2:].split(" ") if "=" in tok))
    return out


def java_hash(s: str) -> int:
    h = 0
    for ch in s:
        h = (31 * h + ord(ch)) & 0xFFFFFFFF
    return h - (1 << 32) if h >= (1 << 31) else h


def lis_bm(fqn_method: str):
    """실 inspect-batch --listener 산출물 (실패 시 None)."""
    r = subprocess.run([sys.executable, str(_ROOT / "skills" / "inspect-batch" / "cli.py"), "--path", str(FIXTURE),
                        "--listener", LPKG + fqn_method, "--no-save"], capture_output=True, text=True, timeout=120)
    try:
        return json.loads(r.stdout)
    except ValueError:
        return None


def write_json(name, obj) -> Path:
    p = _WORK / name
    p.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    return p


def section(lines, start, end):
    """lines 에서 start 머리줄 다음부터 end 머리줄 전까지."""
    if start not in lines:
        return None
    i = lines.index(start) + 1
    j = lines.index(end, i) if end in lines[i:] else len(lines)
    return lines[i:j]


def first_index(lines, prefix):
    for i, l in enumerate(lines):
        if l.startswith(prefix):
            return i
    return -1


# ---------------------------------------------------------------- 정적 검사 (JDK 불필요)
def static_checks():
    srcs = {n: _read(TEMPLATES / (n + ".java")) for n in NEW_TEMPLATES}
    check("부록 A.1: 신설 템플릿 4종 1행 package ${PACKAGE};", [s.split("\n", 1)[0] for s in srcs.values()], ["package ${PACKAGE};"] * 4)
    ov = _read(OVERRIDE)
    check("부록 A.1: ListenerIsolationConfig 고정 패키지 io.bbtg.override", ov.split("\n", 1)[0], "package io.bbtg.override;")
    kp, rp = srcs["KafkaProbe"], srcs["RabbitProbe"]
    check("REQ-221a: KafkaProbe 에 seekToEnd 없음 + endOffsets·assign·seek 사용",
          ("seekToEnd" in kp, "endOffsets" in kp, ".assign(" in kp, "::seek" in kp or ".seek(" in kp), (False, True, True, True))
    check("REQ-221a: KafkaProbe 구독 컨슈머에 group.id 미설정", ("GROUP_ID_CONFIG" in kp, '"group.id"' in kp), (False, False))
    check("REQ-222a: RabbitProbe basicPublish(…, true, …) mandatory + addReturnListener + confirmSelect + waitForConfirmsOrDie",
          (bool(re.search(r"basicPublish\([^;]*?,\s*true\s*,", rp)), "addReturnListener" in rp, "confirmSelect" in rp, "waitForConfirmsOrDie" in rp),
          (True, True, True, True))
    check("REQ-222: Rabbit 발행 content_type application/json (Jackson2JsonMessageConverter)", '"application/json"' in rp, True)
    check("REQ-228a: phase Integer.MAX_VALUE - 1000 + 비대상 setAutoStartup(false)",
          ("Integer.MAX_VALUE - 1000" in ov, '"setAutoStartup"' in ov), (True, True))
    check("REQ-228c: Kafka·Rabbit 클래스 import 없음 (리플렉션 전용)",
          re.findall(r"^import\s+(?:org\.springframework\.(?:kafka|amqp)|org\.apache\.kafka|com\.rabbitmq)\S*", ov, re.M), [])
    check("REQ-229b: Rabbit Direct(getActiveConsumerCount 없음) → isRunning 경로 (소스 경로)",
          ('"getActiveConsumerCount"' in ov, 'invoke(container, "isRunning"' in ov, '"getAssignedPartitions"' in ov), (True, True, True))
    check("REQ-228: Java 8 문법 — record·var·패턴 매칭 instanceof 없음",
          (bool(re.search(r"\brecord\s+\w+\s*\(", ov)), bool(re.search(r"\bvar\s+\w+\s*=", ov)), bool(re.search(r"instanceof\s+[\w.<>?]+\s+\w+\s*[)&|]", ov))),
          (False, False, False))


# ---------------------------------------------------------------- JVM
def javac(dest: Path, cp: str, files, release="17"):
    dest.mkdir(parents=True, exist_ok=True)
    return [JAVAC, "--release", release, "-encoding", "UTF-8", "-nowarn", "-cp", cp, "-d", str(dest)] + [str(f) for f in files]


def jvm_checks(jars_probe, jars_both, jars_k, jars_r, jars_spring):
    t0 = time.time()
    src = _WORK / "support-src"
    src.mkdir(parents=True, exist_ok=True)
    support_files = []
    for skill, n in MANIFEST:
        text = _read(_ROOT / "skills" / skill / ("java_templates" if skill == "common_lib" else "templates") / (n + ".java"))
        (src / (n + ".java")).write_text(text.replace("${PACKAGE}", PKG), encoding="utf-8")
        support_files.append(src / (n + ".java"))
    env_files = [src / (n + ".java") for n in ("BatchLauncher", "Db", "SchemaDb", "TestSchema", "J8", "MiniJson", "ListenerEnv")]   # 4c: BatchLauncher.launchPlainMain 이 TestSchema 를 참조
    harness_support = [SUPPORT / "ListenerProbe.java", SUPPORT / "RegistryStress.java"]
    cs, cb, ck, cr, c8 = (_WORK / x for x in ("classes-support", "classes-both", "classes-k", "classes-r", "classes-o8"))
    comp = run_parallel([
        ("support", javac(cs, _cp(jars_probe), support_files + harness_support)),
        ("both", javac(cb, _cp(jars_both), [OVERRIDE, SUPPORT / "IsolationKafka.java", SUPPORT / "IsolationRabbit.java"])),
        ("kafka", javac(ck, _cp(jars_k), [OVERRIDE, SUPPORT / "IsolationKafka.java"])),
        ("rabbit", javac(cr, _cp(jars_r), [OVERRIDE, SUPPORT / "IsolationRabbit.java"])),
        ("o8", javac(c8, _cp(jars_spring), [OVERRIDE], release="8")),
        ("envonly", javac(_WORK / "classes-envonly", "", env_files)),
        ("kafkaonly", javac(_WORK / "classes-kafkaonly", _cp([j for j in jars_probe if "kafka-clients" in str(j)]), env_files + [src / "KafkaProbe.java"])),
    ], timeout=100)

    def ok(k):
        rc, o, e = comp[k]
        return (rc, (o + e)[-1500:] if rc else "")

    check("REQ-225~227: 지원 클래스 10종(부록 A.1 순서) + 하네스 javac --release 17 (kafka-clients·amqp-client·mysql)", ok("support"), (0, ""))
    check("REQ-228: ListenerIsolationConfig + 하네스 javac --release 17 (spring-kafka + spring-rabbit)", ok("both"), (0, ""))
    check("REQ-228c: Kafka 만 있는 classpath 컴파일", ok("kafka"), (0, ""))
    check("REQ-228c: Rabbit 만 있는 classpath 컴파일", ok("rabbit"), (0, ""))
    check("REQ-228c: ListenerIsolationConfig 단독 javac --release 8 (spring-context 만, Kafka·Rabbit 없음)", ok("o8"), (0, ""))
    check("분리 컴파일: ListenerEnv + 1·2차 지원 클래스만 (클라이언트 jar 없음)", ok("envonly"), (0, ""))
    check("분리 컴파일: KafkaProbe + ListenerEnv (kafka-clients 만, amqp-client 없음)", ok("kafkaonly"), (0, ""))
    print("  (컴파일 %.1fs)" % (time.time() - t0))
    if comp["support"][0] != 0:
        print("  ❌ 지원 클래스 컴파일 실패 — 이후 지원 클래스 케이스 중단\n" + comp["support"][2][-3000:])
    support_ok = comp["support"][0] == 0
    cp_s = _cp(cs, jars_probe)

    # ---------- batch-map (실 inspect-batch 산출물) ----------
    maps = {n: lis_bm(n) for n in ("StatsListener#onPageView", "InventoryListener#onStock", "TallyListener#onTally", "PaymentListener#onPayment")}
    maps_ok = all(isinstance(v, dict) and v.get("kind") == "message_listener" for v in maps.values())
    if not maps_ok:
        skip("REQ-225a·226·227 (batch-map 의존)", "inspect-batch --listener 실패: " + ", ".join(k for k, v in maps.items() if not isinstance(v, dict)))
    stats = maps["StatsListener#onPageView"]
    bmdir = _WORK / "batch-map"
    bmdir.mkdir()
    jobs = []
    if support_ok:
        reg = _WORK / "probe-resources.txt"
        props = ["-Dtest.listener.batch-map-dir=" + str(bmdir), "-Dbbtg.selftest.registry=" + str(reg)]
        if maps_ok:
            for n, m in maps.items():
                (bmdir / (m["file_stem"] + ".json")).write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")
        jobs.append(("probe", java_cmd(cp_s, [PKG + ".ListenerProbe", "drained", "numericId", "kafkaMsg", "rabbitPure", "awaitReady", "env", "registry", "awaitDb", "runRecord", "END"], props)))
        jobs.append(("send", java_cmd(cp_s, [PKG + ".KafkaProbe", "--dry-run-send", "T1", "orders", "k1", '{"orderId":"T1-1"}', "com.x.Evt", "x-user=1"])))
        jobs.append(("send0", java_cmd(cp_s, [PKG + ".KafkaProbe", "--dry-run-send", "T1", "orders", "k1", '{"orderId":"T1-1"}', "-"])))
        jobs.append(("pub", java_cmd(cp_s, [PKG + ".RabbitProbe", "--dry-run-publish", "T1", "inventory", "stock.updated", '{"sku":"T1-1"}', "x-user=1"])))
        jobs.append(("subdef", java_cmd(cp_s, [PKG + ".RabbitProbe", "--dry-run-subscribe", "T1", "", "direct", "tally.q", "tally.q"])))
        jobs.append(("stress", java_cmd(cp_s, [PKG + ".RegistryStress", "spawn", str(_WORK / "stress-resources.txt")])))
        if maps_ok:
            launch = [PKG + ".ListenerLauncher", "--dry-run", "T1"]
            ds = "--spring.datasource.url=jdbc:mysql://db:3306/orderdb_T1"
            shared = dict(stats, error_handling=dict(stats["error_handling"], dlt={"topic": "shared-dead"}), reply={"destination": "stats-replies"})
            jobs += [
                ("l-stats", java_cmd(cp_s, launch + [str(bmdir / (stats["file_stem"] + ".json")), "40", ds], ["-Dtest.run.id=R1"])),
                ("l-groups", java_cmd(cp_s, launch + [str(bmdir / (stats["file_stem"] + ".json")), "40"],
                                      ["-Dtest.run.id=R1", "-Dbbtg.dry-run.groups=" + ",".join(DRY_GROUPS)])),
                ("l-allow", java_cmd(cp_s, launch + [str(bmdir / (stats["file_stem"] + ".json")), "40"], ["-Dtest.run.id=R1", "-Dtest.listener.startup-allowance=90"])),
                ("l-shared", java_cmd(cp_s, launch + [str(write_json("stats-shared.json", shared)), "40"], ["-Dtest.run.id=R1"])),
                ("l-inv", java_cmd(cp_s, launch + [str(bmdir / (maps["InventoryListener#onStock"]["file_stem"] + ".json")), "40"], ["-Dtest.run.id=R1"])),
                ("l-tally", java_cmd(cp_s, launch + [str(bmdir / (maps["TallyListener#onTally"]["file_stem"] + ".json")), "40"], ["-Dtest.run.id=R1"])),
                ("l-pay", java_cmd(cp_s, launch + [str(bmdir / (maps["PaymentListener#onPayment"]["file_stem"] + ".json")), "40"], ["-Dtest.run.id=R1"])),
            ]
    iso_k = _cp(cb, jars_both)
    if comp["both"][0] == 0:
        jobs.append(("isoK", java_cmd(iso_k, [PKG + ".IsolationKafka", "byMethod", "byId", "retryTopics", "realRetryable", "filtering", "notFound", "END"])))
        jobs.append(("isoR", java_cmd(iso_k, [PKG + ".IsolationRabbit", "byMethod", "byId", "END"])))
    if comp["kafka"][0] == 0:
        jobs.append(("isoKonly", java_cmd(_cp(ck, jars_k), [PKG + ".IsolationKafka", "byMethod", "END"])))
    if comp["rabbit"][0] == 0:
        jobs.append(("isoRonly", java_cmd(_cp(cr, jars_r), [PKG + ".IsolationRabbit", "byMethod", "END"])))
    res = run_parallel(jobs, timeout=90)

    if support_ok:
        probe_checks(res["probe"])
        dry_probe_checks(res)
        stress_checks(res["stress"], _WORK / "stress-resources.txt")
        if maps_ok:
            launcher_checks(res, stats)
    if "isoK" in res:
        iso_kafka_checks(res["isoK"], "")
        iso_rabbit_checks(res["isoR"], "")
    if "isoKonly" in res:
        iso_kafka_checks(res["isoKonly"], " [Kafka 만 있는 classpath]", only_by_method=True)
    if "isoRonly" in res:
        iso_rabbit_checks(res["isoRonly"], " [Rabbit 만 있는 classpath]", only_by_method=True)
    print("  (Java 케이스 %.1fs)" % (time.time() - t0))


def probe_checks(r):
    rc, out, err = r
    segs = segments(out)
    if "END" not in segs:
        check("ListenerProbe 완주", (rc, err[-2000:]), (0, ""))
    d = segs.get("drained", ({}, []))[0]
    check("REQ-223a: drained — t0+interval 미만 지연 표본은 무시", d.get("delayed"), "false")
    check("REQ-223a: drained — interval 이상 떨어진 0/0 표본 연속 2회 → true", d.get("consecutive"), "true")
    check("REQ-223a: drained — 중간 비0(unacked) 표본이 연속을 리셋", (d.get("reset"), d.get("resetThenOk")), ("false", "true"))
    check("REQ-223a: drained — t0 이전 표본(0/0·ready>0) 무시", (d.get("beforeT0"), d.get("beforeT0Ready")), ("false", "true"))
    check("REQ-223a: drained — interval 미달 간격의 연속 0/0 은 1회로 셈", d.get("shortGap"), "false")
    n = segs.get("numericId", ({}, []))[0]
    tid = n.get("tid", "")
    base = (java_hash(tid) % 1_000_000_000) * 1000
    check("REQ-225d: numericId = floorMod(hashCode, 1e9)*1000 + n (n=0, 999)", (n.get("n0"), n.get("n999")), (str(base), str(base + 999)))
    check("REQ-225d: numericId 음수 hashCode 도 floorMod 로 양수", (n.get("negHash") == str((java_hash(n.get("negTid", "")) % 1_000_000_000) * 1000 + 7), n.get("negHashSign")), (True, "true"))
    check("REQ-225d: numericId n<0·n≥1000 → IllegalArgumentException", (n.get("errNeg"), n.get("err1000")), ("IllegalArgumentException", "IllegalArgumentException"))
    check("REQ-225d: numericId < 10^12", n.get("lt1e12"), "true")
    a = segs.get("awaitDb", ({}, []))[0]
    check("awaitDb: 함수형 폴링 — 3번째 조회에서 도달", a.get("reached"), "3")
    check("awaitDb: 타임아웃 → AssertionError('DB 종단 상태 미도달: sql=… expected=5 last=2')",
          all(x in a.get("timeout", "") for x in ("AssertionError", "DB 종단 상태 미도달", "sql=SELECT COUNT(*) FROM T", "expected=5", "last=2")), True)
    rr = segs.get("runRecord", ({}, []))[0]
    check("REQ-263a/264a 근거: recordProbeRun — run-dir 없으면 무기록 / 있으면 state=PROBE·started_at=open 시각 / 기존 기록(폴백·호출기) 보존",
          (rr.get("noDir"), rr.get("state"), rr.get("startedAt"), rr.get("keepExisting")), ("0", "true", "true", "true"))
    check("REQ-259: WireMockStubs.countBody(method, urlPath) — POST 재시도 횟수 조회 본문 (count(urlPath) 는 GET 유지)",
          (rr.get("wmPost"), rr.get("wmGet")), ('{"method":"POST","urlPath":"/t/T1/approve"}', '{"method":"GET","urlPath":"/t/T1/rates"}'))
    check("REQ-223a0: rabbitmqctl list_queues 파싱 — {ready, unacked, consumers}, 없는 큐 null (실시간 소스, management 5초 표본 지연 회피)",
          (rr.get("ctl.slow"), rr.get("ctl.missing")), ("[0, 1, 1]", "null"))
    check("REQ-223a0: test.rabbit.ctl-argv 없으면 management 경로(null), 있으면 JSON 배열",
          (rr.get("ctl.argvNone"), rr.get("ctl.argv")), ("null", "[docker, compose, -p, p1, exec, -T, rabbitmq, rabbitmqctl]"))
    check("REQ-223a0: 실시간 소스 drained(interval 0) — 0/0 연속 2회만 소진", (rr.get("ctl.drained2"), rr.get("ctl.drained1")), ("true", "false"))
    k = segs.get("kafkaMsg", ({}, []))[0]
    tm = k.get("timeout", "")
    check("REQ-220b: timeoutMessage — 처리 미완료·topic·partition·offset·committed·group·state·members·컨테이너 State",
          all(s in tm for s in ("처리 미완료", "topic=orders", "partition=0", "offset=41", "committed=40", "group=order-svc", "state=Stable", "members=1",
                                "container=exited 137 true")), True)
    check("REQ-220b: 공유 컨테이너 sys prop 없으면 sharedContainerState()='-'", k.get("containerNoProp"), "-")
    check("REQ-221c: missMessage — 메시지 미수신: topic=… filter=… seen=<n>", k.get("miss"), "메시지 미수신: topic=orders.DLT filter=tid-filter seen=3")
    check("REQ-221d: hasTid — 헤더 bbtg-tid·값 포함 true, 무관 false", (k.get("hasTid.header"), k.get("hasTid.value"), k.get("hasTid.none")), ("true", "true", "false"))
    check("REQ-220a: committedReached — offset+1 경계 (=offset false, offset+1 true, offset+2 true, -1 false)",
          (k.get("committed.eq"), k.get("committed.next"), k.get("committed.gt"), k.get("committed.none")), ("false", "true", "true", "false"))
    rp = segs.get("rabbitPure", ({}, []))[0]
    check("REQ-224a: bindingFor topic — exchange·routing key 그대로, 인자 없음", rp.get("bind.topic"), "{exchange=inventory, routing_key=stock.*, arguments={}}")
    check("REQ-224a: bindingFor headers — routing key 비움 + x-match 기본 all + 원래 인자 유지",
          rp.get("bind.headers"), "{exchange=hx, routing_key=, arguments={type=a, x-match=all}}")
    check("REQ-224a: bindingFor headers — 명시 x-match=any 유지", rp.get("bind.headersAny"), "{exchange=hx, routing_key=, arguments={x-match=any, type=a}}")
    check("REQ-224b: bindingFor 기본 exchange → IllegalStateException", rp.get("bind.default", "").split(":")[0], "IllegalStateException")
    check("REQ-223b: Rabbit timeoutMessage 소비자 0 → '리스너 미기동' + consumers·messages_unacknowledged",
          all(s in rp.get("timeout0", "") for s in ("처리 미완료", "queue=q", "consumers=0", "messages_unacknowledged=0", "리스너 미기동")), True)
    check("REQ-223b: 소비자 ≥1 이면 '리스너 미기동' 없음", ("리스너 미기동" in rp.get("timeout1", "x리스너 미기동"), "messages_unacknowledged=2" in rp.get("timeout1", "")), (False, True))
    check("REQ-223d: test.rabbit.stats-interval-ms 미지정 500, 1234 지정 1234", (rp.get("stats.default"), rp.get("stats.set")), ("500", "1234"))
    a = segs.get("awaitReady", ({}, []))[0]
    check("REQ-226d: awaitReady READY 줄 → 반환", a.get("ready"), "OK")
    check("REQ-229b: awaitReady 가 매칭한 READY 줄을 stdout 에 남긴다 (실행기 출력·E2E-L6/L7 근거)",
          any(x.startswith("bbtg ListenerLauncher BBTG_LISTENER_READY target=x.Y#on group=g.T1 assigned=1") for x in segs.get("awaitReady", ({}, []))[1]), True)
    check("REQ-226d: awaitReady ListenerNotFound → AssertionError('폴백 대상 미매칭: … candidates=…')",
          (a.get("notfound", "").startswith("폴백 대상 미매칭"), "candidates=[a(x.Y#on)]" in a.get("notfound", "")), (True, True))
    check("REQ-226d: awaitReady 시한 초과 → AssertionError('폴백 인스턴스 미준비: allowance=1s …'), 1~5초 안",
          (a.get("timeout", "").startswith("폴백 인스턴스 미준비: allowance=1s"), 900 <= int(a.get("timeoutMs", "0")) < 5000), (True, True))
    check("REQ-226d: awaitReady 로그 종료(컨테이너 종료) → 즉시 '폴백 인스턴스 미준비'",
          (a.get("eof", "").startswith("폴백 인스턴스 미준비"), int(a.get("eofMs", "9999")) < 900), (True, True))
    e = segs.get("env", ({}, []))[0]
    if e.get("skip"):
        skip("REQ-225a (ListenerEnv batch-map)", e["skip"])
    else:
        check("REQ-225a: ListenerEnv entry/group/destination (Stats 실 batch-map)", (e.get("kind"), e.get("group"), e.get("destination")),
              ("message_listener", "stats-svc", "page-views"))
        check("REQ-225a: ListenerEnv.route input/dlq (Inventory 실 batch-map)",
              (e.get("route.input"), e.get("route.dlq")),
              ("Route[vhost=/, exchange=inventory, exchangeType=topic, routingKey=stock.updated, queue=stock.q, bindingArguments={}]",
               "Route[vhost=/, exchange=inventory.dlx, exchangeType=direct, routingKey=stock.dead, queue=stock.dlq, bindingArguments={}]"))
        check("REQ-225a: route(…, 'reply') 없음 → AssertionError, 잘못된 which → IllegalArgumentException",
              (e.get("route.reply", "").split(":")[0], e.get("route.bad", "").split(":")[0]), ("AssertionError", "IllegalArgumentException"))
        check("REQ-219c: ListenerEnv.typeHeader — Stats 는 null", e.get("typeHeader"), "null")
    check("REQ-225b: sharedDb() sys prop 없음 → AssertionError('공유 SUT 미기동 — run-listener-tests 로 실행')",
          e.get("sharedDb", "").startswith("공유 SUT 미기동 — run-listener-tests 로 실행"), True)
    check("REQ-225b: sharedDb() sys prop 있으면 그 URL 의 SchemaDb", e.get("sharedDbUrl"), "jdbc:mysql://localhost:13307/orderdb_TR1shr")
    check("REQ-225c: kafkaBootstrap/rabbitUri/rabbitMgmtUri 기본값",
          (e.get("kafka.default"), e.get("rabbit.default"), e.get("mgmt.default")), ("localhost:19092", "amqp://guest:guest@localhost:5673", "http://localhost:15673"))
    check("REQ-225c: test.kafka.bootstrap/test.broker.url/test.rabbit.mgmt-url 지정값",
          (e.get("kafka.set"), e.get("rabbit.set"), e.get("mgmt.set")), ("k:1", "amqp://u:p@r:1", "http://m:2"))
    g = segs.get("registry", ({}, []))[0]
    check("REQ-226e: registry(String) — test.listener.resources 없으면 기록 없이 반환", g.get("noProp"), "ok")
    check("REQ-226e: registry(String) — test.listener.resources 파일에 append", g.get("withProp"), "+kafka-topic:a.T1|-kafka-topic:a.T1")


def dry_probe_checks(res):
    send = res["send"][1].splitlines()
    check("REQ-219a: send 레코드에 bbtg-tid 헤더 + 사용자 헤더 유지", ("header bbtg-tid=T1" in send, "header x-user=1" in send), (True, True))
    check("REQ-219c: typeHeader 지정 → __TypeId__ 헤더", "header __TypeId__=com.x.Evt" in send, True)
    check("REQ-219c: typeHeader 미지정('-') → __TypeId__ 없음", any(l.startswith("header __TypeId__") for l in res["send0"][1].splitlines()), False)
    check("REQ-219: send dry-run 토픽·키·값", ("topic=orders" in send, "key=k1" in send, 'value={"orderId":"T1-1"}' in send), (True, True, True))
    pub = res["pub"][1].splitlines()
    check("REQ-222c: publish 헤더 bbtg-tid + 사용자 헤더", ("header bbtg-tid=T1" in pub, "header x-user=1" in pub), (True, True))
    check("REQ-222a: publish mandatory=true, contentType=application/json, deliveryMode=2",
          ("mandatory=true" in pub, "contentType=application/json" in pub, "deliveryMode=2" in pub), (True, True, True))
    sub = res["subdef"][1].strip()
    check("REQ-224b: 기본 exchange route subscribe → IllegalStateException('기본 exchange 출력 관측 미지원') (채널 없이)",
          sub.startswith("subscribe=IllegalStateException: 기본 exchange 출력 관측 미지원"), True)


def stress_checks(r, path: Path):
    rc, out, err = r
    lines = _read(path).splitlines()
    check("REQ-226e: RegistryStress 자식 JVM 2개 정상 종료", (rc, "R children=0,0" in out, err[-500:] if rc else ""), (0, True, ""))
    check("REQ-226e: 400줄 · 모든 줄 ^[+-]\\S+$ (손상 0)", (len(lines), [l for l in lines if not re.fullmatch(r"[+-]\S+", l)]), (400, []))
    live = set()
    for l in lines:
        (live.add if l[0] == "+" else live.discard)(l[1:])
    expected = {"x%d_%d_%d" % (j, t, k) for j in range(2) for t in range(8) for k in range(15) if k % 3 == 0}
    check("REQ-226e: 상쇄 잔존 집합 = '-' 없는 '+' 집합 (80개)", (len(live), live == expected), (80, True))


def launcher_checks(res, stats):
    lines = res["l-stats"][1].splitlines()
    if "--- end" not in lines:
        check("ListenerLauncher --dry-run 완주 (Stats)", (res["l-stats"][0], res["l-stats"][2][-1500:]), (0, ""))
    check("REQ-226: destination=<원래>.<tid>, group=<원래>.<tid>", ("destination=page-views.T1" in lines, "group=stats-svc.T1" in lines), (True, True))
    i_create = first_index(lines, "create kafka-topic page-views.T1")
    i_cmd = first_index(lines, "cmd ")
    reserves = [l for l in lines[:max(i_create, 0)] if l.startswith("registry +")]
    check("REQ-226a: 목적지 생성 전에 +kafka-topic·파생 DLT(<dest>.DLT)·+kafka-group 예약",
          (reserves, 0 <= i_create < i_cmd), (["registry +kafka-topic:page-views.T1", "registry +kafka-topic:page-views.T1.DLT", "registry +kafka-group:stats-svc.T1"], True))
    check("REQ-226: Kafka 목적지 생성 파티션 1·RF 1", lines[i_create] if i_create >= 0 else None, "create kafka-topic page-views.T1 partitions=1 rf=1")
    cmd = [l[4:] for l in lines if l.startswith("cmd ")]
    need = ["--spring.main.sources=io.bbtg.override.BbtgOverrideConfig,io.bbtg.override.ListenerIsolationConfig", "--bbtg.invoke.target=none",
            "--bbtg.invoke.exit=false", "--bbtg.listener.target=" + stats["name"], "--bbtg.listener.group-suffix=.T1",
            "--app.kafka.pageview-topic=page-views.T1", "--spring.kafka.consumer.auto-offset-reset=earliest", "--app.outbox.cron=-",
            "--spring.datasource.url=jdbc:mysql://db:3306/orderdb_T1"]
    check("REQ-226c: 조립 인자 (override sources·invoke none·target·group-suffix·목적지·earliest·동거 무력화·extra)", [n for n in need if n not in cmd], [])
    svc = cmd.index("listener-isolated") if "listener-isolated" in cmd else -1
    check("REQ-226: docker compose run -d --name bbtg-<RUN>-<tid> --label bbtg.run=<RUN> -e TZ=UTC … listener-isolated",
          (cmd[:5], "--rm" in cmd, cmd[cmd.index("--name") + 1] if "--name" in cmd else None, "bbtg.run=R1" in cmd, "TZ=UTC" in cmd, svc > 0,
           all(cmd.index(n) > svc for n in need if n in cmd)),
          (["docker", "compose", "-f", "docker/docker-compose.yml", "run"], False, "bbtg-R1-T1", True, True, True, True))
    check("REQ-226d: 기동 뒤 준비 대기 → run record STARTED (순서)",
          (first_index(lines, "await-ready bbtg-R1-T1 allowance=40s") > i_cmd > 0, first_index(lines, "record STARTED") > first_index(lines, "await-ready")), (True, True))
    close1 = section(lines, "--- close", "--- close#2") or []
    order = [first_index(close1, p) for p in ("docker stop -t 10 bbtg-R1-T1", "docker rm -f bbtg-R1-T1", "delete-topic ", "delete-group stats-svc.T1",
                                              "registry -", "record STOPPED")]
    check("REQ-227a: close 순서 stop -t 10 → rm → .<tid> 토픽 삭제 → group 삭제(500ms×20) → 레지스트리 - → record STOPPED",
          (all(x >= 0 for x in order), order == sorted(order), "delete-group stats-svc.T1 retry=500msx20" in close1), (True, True, True))
    check("REQ-227a: 삭제 토픽 = 이름에 .<tid> 포함분만 (원래·원래 DLT 제외)",
          sorted(l[len("delete-topic "):] for l in close1 if l.startswith("delete-topic ")), ["page-views.T1", "page-views.T1.DLT"])
    check("REQ-227a: 레지스트리 해제 = 예약 3줄의 '-'",
          [l for l in close1 if l.startswith("registry -")],
          ["registry -kafka-topic:page-views.T1", "registry -kafka-topic:page-views.T1.DLT", "registry -kafka-group:stats-svc.T1"])
    check("REQ-227b: close() 2회 — 두 번째는 명령 0개", section(lines, "--- close#2", "--- end"), [])
    gl = res["l-groups"][1].splitlines()
    close_g = section(gl, "--- close", "--- close#2") or []
    dg = [l for l in close_g if l.startswith("delete-group ")]
    check("REQ-227a: @RetryableTopic 파생 group(<g>-retry.<tid>, <g>-dlt.<tid>)까지 tid 범위 group 전부 삭제 — 다른 tid·공유 group 제외",
          [l.split()[1] for l in dg], ["stats-svc-dlt.T1", "stats-svc-retry.T1", "stats-svc.T1"])
    i_rm, i_last_topic = first_index(close_g, "docker rm -f"), max([i for i, l in enumerate(close_g) if l.startswith("delete-topic ")] or [-1])
    i_reg = first_index(close_g, "registry -")
    check("REQ-227a: group 삭제는 컨테이너 stop/rm·토픽 삭제 뒤, 레지스트리 '-' 앞 (500ms×20 재시도)",
          (bool(dg) and all(i_rm < close_g.index(l) and i_last_topic < close_g.index(l) < i_reg for l in dg), all(l.endswith("retry=500msx20") for l in dg),
           "registry -kafka-group:stats-svc.T1" in close_g), (True, True, True))
    al = res["l-allow"][1].splitlines()
    check("REQ-226: allowance = max(리터럴 40, test.listener.startup-allowance 90)", "allowance=90" in al, True)
    sh = res["l-shared"][1].splitlines()
    close_sh = section(sh, "--- close", "--- close#2") or []
    deleted = sorted(l[len("delete-topic "):] for l in close_sh if l.startswith("delete-topic "))
    check("REQ-227d: 하드코딩 공유 DLT·회신 목적지(.<tid> 없음)는 예약·삭제 안 함",
          (deleted, [l for l in sh if l.startswith("registry +")], any("shared-dead" in l or "stats-replies" in l for l in close_sh if l.startswith("delete"))),
          (["page-views.T1"], ["registry +kafka-topic:page-views.T1", "registry +kafka-group:stats-svc.T1"], False))
    inv = res["l-inv"][1].splitlines()
    i_ci = first_index(inv, "create rabbit-queue stock.q.T1")
    check("REQ-226a: Rabbit +rabbit-queue 예약이 queueDeclare 보다 먼저", 0 <= first_index(inv, "registry +rabbit-queue:stock.q.T1") < i_ci, True)
    check("REQ-226b: Rabbit queueDeclare(durable, !exclusive, !autoDelete) + batch-map queue_arguments 그대로",
          inv[i_ci] if i_ci >= 0 else None,
          "create rabbit-queue stock.q.T1 vhost=/ durable=true exclusive=false autoDelete=false args={x-dead-letter-exchange=inventory.dlx, x-dead-letter-routing-key=stock.dead}")
    close_inv = section(inv, "--- close", "--- close#2") or []
    check("REQ-227a: Rabbit close — .<tid> 큐만 삭제, group 삭제 없음, 공유 DLQ 미삭제",
          (sorted(l for l in close_inv if l.startswith("delete")), "registry -rabbit-queue:stock.q.T1" in close_inv),
          (["delete-queue stock.q.T1"], True))
    tl = res["l-tally"][1].splitlines()
    tcmd = [l[4:] for l in tl if l.startswith("cmd ")]
    check("REQ-226c: Rabbit(Tally) — 목적지 프로퍼티 치환, Kafka 전용 earliest 인자 없음, group 없음",
          ("--app.rabbit.tally-queue=tally.q.T1" in tcmd, "--spring.kafka.consumer.auto-offset-reset=earliest" in tcmd, "group=-" in tl), (True, False, True))
    pay = res["l-pay"][1].splitlines()
    check("REQ-226: 비외부화 목적지(Payment) → AssertionError, 예약·명령 0개",
          (any(l.startswith("error=AssertionError: 목적지 비외부화") for l in pay), [l for l in pay if l.startswith(("registry", "cmd", "create"))]), (True, []))


def iso_kafka_checks(r, label, only_by_method=False):
    rc, out, err = r
    segs = segments(out)
    if "END" not in segs:
        check("IsolationKafka 완주" + label, (rc, err[-2000:]), (0, ""))
    rv, lines = segs.get("byMethod", ({}, []))
    cs = containers(lines)
    by_group = {c.get("group"): c for c in cs}
    check("REQ-228a: phase = Integer.MAX_VALUE - 1000" + label, rv.get("phase"), str(2**31 - 1 - 1000))
    check("REQ-228b: FQN#method 매칭(L2#on) → 대상만 autoStartup, 비대상 false" + label,
          sorted((c.get("group"), c.get("auto")) for c in cs), [("g1", "false"), ("g2.T1", "true"), ("g3", "false"), ("g3", "false"), ("g4", "false")])
    check("REQ-229a: 대상 group <원래>.<tid> + 리스너 수준 auto.offset.reset=latest → earliest" + label,
          (by_group.get("g2.T1", {}).get("reset"), by_group.get("g1", {}).get("reset")), ("earliest", "-"))
    check("REQ-228a: 비대상 컨테이너는 기동되지 않음 (isRunning=false)" + label, sorted(c.get("running") for c in cs if c.get("group") != "g2.T1"), ["false"] * 4)
    if only_by_method:
        return
    cs = containers(segs.get("byId", ({}, []))[1])
    check("REQ-228b: 리스너 id 매칭(a) → a 만 autoStartup + group g1.T1",
          sorted((c.get("id"), c.get("auto"), c.get("group")) for c in cs if c.get("id") == "a") + [("others", str(sorted(c.get("auto") for c in cs if c.get("id") != "a")))],
          [("a", "true", "g1.T1"), ("others", str(["false"] * 4))])
    cs = containers(segs.get("retryTopics", ({}, []))[1])
    check("REQ-229a: 같은 메서드 컨테이너 2개(재시도 토픽형) 모두 대상 — suffix·earliest",
          sorted((c.get("topics"), c.get("auto"), c.get("group"), c.get("reset")) for c in cs if c.get("group", "").startswith("g3")),
          [("t3", "true", "g3.T1", "earliest"), ("t3-retry", "true", "g3.T1", "earliest")])
    cs = [c for c in containers(segs.get("realRetryable", ({}, []))[1]) if c.get("group", "").startswith("g5")]
    check("REQ-229a: 실제 @RetryableTopic — 주·재시도·DLT 컨테이너 모두 대상(autoStartup, earliest), group 은 spring-kafka 파생형 + .<tid>",
          sorted((c.get("group"), c.get("auto"), c.get("reset")) for c in cs),
          [("g5-dlt.T1", "true", "earliest"), ("g5-retry-0.T1", "true", "earliest"), ("g5-retry-1.T1", "true", "earliest"), ("g5.T1", "true", "earliest")])
    check("REQ-227a: 하네스가 만든 파생 group 이 모두 close 의 tid 범위 규칙에 걸림 (누수 없음)",
          [c.get("group") for c in cs if not TID_SCOPED.search(c.get("group", ""))], [])
    check("REQ-228a: @RetryableTopic 대상 시나리오에서도 비대상 컨테이너는 autoStartup=false",
          sorted(c.get("auto") for c in containers(segs.get("realRetryable", ({}, []))[1]) if not c.get("group", "").startswith("g5")), ["false"] * 5)
    cs = containers(segs.get("filtering", ({}, []))[1])
    check("REQ-228b: FilteringMessageListenerAdapter(delegate) 로 감싼 리스너도 FQN#method 매칭",
          [(c.get("group"), c.get("auto"), c.get("listener")) for c in cs if c.get("group", "").startswith("g4")], [("g4.T1", "true", "FilteringMessageListenerAdapter")])
    rv, lines = segs.get("notFound", ({}, []))
    nf = [l for l in lines if l.startswith("BBTG_LISTENER_READY")]
    check("REQ-229c: 대상 미매칭 → notfound-ms 뒤 result=ERROR exception=ListenerNotFound candidates=… + EXIT_HOOK(3)",
          (rv.get("exit"), bool(nf) and nf[0].startswith("BBTG_LISTENER_READY target=nope result=ERROR exception=ListenerNotFound candidates=["),
           bool(nf) and "a(bbtg.selftest.L1#on)" in nf[0] and "bbtg.selftest.L2#on" in nf[0]), ("3", True, True))
    check("REQ-229c: 미매칭이면 모든 컨테이너 autoStartup=false", sorted(c.get("auto") for c in containers(lines)), ["false"] * 5)


def iso_rabbit_checks(r, label, only_by_method=False):
    rc, out, err = r
    segs = segments(out)
    if "END" not in segs:
        check("IsolationRabbit 완주" + label, (rc, err[-2000:]), (0, ""))
    cs = containers(segs.get("byMethod", ({}, []))[1])
    check("REQ-228b: Rabbit FQN#method 매칭(R2#on) → 대상만 autoStartup" + label,
          sorted((c.get("queues"), c.get("auto")) for c in cs), [("q1", "false"), ("q2", "true")])
    if only_by_method:
        return
    cs = containers(segs.get("byId", ({}, []))[1])
    check("REQ-228b: Rabbit 리스너 id 매칭(ra)", sorted((c.get("queues"), c.get("auto")) for c in cs), [("q1", "true"), ("q2", "false")])


# ─── 4d Task 10: listener 템플릿 + override Java 8 (REQ-601a), 2행 표식 (REQ-601b) ───
import struct as _struct  # noqa: E402
sys.path.insert(0, str(_ROOT / "skills"))
from common_lib import java_level as _jl  # noqa: E402
from common_lib import run_resources as _rr  # noqa: E402
from common_lib.selftest_support.closures import BOOT3_CLOSURE, m2_paths  # noqa: E402

CHECK_601A = "REQ-601a: listener templates (+override) javac --release 8 (0 errors, class major 52)"
CHECK_601B = "REQ-601b: copy-and-substitute keeps marker — listener family"


def _class_majors(root):
    out = {}
    for f in sorted(Path(root).rglob("*.class")):
        with open(f, "rb") as fh:
            out[f.relative_to(root).as_posix()] = _struct.unpack(">I", fh.read(8)[4:])[0]
    return out


def _closure_cp(m2=None):
    """Task 0 boot3 폐포 → ~/.m2 jar classpath. 없는 jar 가 있으면 (None, 사유) — FAIL 이 아니라 SKIP (Task 9 fix 1 규칙)."""
    jars = m2_paths(BOOT3_CLOSURE) if m2 is None else m2_paths(BOOT3_CLOSURE, Path(m2))
    missing = [j.name for j in jars if not j.exists()]
    if missing:
        return None, "SKIP: run Task 0 fetch-deps.sh (boot3 폐포 jar 없음: %s)" % ", ".join(missing[:5])
    return os.pathsep.join(str(j) for j in jars), ""


def closure_checks(m2=None, check_fn=None, skip_fn=None, tag=""):
    """부록 A.1 매니페스트 전부(1·2차 + J8·J8Http + listener 4종) + ListenerIsolationConfig 를 boot3 폐포(kafka-clients·amqp-client·
    spring-context 포함)만으로 javac --release 8 (+ java_level.javac_common_flags) 컴파일 → 오류 0, 모든 class major 52."""
    check_fn = check_fn or check
    skip_fn = skip_fn or skip
    cp, why = _closure_cp(m2)
    if cp is None:
        skip_fn(CHECK_601A, why)
        return
    src = _WORK / ("closure-src" + tag)
    dest = _WORK / ("closure-classes" + tag)
    src.mkdir(parents=True, exist_ok=True)
    dest.mkdir(parents=True, exist_ok=True)
    files = []
    for skill, n in MANIFEST:
        text = _read(_ROOT / "skills" / skill / ("java_templates" if skill == "common_lib" else "templates") / (n + ".java"))
        (src / (n + ".java")).write_text(text.replace("${PACKAGE}", PKG), encoding="utf-8")
        files.append(src / (n + ".java"))
    files.append(OVERRIDE)
    cmd = [JAVAC, "--release", "8", "-encoding", "UTF-8"] + _jl.javac_common_flags(_javac_major(JAVAC), 8) + ["-cp", cp, "-d", str(dest)]
    r = subprocess.run(cmd + [str(f) for f in files], capture_output=True, text=True, timeout=300)
    majors = _class_majors(dest)
    tops = sorted({k.split("$")[0].split("/")[-1].replace(".class", "") for k in majors})
    errors = [l for l in (r.stderr or "").splitlines() if ": error:" in l][:20]
    check_fn(CHECK_601A, (r.returncode, errors, tops, sorted(set(majors.values()))),
             (0, [], sorted([n for _s, n in MANIFEST] + ["ListenerIsolationConfig"]), [52]))
    if not tag:
        print("  boot3 closure: %d class files, majors=%s" % (len(majors), sorted(set(majors.values()))))


def closure_skip_selftest():
    """selftest-of-selftest: 폐포 jar 가 없으면 REQ-601a 는 FAIL 이 아니라 SKIP (사유 = Task 0 fetch-deps 안내)."""
    empty = Path(tempfile.mkdtemp(prefix="bbtg-glt-empty-m2-"))
    try:
        res, sk = [], []
        closure_checks(m2=empty, check_fn=lambda n, a, e: res.append((n, a == e)), skip_fn=lambda n, w: sk.append((n, w)), tag="-empty")
        check("REQ-601a: missing boot3 closure jars → listener Java 8 compile check SKIP (not FAIL)",
              (res, [n for n, _ in sk], all(w.startswith("SKIP: run Task 0 fetch-deps.sh") for _n, w in sk)), ([], [CHECK_601A], True))
    finally:
        shutil.rmtree(empty, ignore_errors=True)


def marker_checks():
    """REQ-601b (R-7): SKILL.md 절차대로 1행 package ${PACKAGE}; 만 치환해 복사한 listener 가족 사본(+ J8·J8Http, override 는 1행 고정) —
    2행이 SUPPORT_VERSION_LINE, 모든 사본에 "bbtg" 문구(표식 줄 밖), stale_support_classes == []. Java 불필요."""
    proj = Path(tempfile.mkdtemp(prefix="bbtg-glt-marker-"))
    try:
        pkg_dir = proj / "src/test/java/com/x"
        ovr_dir = proj / "src/test/java/io/bbtg/override"
        pkg_dir.mkdir(parents=True)
        ovr_dir.mkdir(parents=True)
        common = _ROOT / "skills/common_lib/java_templates"
        fam = [(TEMPLATES / (n + ".java"), "package ${PACKAGE};", "package com.x;", pkg_dir) for n in NEW_TEMPLATES]
        fam += [(common / (n + ".java"), "package ${PACKAGE};", "package com.x;", pkg_dir) for n in ("J8", "J8Http")]
        fam += [(OVERRIDE, "package io.bbtg.override;", "package io.bbtg.override;", ovr_dir)]
        line2, bad_line1, bbtg_less = {}, [], []
        for f, line1, sub, out_dir in fam:
            ls = _read(f).split("\n")
            if ls[0] != line1:
                bad_line1.append(f.stem)
            ls[0] = sub
            (out_dir / f.name).write_text("\n".join(ls), encoding="utf-8")
            line2[f.stem] = ls[1] if len(ls) > 1 else ""
            if "bbtg" not in "\n".join(l for l in ls if l.strip() != _rr.SUPPORT_VERSION_LINE).lower():
                bbtg_less.append(f.stem)
        check(CHECK_601B, (bad_line1, sorted(n for n, l in line2.items() if l != _rr.SUPPORT_VERSION_LINE), sorted(bbtg_less), _rr.stale_support_classes(proj)),
              ([], [], [], []))
    finally:
        shutil.rmtree(proj, ignore_errors=True)


def main():
    try:
        static_checks()
        marker_checks()
        if JAVAC and JAVA and _javac_major(JAVAC) >= 17:
            closure_checks()
            closure_skip_selftest()
        else:
            skip(CHECK_601A, "JDK 17+ javac 없음 (JAVA_HOME 을 JDK 17+ 로 지정)")
        why = ""
        if not (JAVAC and JAVA):
            why = "JDK 없음"
        elif _javac_major(JAVAC) < 17:
            why = "javac %d < 17 (JAVA_HOME 을 JDK 17+ 로 지정)" % _javac_major(JAVAC)
        deps = {}
        if not why:
            for key, groups in (("probe", ("probes",)), ("both", ("spring", "kafka", "rabbit")), ("k", ("spring", "kafka")),
                                ("r", ("spring", "rabbit")), ("spring", ("spring",))):
                jars, reason = fetch_deps.resolve(*groups)
                if jars is None:
                    why = reason
                    break
                deps[key] = jars
        if why:
            skip("REQ-219~229 (JVM: 컴파일·dry-run·순수 함수·최소 Spring 컨텍스트)", why)
        else:
            jvm_checks(deps["probe"], deps["both"], deps["k"], deps["r"], deps["spring"])
    finally:
        shutil.rmtree(_WORK, ignore_errors=True)
    ok = sum(1 for r in _results if r[1])
    total = len(_results)
    for name, passed, actual, expected in _results:
        if not passed:
            print("  ❌ %s\n     actual:   %r\n     expected: %r" % (name, actual, expected))
    for name, reason in _skips:
        print("  ⏭  SKIP %s — %s" % (name, reason))
    print("generate-listener-tests selftest: %d/%d passed, %d skipped" % (ok, total, len(_skips)))
    return 0 if ok == total else 1


if __name__ == "__main__":
    sys.exit(main())
