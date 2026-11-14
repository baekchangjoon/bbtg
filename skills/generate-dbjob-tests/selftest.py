#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""generate-dbjob-tests JVM 셀프테스트 — DbJobEnv·JavaSerial(+ 1·2차 지원 클래스, 어댑터 2종, 가짜 FakeAdapter)를 실제로 컴파일·실행한다.

DB·Docker 없이 돈다: DbJobEnv main 의 dry-run·순수 함수 진입점과, 가짜 Store/Ops/시계로 트리거 단계 해석기 전체를 도는
`--simulate`(SQL 키·docker 동작·run record 순서를 trace 로 출력)를 쓴다. batch-map 은 커밋된 사본(selftest_support/fake_batch_map,
`inspect-batch --dbjob` 산출물 + 가짜 변형)을 읽는다(C16). REQ-369d 는 fixture classpath(mvn)로 dbjob-valid 발췌 3종을 컴파일한다.
필요: JDK 17+ (javac/java). 없으면 Java 케이스를 SKIP 으로 표시한다(완료 판정에서는 SKIP 금지 — REQ-395).

실행: python3 skills/generate-dbjob-tests/selftest.py
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

_SKILL = Path(__file__).resolve().parent
_REPO = _SKILL.parent.parent
TEMPLATES = _SKILL / "templates"
SUPPORT = _SKILL / "selftest_support"
_BM = SUPPORT / "fake_batch_map"
PKG = "p"
# 같은 패키지로 복사되는 지원 클래스 (plan 부록 A.1) — WireMockStubs 는 junit 의존이라 기본 컴파일에서 빼고 REQ-369d(fixture classpath)에서 넣는다
SUPPORT_CLASSES = (("generate-batch-tests", "BatchLauncher"), ("generate-batch-tests", "Db"),
                   ("common_lib", "SchemaDb"), ("common_lib", "TestSchema"), ("common_lib", "J8"),   # 4d: BatchLauncher 가 J8 헬퍼를 쓴다
                   ("generate-scheduled-tests", "MiniJson"), ("generate-scheduled-tests", "CronEval"),
                   ("generate-scheduled-tests", "InvokeLauncher"))
DBJOB_CLASSES = ("DbJobEnv", "DbJobAdapter", "JobRunr9Adapter", "DbScheduler16Adapter", "JavaSerial")
TID = "T0000000000010001"

_results, _skips = [], []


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
        return int(re.search(r"(\d+)", (p.stdout or "") + (p.stderr or "")).group(1))
    except (OSError, ValueError, AttributeError):
        return 0


JAVAC, JAVA = _find_jdk_tool("javac"), _find_jdk_tool("java")
_JDK17 = bool(JAVAC and JAVA) and _javac_major(JAVAC) >= 17
_WORK = Path(tempfile.mkdtemp(prefix="bbtg-gdt-selftest-"))
_CLASSES = _WORK / "classes"
_RUNS = _WORK / "runs"


def _sources(dest: Path, pkg: str, with_wiremock=False, with_fake=True):
    """${PACKAGE} → pkg 로 치환한 소스를 dest 에 쓰고 경로 목록을 돌려준다."""
    dest.mkdir(parents=True, exist_ok=True)
    files = []
    pairs = [(_REPO / "skills" / d / ("java_templates" if d == "common_lib" else "templates") / (n + ".java")) for d, n in SUPPORT_CLASSES]
    if with_wiremock:
        pairs.append(_REPO / "skills/generate-scheduled-tests/templates/WireMockStubs.java")
        pairs.append(_REPO / "skills/common_lib/java_templates/J8Http.java")                 # 4d Task 9: WireMockStubs 가 J8Http 로 보낸다
    pairs += [TEMPLATES / (n + ".java") for n in DBJOB_CLASSES]
    if with_fake:
        pairs.append(SUPPORT / "FakeAdapter.java")
    for src in pairs:
        out = dest / src.name
        out.write_text(src.read_text(encoding="utf-8").replace("${PACKAGE}", pkg), encoding="utf-8")
        files.append(str(out))
    return files


def _compile():
    files = _sources(_WORK / "src", PKG)
    return subprocess.run([JAVAC, "--release", "17", "-encoding", "UTF-8", "-d", str(_CLASSES)] + files, capture_output=True, text=True, timeout=300)


def _java(args, props=(), timeout=60):
    e = dict(os.environ)
    e.pop("JAVA_TOOL_OPTIONS", None)
    cmd = [JAVA, "-XX:TieredStopAtLevel=1", "-Xshare:auto", "-Dfile.encoding=UTF-8", "-Dstdout.encoding=UTF-8", "-Dstderr.encoding=UTF-8",
           "-Dtest.batch.run-dir=" + str(_RUNS), "-cp", str(_CLASSES)] + list(props) + [PKG + ".DbJobEnv"] + [str(a) for a in args]
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=e)


def _env(*args):
    """stdout (exit 0 단언 — 아니면 stdout+stderr 를 돌려 check 가 실패를 보이게 한다)."""
    r = _java(args)
    return r.stdout if r.returncode == 0 else "EXIT %d\n%s%s" % (r.returncode, r.stdout, r.stderr)


def _env_err(*args):
    """stderr (exit ≠ 0 단언)."""
    r = _java(args)
    return r.stderr if r.returncode != 0 else "EXIT 0 (기대: 실패)\n" + r.stdout


def _plan(bm):
    return [l.split("=", 1)[1] for l in _env("--dry-run", bm).splitlines() if l.startswith("trigger_step=")]


def _kv(text, key):
    return [l.split("=", 1)[1] for l in text.splitlines() if l.startswith(key + "=")]


def _sim(bm, scenario):
    """--simulate: (rc, trace 줄 목록, stderr)."""
    f = _WORK / ("scn-%d.json" % len(_results))
    f.write_text(json.dumps(scenario, ensure_ascii=False), encoding="utf-8")
    r = _java(["--simulate", bm, f])
    return r.returncode, r.stdout.splitlines(), r.stderr


def _sqls(trace):
    return [l[4:] for l in trace if l.startswith("sql=")]


def _records(trace):
    return [l[7:] for l in trace if l.startswith("record=")]


def _dockers(trace):
    return [l[7:] for l in trace if l.startswith("docker=")]


def _ts(s):
    """ISO-8601(Instant.toString) → datetime. 소수부 자릿수가 달라도 비교되게 6자리로 맞춘다(Python 3.9)."""
    from datetime import datetime
    if not s:
        return None
    s = re.sub(r"\.(\d+)", lambda m: "." + (m.group(1) + "000000")[:6], s.replace("Z", "+00:00"))
    return datetime.fromisoformat(s)


def _bm(name):
    return json.loads((_BM / (name + ".json")).read_text(encoding="utf-8"))


# spec §2.3·REQ-338c: dbjob 주입 argv (InvokeLauncher.Spec 순서 — 서비스, sources, commonArgs, targetArgs)
_MAIL = _bm("dbscheduler-send-mail")
_EXPECTED_INJECT_ARGV = (["docker", "compose", "-f", "docker/docker-compose.yml", "run", "--rm", "--name", "bbtg-local-" + TID,
                          "--label", "bbtg.run=local", "-e", "TZ=UTC", "-e", "JAVA_TOOL_OPTIONS=", "dbjob-isolated",
                          "--spring.main.sources=io.bbtg.override.BbtgOverrideConfig,io.bbtg.override.DbJobInvokeRunner",
                          "--spring.datasource.url=jdbc:mysql://db:3306/dbjobdb_" + TID]
                         + _MAIL["trigger"]["overrides"]
                         + ["--bbtg.invoke.mode=block-only", "--bbtg.dbjob.task=send-mail", "--bbtg.dbjob.instance=" + TID + "-1",
                            "--bbtg.dbjob.data-b64=" + base64.b64encode(b'{"mailId":"m1"}').decode(), "--bbtg.dbjob.timeout-ms=60000",
                            "--bbtg.dbjob.far-future=" + _MAIL["meta"]["far_future"]])


def _inject_argv(bm):
    return _env("--dry-run-invoke", bm).splitlines()


def _expected_start_argv(bm_name, extra):
    d = _bm(bm_name)
    return (["docker", "compose", "-f", "docker/docker-compose.yml", "run", "-d", "--name", "bbtg-local-" + TID, "--label", "bbtg.run=local",
             "-e", "TZ=UTC", "-e", "JAVA_TOOL_OPTIONS=", "dbjob", "--spring.datasource.url=jdbc:mysql://db:3306/dbjobdb_" + TID]
            + d["trigger"]["overrides"] + list(extra))


# ─── 가짜 응답 시나리오 (--simulate) ────────────────────────────────────────────

_JR_NAMES = ["settle-daily", "chain-kickoff", "heartbeat", "weekly-report", "purge-expired"]
_NOW = "2026-10-19T10:00:00Z"


def _jr(**over):
    s = {"mode": "instance", "now": _NOW, "allowance_s": 40, "timeout_s": 30, "close_twice": True,
         "q": {"recurringRows": [[{"rid": n} for n in _JR_NAMES]], "unparkedCount": [[{"c": 1}], [{"c": 0}], [{"c": 0}]],
               "targetRow": [[{"id": "r1", "scheduledAt": "2027-01-01T00:00:00Z"}]],
               "completionProbe": [[{"state": "PROCESSING", "failed_once": 0}], [{"state": "SUCCEEDED", "failed_once": 0}]],
               "JobRunr9Adapter.nonTargetActivity": [[{"id": "j0", "recurringJobId": "heartbeat", "state": "SUCCEEDED"}]],
               "nonTargetActivity": [[]]},
         "u": {"park": [1], "nudge": [1]}}
    for k, v in over.items():
        if k in ("q", "u"):
            s[k].update(v)
        else:
            s[k] = v
    return s


_DS_ROW0 = {"picked": 0, "last_success": "2026-10-18 04:00:00", "last_failure": None, "consecutive_failures": 0}
_DS_ROW1 = dict(_DS_ROW0, last_success="2026-10-19 10:00:01")


def _ds(**over):
    s = {"mode": "instance", "now": _NOW, "allowance_s": 40, "timeout_s": 30,
         "q": {"recurringRows": [[{"task_name": "purge-expired"}, {"task_name": "partner-sync"}]], "unparkedCount": [[{"c": 0}]],
               "targetRow": [[_DS_ROW0]], "completionProbe": [[dict(_DS_ROW0, picked=1)], [_DS_ROW1]],
               "nonTargetActivity": [[{"task_name": "partner-sync", "last_success": None, "last_failure": None}]]},
         "u": {"park": [0], "nudge": [1], "parkTarget": [1]}}
    for k, v in over.items():
        if k in ("q", "u"):
            s[k].update(v)
        else:
            s[k] = v
    return s


def _shared(**over):
    s = {"mode": "shared-insert", "now": _NOW, "timeout_s": 30, "instance": "T0000000000020001-1", "data_text": "T0000000000020001-u1",
         "q": {"completionProbe": [[{"picked": 1, "consecutive_failures": 0}], []]}, "u": {"insertOneTime": [1], "cleanupOneTime": [1]}}
    for k, v in over.items():
        if k in ("q", "u"):
            s[k].update(v)
        else:
            s[k] = v
    return s


def _last_index(seq, item):
    return max(i for i, x in enumerate(seq) if x == item) if item in seq else -1


def jvm_checks():
    first_lines = {n: (TEMPLATES / (n + ".java")).read_text(encoding="utf-8").split("\n", 1)[0] for n in ("DbJobEnv", "JavaSerial")}
    check("템플릿 1행 package ${PACKAGE};", first_lines, {"DbJobEnv": "package ${PACKAGE};", "JavaSerial": "package ${PACKAGE};"})
    r = _compile()
    check("컴파일: 1·2차 지원 클래스 + DbJobEnv·JavaSerial·어댑터 2종·FakeAdapter (javac --release 17)",
          (r.returncode, r.stderr[-1500:] if r.returncode else ""), (0, ""))
    if r.returncode != 0:
        print("  ❌ 컴파일 실패 — 이후 Java 케이스 중단\n" + r.stderr)
        return

    # ── REQ-329 디스패치·단계 해석 ──
    check("REQ-329a: 어댑터 디스패치", _env("--dry-run", _BM / "dbscheduler-notify-user.json").splitlines()[0], "adapter=DbScheduler16Adapter")
    check("REQ-329a: 없는 어댑터", "어댑터 클래스 없음" in _env_err("--dry-run", _BM / "bad-adapter.json"), True)
    check("REQ-329b: jobrunr 단계", _plan(_BM / "jobrunr-settle-daily.json"), ["await_row", "guard_original", "nudge"])
    check("REQ-329b: dbscheduler nudge 단계", _plan(_BM / "dbscheduler-purge-expired.json"), ["nudge", "repark_after"])
    check("REQ-329b: dbscheduler startup 단계(FixedDelay 즉시 발화 — trigger.schedule.effective)", _plan(_BM / "dbscheduler-partner-sync.json"),
          ["startup_wait", "repark_after"])
    check("REQ-329b: one-time 단계", _plan(_BM / "dbscheduler-notify-user.json"), ["insert"])
    check("REQ-329c: json(literal) UTF-8 바이트", _env("--json", '{"a":"한글"}').strip(), '{"a":"한글"}'.encode("utf-8").hex())
    check("REQ-305d: FakeAdapter 디스패치", _env("--dry-run", _BM / "fake-f1.json").splitlines()[0], "adapter=FakeAdapter")
    fake_out = _env("--dry-run", _BM / "fake-f1.json")
    check("REQ-305d: 가짜 어댑터 SQL 로 트리거·대기·주차 계획(fake_runs) + 실 라이브러리 문자열 0건",
          ("fake_runs" in "".join(_kv(fake_out, "sql.park")), _plan(_BM / "fake-f1.json"),
           [t for t in ("jobrunr", "scheduled_tasks", "db-scheduler.") if t in fake_out]),
          (True, ["await_row", "guard_original", "nudge"], []))
    rc, trace, err = _sim(_BM / "fake-f1.json", _jr(q={"recurringRows": [[{"run_name": "f1"}, {"run_name": "f2"}]],
                                                         "targetRow": [[{"run_instance": "i1", "run_at": "x"}]],
                                                         "completionProbe": [[{"state": "DONE"}]]}))
    check("REQ-305d: FakeAdapter 로 인스턴스 수명 전체(simulate) 수정 없이 동작",
          (rc, trace[-1:] if trace else [], [t for t in ("jobrunr", "scheduled_tasks", "db-scheduler.") if t in "\n".join(trace) + err]),
          (0, ["result=DONE_OK"], []))

    # ── REQ-330 JobRunr 트리거 ──
    dr = _env("--dry-run", _BM / "jobrunr-settle-daily.json", "40")
    check("REQ-330a: await_row 시한 = max(allowance, startup-allowance) + 2×poll(5) + 10s", _kv(dr, "ready_deadline_s"), ["60"])
    dr_big = _java(["--dry-run", _BM / "jobrunr-settle-daily.json", "40"], props=["-Dtest.dbjob.startup-allowance=90"]).stdout
    check("REQ-330a: startup-allowance 가 크면 그 값(90 + 10 + 10)", _kv(dr_big, "ready_deadline_s"), ["110"])
    rc, trace, err = _sim(_BM / "jobrunr-settle-daily.json", _jr(q={"targetRow": [[]]}))
    check("REQ-330a: SCHEDULED 행 미생성 메시지(어댑터 hints·required_tables 행 수) + TIMEOUT 기록",
          (rc, "JobRunr SCHEDULED 행 미생성: id=settle-daily" in err, "jobrunr.background-job-server.enabled" in err,
           "jobrunr_backgroundjobservers=" in err, _records(trace)), (1, True, True, True, ["STARTED", "TIMEOUT"]))
    check("REQ-330b: nudge SQL 은 version 을 바꾸지 않는다",
          "version" in _env("--dump-template", "JobRunr9Adapter", "nudge", "--bm", _BM / "jobrunr-settle-daily.json"), False)
    rc, trace, err = _sim(_BM / "jobrunr-settle-daily.json", _jr(u={"nudge": [0]}))
    check("REQ-330c: 갱신 0행 → 1초 간격 최대 5회 재시도(총 6회) 후 'nudge 0행'", (rc, _sqls(trace).count("nudge"), "nudge 0행" in err), (1, 6, True))
    rc, trace, err = _sim(_BM / "jobrunr-settle-daily.json", _jr(u={"nudge": [0, 0, 1]}))
    check("REQ-330c: 0행 2회 뒤 1행이면 진행(targetRow 부터 다시)", (rc, _sqls(trace).count("nudge"), _sqls(trace).count("targetRow") >= 3, trace[-1]),
          (0, 3, True, "result=DONE_OK"))

    # ── REQ-331 JobRunr 완료 해석 ──
    for row, base, want in [({"state": "SUCCEEDED"}, {}, "DONE_OK"), ({"state": "FAILED"}, {}, "DONE_ERR"),
                            ({"state": "SCHEDULED", "failed_once": 1}, {}, "DONE_ERR"), ({"state": "SCHEDULED", "failed_once": 0}, {}, "PENDING"),
                            ({"state": "ENQUEUED"}, {}, "PENDING"),
                            ({"state": "PROCESSING"}, {}, "PENDING"), ({"state": "DELETED"}, {}, "GONE"), ({}, {}, "GONE")]:
        check("REQ-331: jobrunr %s" % row, _env("--interpret", "JobRunr9Adapter", json.dumps(row), json.dumps(base)).strip(), want)
    rc, trace, err = _sim(_BM / "jobrunr-settle-daily.json", _jr(q={"completionProbe": [[{"state": "DELETED", "failed_once": 0}]]}))
    check("REQ-331e: GONE → awaitCompletion '잡 행 소실'", (rc, "잡 행 소실: jobrunr:settle-daily" in err), (1, True))
    rc, trace, err = _sim(_BM / "jobrunr-settle-daily.json", _jr(q={"completionProbe": [[{"state": "SCHEDULED", "failed_once": 1}]]}))
    check("REQ-331c: 재시도 대기(SCHEDULED+failed_once) → failed()", (rc, trace[-1:]), (0, ["result=DONE_ERR"]))

    # ── REQ-332 db-scheduler recurring ──
    for row, base, want in [({"picked": 0, "last_success": "t1"}, {"last_success": None}, "DONE_OK"),
                            ({"picked": 0, "last_failure": "t2"}, {"last_failure": None}, "DONE_ERR"),
                            ({"picked": 1, "last_success": None}, {"last_success": None}, "PENDING")]:
        check("REQ-332c: dbscheduler recurring %s" % row, _env("--interpret", "DbScheduler16Adapter", json.dumps(row), json.dumps(base)).strip(), want)
    rc, trace, err = _sim(_BM / "dbscheduler-purge-expired.json", _ds(u={"nudge": [0, 0, 1]}))
    base_lines = [l for l in trace if l.startswith("baseline=")]
    check("REQ-332a: 트리거 직전 targetRow 를 기준선으로 저장", [json.loads(l.split("=", 1)[1]) for l in base_lines][-1:], [_DS_ROW0])
    check("REQ-332b: 갱신 0행(picked) → 1초 × 최대 5회 재시도 — 3번째에 진행", (rc, _sqls(trace).count("nudge"), trace[-1]), (0, 3, "result=DONE_OK"))
    rc, trace, err = _sim(_BM / "dbscheduler-partner-sync.json",
                          _ds(q={"recurringRows": [[{"task_name": "partner-sync"}, {"task_name": "purge-expired"}]],
                                 "completionProbe": [[dict(_DS_ROW0, picked=1, last_success=None)], [dict(_DS_ROW1)]]}))
    check("REQ-332d: startup 모드 — nudge 없음, 기준선 NULL, last_success 값 → DONE_OK",
          (rc, "nudge" in _sqls(trace), [l for l in trace if l.startswith("baseline=")], trace[-1]), (0, False, ["baseline=null"], "result=DONE_OK"))

    # ── REQ-333 one-time ──
    ins = _env("--dump-template", "DbScheduler16Adapter", "insertOneTime", "--bm", _BM / "dbscheduler-notify-user.json")
    check("REQ-333a: insertOneTime — far_past·picked FALSE·version 1·consecutive_failures 0, priority 없음",
          ("TIMESTAMP '2000-01-01 00:00:00', FALSE, 1, 0)" in ins, "consecutive_failures" in ins, "priority" in ins), (True, True, False))
    insp = _env("--dump-template", "DbScheduler16Adapter", "insertOneTime", "--bm", _BM / "dbscheduler-priority-flag.json")
    check("REQ-333b: column_flags.priority_not_null → priority 포함 변형", ("priority" in insp, "FALSE, 1, 0, 0)" in insp), (True, True))
    check("REQ-333c: one-time 행 없음 = DONE_OK", _env("--interpret-onetime", "DbScheduler16Adapter", "{}").strip(), "DONE_OK")
    check("REQ-333c: one-time consecutive_failures ≥ 1 = DONE_ERR",
          _env("--interpret-onetime", "DbScheduler16Adapter", json.dumps({"picked": 0, "consecutive_failures": 1})).strip(), "DONE_ERR")
    check("REQ-333c: one-time picked=1 = PENDING (PostgreSQL t 포함)",
          [_env("--interpret-onetime", "DbScheduler16Adapter", json.dumps({"picked": v, "consecutive_failures": 0})).strip() for v in (1, "t")],
          ["PENDING", "PENDING"])
    rc, trace, err = _sim(_BM / "dbscheduler-notify-user.json", _shared(cleanup=True))
    cl = _env("--dump-template", "DbScheduler16Adapter", "cleanupOneTime", "--bm", _BM / "dbscheduler-notify-user.json")
    check("REQ-333d: cleanup 은 picked = FALSE 인 그 행만 지운다(one-time 핸들)",
          (rc, _sqls(trace).count("cleanupOneTime"), "picked = FALSE" in cl, "task_instance = ?" in cl), (0, 1, True, True))
    rc, trace, err = _sim(_BM / "dbscheduler-purge-expired.json", _ds(mode="shared-nudge", cleanup=True))
    check("REQ-333d: recurring 핸들의 cleanup 은 no-op", (rc, "cleanupOneTime" in _sqls(trace)), (0, False))
    rc, trace, err = _sim(_BM / "dbscheduler-notify-user.json", _shared(q={"completionProbe": [[{"picked": 0, "consecutive_failures": 1}]]}))
    check("REQ-333c: 공유 one-time 실패 → failed()", (rc, trace[-1:]), (0, ["result=DONE_ERR"]))

    # ── REQ-334 주차 ──
    check("REQ-334a: keep 0 → park·unparkedCount 에 NOT IN 없음(Java)",
          ["NOT IN" in _env("--dump-template", a, k) for a in ("JobRunr9Adapter", "DbScheduler16Adapter") for k in ("park", "unparkedCount")], [False] * 4)
    check("REQ-334a: keep 2 → NOT IN (?,?)", "NOT IN (?,?)" in _env("--dump-template", "DbScheduler16Adapter", "park", "--keep", "a,b"), True)
    check("REQ-334b: Java unparkedCount far_future 제외", "<> TIMESTAMP '2099-01-01 00:00:00'" in _env("--dump-template", "DbScheduler16Adapter", "unparkedCount"), True)
    check("REQ-334c: park 수렴 [1,0,1,0,0] → 5", _env("--park-seq", "1", "0", "1", "0", "0").strip(), "executed=5")
    check("REQ-334c2: SQL 오류 [0,E,0,0] → 4", _env("--park-seq", "0", "E", "0", "0").strip(), "executed=4")
    check("REQ-334d: 시한 초과 park:<n>", "미충족=park:1" in _env_err("--park-seq-deadline", "1", "1", "1"), True)

    # ── REQ-336 인스턴스 수명 ──
    check("REQ-336a: startInstance 명령(compose run -d … dbjob --spring.datasource.url=<컨테이너 URL> <overrides> <extraArgs>)",
          _env("--dry-run-start", _BM / "dbscheduler-purge-expired.json", TID, "jdbc:mysql://db:3306/dbjobdb_" + TID, "--x.y=1").splitlines(),
          _expected_start_argv("dbscheduler-purge-expired", ["--x.y=1"]))
    over = _env("--dry-run-start", _BM / "dbscheduler-purge-expired.json", TID, "u", "--db-scheduler.polling-interval=5s").splitlines()
    check("REQ-336a: extraArgs 의 같은 옵션 키는 테스트 값이 이긴다", [a for a in over if a.startswith("--db-scheduler.polling-interval=")],
          ["--db-scheduler.polling-interval=5s"])
    rc, trace, err = _sim(_BM / "jobrunr-settle-daily.json", _jr(q={"JobRunr9Adapter.unparkedCount": [[{"c": 1}]], "unparkedCount": [[{"c": 0}]]}))
    check("REQ-336b: 주차 미수렴(대상 lib 1행 + 동거 lib 0행 = 합계 1) → '인스턴스 미준비: 미충족=park:1 allowance=40s' + stop·rm + TIMEOUT",
          (rc, "인스턴스 미준비: 미충족=park:1 allowance=40s" in err, _dockers(trace), _records(trace)),
          (1, True, ["run", "stop", "logs", "rm"], ["STARTED", "TIMEOUT"]))
    check("REQ-336b: 주차는 동거 다른 lib 단위(같은 디렉터리 batch-map 의 어댑터)까지 실행",
          sorted(set(l for l in _env("--dry-run", _BM / "jobrunr-settle-daily.json").splitlines() if l.startswith("park_unit="))),
          ['park_unit=DbScheduler16Adapter keep=[] expect=["purge-expired"]',
           'park_unit=JobRunr9Adapter keep=["settle-daily"] expect=["settle-daily","chain-kickoff","heartbeat","weekly-report"]'])
    rc, trace, err = _sim(_BM / "jobrunr-settle-daily.json", _jr(state=["exited/1"]))
    check("REQ-336b: 컨테이너 종료 → 미충족=container + EXITED 기록", (rc, "미충족=container(exited/1)" in err, _records(trace)),
          (1, True, ["STARTED", "EXITED"]))
    rc, trace, err = _sim(_BM / "jobrunr-settle-daily.json", _jr(missing_tables=["jobrunr_backgroundjobservers"]))
    check("REQ-336b: required_tables 미존재 → 미충족=tables:<t>", (rc, "미충족=tables:jobrunr_backgroundjobservers" in err), (1, True))
    rc, trace, err = _sim(_BM / "jobrunr-settle-daily.json", _jr(q={"recurringRows": [[{"rid": "settle-daily"}]]}))
    check("REQ-336b: 활성 recurring 행 미존재 → 미충족=recurring:<id>(서버 hints)",
          (rc, "recurring:chain-kickoff" in err, "jobrunr.background-job-server.enabled" in err), (1, True, True))
    rc, trace, err = _sim(_BM / "jobrunr-settle-daily.json", _jr())
    check("REQ-336c: close 두 번 — stop→logs→rm 1회, run record STARTED→STOPPED", (rc, _dockers(trace), _records(trace)),
          (0, ["run", "stop", "logs", "rm"], ["STARTED", "STOPPED"]))

    # ── REQ-337 런타임 가드 ──
    check("REQ-337a: 동거 cron 가드", "동거 하드코딩 스케줄 weekly-report" in _env_err("--guard", "2026-10-19T02:59:50Z", _BM / "jobrunr-settle-daily.json"), True)
    check("REQ-337a: zone 기준 (Review Focus 3)", "동거 하드코딩 스케줄 z-hard 이 주차 전에 발화" in _env_err("--guard", "2026-10-18T17:59:50Z", _BM / "zone-seoul.json"), True)
    check("REQ-337a: 구간 밖이면 통과(UTC 03:00 는 KST 12:00 — zone 무시 오탐 없음)",
          (_env("--guard", "2026-10-19T02:59:50Z", _BM / "zone-seoul.json").strip(), _env("--guard", "2026-10-19T02:00:00Z", _BM / "jobrunr-settle-daily.json").strip()),
          ("guard=ok", "guard=ok"))
    check("REQ-337a: 서버를 끈 lib·프로퍼티로 비활성화한 동거는 제외", _env("--guard", "2026-10-19T02:59:50Z", _BM / "dbscheduler-notify-user.json").strip(), "guard=ok")
    rc, trace, err = _sim(_BM / "jobrunr-settle-daily.json", _jr(now="2026-10-19T02:59:55Z"))
    check("REQ-337a: startInstance 는 가드 발동 시 컨테이너를 띄우지 않는다(run record 없음)",
          (rc, "동거 하드코딩 스케줄 weekly-report 이 주차 전에 발화" in err, _dockers(trace), _records(trace)), (1, True, [], []))
    check("REQ-337b: original scheduledAt 가드", "환경적 — 다른 시각에 재실행" in _env_err("--guard-original", "2026-10-19T00:00:00Z", "2026-10-19T00:05:00Z"), True)
    check("REQ-337b: 관측 창 밖이면 통과", _env("--guard-original", "2026-10-19T00:00:00Z", "2026-10-19T01:00:00Z").strip(), "guard=ok")
    rc, trace, err = _sim(_BM / "jobrunr-settle-daily.json", _jr(q={"targetRow": [[{"id": "r1", "scheduledAt": "2026-10-19T10:03:00Z"}]]}))
    check("REQ-337b: guard_original 발동 → 당기지 않고 실패", (rc, "환경적 — 다른 시각에 재실행" in err, "nudge" in _sqls(trace)), (1, True, False))
    rc, trace, err = _sim(_BM / "dbscheduler-purge-expired.json", _ds(now="2026-10-19T03:58:00Z"))
    check("REQ-337c: db-scheduler nudge 대상 다음 발화(04:00)가 관측 창 안 → 즉시 실패, nudge 없음",
          (rc, "환경적 — 다른 시각에 재실행" in err, "nudge" in _sqls(trace)), (1, True, False))
    rc, trace, err = _sim(_BM / "dbscheduler-purge-expired.json", _ds())
    sq = _sqls(trace)
    check("REQ-337d: 완료 뒤 parkTarget(마지막 completionProbe < parkTarget < nonTargetActivity)",
          (rc, _last_index(sq, "completionProbe") < sq.index("parkTarget") < _last_index(sq, "nonTargetActivity"), trace[-1]),
          (0, True, "result=DONE_OK"))
    check("REQ-337e: DbJobEnv.invoke 도 동거 가드를 거친다",
          "동거 하드코딩 스케줄 purge-expired 이 주차 전에 발화" in _env_err("--dry-run-invoke", _BM / "dbscheduler-send-mail.json", "2026-10-19T03:59:55Z"), True)

    # ── REQ-338c 주입 argv ──
    check("REQ-338c: dbjob 주입 argv(C10)", _inject_argv(_BM / "dbscheduler-send-mail.json"), _EXPECTED_INJECT_ARGV)
    check("REQ-338c: --bbtg.invoke.target·--bbtg.invoke.exit 없음",
          [a for a in _inject_argv(_BM / "dbscheduler-send-mail.json") if a.startswith(("--bbtg.invoke.target", "--bbtg.invoke.exit"))], [])
    inj = _java(["--dry-run-invoke", _BM / "dbscheduler-send-mail.json"], props=["-Dtest.dbjob.inject-service=custom-iso"]).stdout.splitlines()
    check("REQ-338c: 서비스는 test.dbjob.inject-service", "custom-iso" in inj and "dbjob-isolated" not in inj, True)
    check("REQ-338c: 주입 불가(supports_inject=false) 진입점은 거부", "주입" in _env_err("--dry-run-invoke", _BM / "jobrunr-settle-daily.json"), True)
    check("I-2: 러너 이름은 어댑터 hints inject_runner — 없으면 '주입 러너 미지정'", "주입 러너 미지정" in _env_err("--dry-run-invoke", _BM / "fake-onetime.json"), True)
    src_env = (TEMPLATES / "DbJobEnv.java").read_text(encoding="utf-8")
    check("I-2: DbJobEnv 에 러너 클래스 이름 리터럴 없음", "DbJobInvokeRunner\"" in src_env or "DbJobInvokeRunner;" in src_env, False)

    # ── REQ-342 JavaSerial ──
    check("REQ-342a: JavaSerial.of(\"abc\") → ObjectInputStream 으로 \"abc\"", _env("--javaserial", "abc").strip(), "abc")
    check("REQ-342b: JavaSerial JDK 전용", "JDK 타입만" in _env_err("--javaserial-custom"), True)
    check("REQ-342b: JDK 컬렉션 안의 비 JDK 원소도 거부", "JDK 타입만" in _env_err("--javaserial-custom-element"), True)

    # ── REQ-375b: 프로필로 인코딩이 바뀌는 one-time 데이터 — batch-map data.encoding 으로 고른다(Task 17, E2E-D5·D6) ──
    check("REQ-375b: DbJobEnv.data — encoding json 이면 JSON 리터럴의 UTF-8, java_builtin 이면 JavaSerial, void 면 null",
          [_env("--data-enc", enc, '"a"', "a").strip() for enc in ("json", "java_builtin", "void")], ["json:226122", "java:a", "null"])
    check("REQ-375b: DbJobEnv.data — 테스트가 만들 수 없는 인코딩(java_custom 등)은 거부(주입 경로 안내)",
          ["주입" in _env_err("--data-enc", enc, "{}", "a") for enc in ("java_custom", "n/a")], [True, True])
    check("REQ-375b: DbJobEnv.data(stem, …) 은 batch-map data.encoding 을 읽는다(java_builtin 사본)",
          _env("--data", _BM / "dbscheduler-notify-user.json", '"a"', "a").strip(), "java:a")

    # ── REQ-343 awaitJobsDone ──
    check("REQ-343a: 서명 일치 잡이 모두 SUCCEEDED/FAILED 면 완료",
          [_env("--drain", "JobRunr9Adapter", json.dumps(rows)).strip() for rows in
           ([{"state": "SUCCEEDED", "n": 1}, {"state": "FAILED", "n": 2}], [{"state": "SUCCEEDED", "n": 1}, {"state": "ENQUEUED", "n": 1}], [])],
          ["DONE", "PENDING", "EMPTY"])
    check("REQ-343b: 시한까지 ENQUEUED → '서버 미기동 가능성(jobrunr.background-job-server.enabled)'",
          "서버 미기동 가능성(jobrunr.background-job-server.enabled)" in _env_err("--drain-timeout", "JobRunr9Adapter", "Chain.follow", json.dumps([{"state": "ENQUEUED", "n": 1}])),
          True)

    # ── REQ-397·401·402 메시지 ──
    msg = _env("--timeout-msg", "jobrunr", "settle-daily", "60", json.dumps({"state": "PROCESSING", "failed_once": 0}), "running/0")
    check("REQ-397a: 시한 메시지 필드", all(k in msg for k in ("jobrunr:settle-daily", "시한=", "state=PROCESSING", "컨테이너=running/")), True)
    rc, trace, err = _sim(_BM / "jobrunr-settle-daily.json", _jr(timeout_s=3, q={"completionProbe": [[{"state": "PROCESSING", "failed_once": 0}]]}))
    check("REQ-397a: awaitCompletion 시한 초과(simulate) → 메시지 + TIMEOUT 기록",
          (rc, "잡 미완료: jobrunr:settle-daily 시한=3s" in err, "state=PROCESSING" in err, "컨테이너=running/0" in err, _records(trace)),
          (1, True, True, True, ["STARTED", "TIMEOUT"]))
    check("REQ-401a: 중복 키 감쌈", "one-time 인스턴스 중복: notify-user/" in _env("--dup", "23000", "1062", "notify-user", TID + "-1"), True)
    check("REQ-401a: PostgreSQL 23505 도 중복", "one-time 인스턴스 중복: notify-user/" in _env("--dup", "23505", "0", "notify-user", TID + "-1"), True)
    check("M-4: MySQL 23000 이지만 1062 아님(NOT NULL 위반 1048)·42000 은 감싸지 않음",
          [_env("--dup", s, c, "notify-user", TID + "-1").strip() for s, c in (("23000", "1048"), ("42000", "0"))], ["not-duplicate", "not-duplicate"])
    rc, trace, err = _sim(_BM / "dbscheduler-notify-user.json", _shared(e={"insertOneTime": "23000:1062"}))
    check("REQ-401a: insertOneTime 기본키 중복(simulate) → AssertionError", (rc, "one-time 인스턴스 중복: notify-user/T0000000000020001-1" in err), (1, True))
    check("REQ-402a: picked 고착", "picked=1 고착: notify-user/" in _env_err("--stuck", "DbScheduler16Adapter", "notify-user", TID + "-1", "running/0"), True)
    rc, trace, err = _sim(_BM / "dbscheduler-notify-user.json", _shared(timeout_s=2, q={"completionProbe": [[{"picked": 1, "consecutive_failures": 0}]]}))
    check("REQ-402a: 시한까지 picked=1(simulate) → 고착 메시지 + TIMEOUT 기록",
          (rc, "picked=1 고착: notify-user/T0000000000020001-1 — 실행 중 또는 dead execution" in err, _records(trace)), (1, True, ["STARTED", "TIMEOUT"]))

    # ── REQ-404 주차 경쟁 사후 검사 ──
    check("REQ-404a: unparkedCount 에 picked 조건 없음",
          "picked" in _env("--dump-template", "DbScheduler16Adapter", "unparkedCount", "--keep", "a"), False)
    check("REQ-404b: 사후 검사 순서", [l for l in _env("--dry-run", _BM / "jobrunr-settle-daily.json").splitlines() if l.startswith("post_step=")],
          ["post_step=await_completion", "post_step=non_target_activity"])
    rc, trace, err = _sim(_BM / "jobrunr-settle-daily.json", _jr())
    sq = _sqls(trace)
    check("REQ-404b: park_epoch 기록 뒤 nonTargetActivity 스냅샷 → 완료 뒤 사후 검사(simulate 순서)",
          (rc, sq.index("nonTargetActivity") < sq.index("targetRow"), _last_index(sq, "nonTargetActivity") > _last_index(sq, "completionProbe"),
           any(l.startswith("park_epoch=") for l in trace)), (0, True, True, True))
    check("REQ-404c: 비대상 실행 감지", "비대상 recurring heartbeat 이 테스트 중 실행됨" in _env_err("--nta", "heartbeat", "1"), True)
    check("REQ-404c: 0 이면 통과", _env("--nta", "heartbeat", "0").strip(), "nta=ok")
    check("REQ-404c: 스냅샷 비교형(db-scheduler) — last_success 변화 행만 보고",
          "비대상 recurring b 이 테스트 중 실행됨" in _env_err("--nta-snapshot", json.dumps([{"task_name": "a", "last_success": "1"}, {"task_name": "b", "last_success": None}]),
                                                   json.dumps([{"task_name": "a", "last_success": "1"}, {"task_name": "b", "last_success": "2"}])), True)
    rc, trace, err = _sim(_BM / "dbscheduler-purge-expired.json",
                          _ds(q={"nonTargetActivity": [[{"task_name": "partner-sync", "last_success": None}], [{"task_name": "partner-sync", "last_success": "x"}]]}))
    check("REQ-404c: 사후 검사 위반(simulate) → AssertionError", (rc, "비대상 recurring partner-sync 이 테스트 중 실행됨 — 주차 경쟁" in err), (1, True))
    _hb = {"id": "j0", "recurringJobId": "heartbeat", "state": "SUCCEEDED"}
    rc, trace, err = _sim(_BM / "jobrunr-settle-daily.json", _jr(q={"JobRunr9Adapter.nonTargetActivity": [[_hb], [_hb]]}))
    check("REQ-404c: JobRunr 주차 전 SUCCEEDED 행(변화 없음) → 위반 아님 (리뷰 I-1)", (rc, trace[-1:]), (0, ["result=DONE_OK"]))
    rc, trace, err = _sim(_BM / "jobrunr-settle-daily.json", _jr(q={"JobRunr9Adapter.nonTargetActivity": [[dict(_hb, state="ENQUEUED")], [_hb]]}))
    check("REQ-404c: JobRunr 주차 전 ENQUEUED → 뒤에 SUCCEEDED → 위반(recurringJobId 로 보고)",
          (rc, "비대상 recurring heartbeat 이 테스트 중 실행됨 — 주차 경쟁" in err, "state=ENQUEUED" in err), (1, True, True))
    rc, trace, err = _sim(_BM / "jobrunr-settle-daily.json",
                          _jr(q={"JobRunr9Adapter.nonTargetActivity": [[_hb], [_hb, {"id": "j9", "recurringJobId": "chain-kickoff", "state": "ENQUEUED"}]]}))
    check("REQ-404c: JobRunr 주차 뒤 새 행 → 위반", (rc, "비대상 recurring chain-kickoff 이 테스트 중 실행됨" in err, "주차 뒤 생성" in err), (1, True, True))
    check("REQ-404c: --nta-snapshot 이름 컬럼 지정", "비대상 recurring hb 이 테스트 중 실행됨" in _env_err(
          "--nta-snapshot", "[]", json.dumps([{"id": "j1", "rid": "hb", "state": "ENQUEUED"}]), "rid"), True)
    check("M-1: 공유 경로 핸들의 사후 검사는 거부", "공유 경로 사후 검사는 실행기 게이트 소유" in _env_err("--nta-shared-handle", "dbscheduler-notify-user"), True)

    # ── G2 run record ──
    check("G2: run record 상태 순서", _env("--record-seq", "start", "stop").split(), ["STARTED", "STOPPED"])
    check("G2: 시한 초과 TIMEOUT", _env("--record-seq", "start", "timeout").split(), ["STARTED", "TIMEOUT"])
    check("G2: 컨테이너 자체 종료 EXITED", _env("--record-seq", "start", "exited").split(), ["STARTED", "EXITED"])
    check("G2: tid 당 파일 1개(교체)", _env("--record-files", "T0000000000010001").strip(), "1")
    rc, trace, err = _sim(_BM / "dbscheduler-notify-user.json", _shared(e={"completionProbe": "08S01"}))
    check("M-2: 공유 awaitCompletion 이 SQL 오류로 끝나도 종단 STOPPED 기록", (rc, _records(trace)), (1, ["STARTED", "STOPPED"]))
    rc, trace, err = _sim(_BM / "dbscheduler-notify-user.json", _shared())
    rec = json.loads((_RUNS / "T0000000000020001.json").read_text(encoding="utf-8")) if (_RUNS / "T0000000000020001.json").exists() else {}
    check("G2: 공유 SUT insertOneTime → STARTED, awaitCompletion → STOPPED (tid = 인스턴스 접두, args 에 stem)",
          (rc, _records(trace), rec.get("state"), "dbscheduler-notify-user" in " ".join(rec.get("args", [])), bool(rec) and _ts(rec.get("started_at")) < _ts(rec.get("ended_at"))),
          (0, ["STARTED", "STOPPED"], "STOPPED", True, True))

    # ── 격리 lint (DbJobEnv 소스에 어댑터 리터럴 없음) ──
    sys.path.insert(0, str(_REPO / "skills"))
    from common_lib.dbjob_adapters import lint, registry  # noqa: E402
    check("REQ-303: DbJobEnv.java 격리 lint 0건", [h for h in lint.scan(_REPO, registry.ADAPTERS) if "DbJobEnv" in h[0]], [])
    src = (TEMPLATES / "DbJobEnv.java").read_text(encoding="utf-8")
    check("spec §4.2: DbJobEnv 에 어댑터 클래스 이름·라이브러리 이름 리터럴 없음",
          [t for t in ("JobRunr9Adapter", "DbScheduler16Adapter", "\"jobrunr", "\"dbscheduler", "picked", "last_success", "task_name") if t in src], [])

    # ── REQ-369d dbjob-valid 발췌 컴파일 (fixture classpath) ──
    _valid_compile()


# ─── DbJobInvokeRunner (오버라이드, Task 10) — 스텁 db-scheduler + 최소 Spring 컨텍스트 ──────────────────────────

_OVERRIDE_SRC = _REPO / "skills/generate-scheduled-tests/templates/override/io/bbtg/override"
_RUNNER_SRC = TEMPLATES / "override/io/bbtg/override/DbJobInvokeRunner.java"
_STUB_DIR = SUPPORT / "stub"
_RUNNER_STATE = {}


def _fixture_cp_entries():
    """tests/springboot-dbjob 의 mvn dependency:build-classpath 결과 (C15 — 고정 ~/.m2 경로 금지). 실패 시 None."""
    mvn = shutil.which("mvn")
    if not mvn:
        return None
    cpf = _WORK / "runner.cp"
    pom = str(_REPO / "tests/springboot-dbjob/pom.xml")
    for offline in (["-o"], []):
        r = subprocess.run([mvn, "-q"] + offline + ["-f", pom, "dependency:build-classpath", "-Dmdep.outputFile=" + str(cpf)],
                           capture_output=True, text=True, timeout=600)
        if r.returncode == 0 and cpf.exists() and cpf.read_text(encoding="utf-8").strip():
            return cpf.read_text(encoding="utf-8").strip().split(os.pathsep)
    return None


def _cp(entries, drop=()):
    return os.pathsep.join(e for e in entries if not any(Path(e).name.startswith(d) for d in drop))


def _javac_cp(cp, out, files):
    out.mkdir(parents=True, exist_ok=True)
    return subprocess.run([JAVAC, "--release", "17", "-encoding", "UTF-8", "-cp", cp, "-d", str(out)] + [str(f) for f in files],
                          capture_output=True, text=True, timeout=300)


def _run_runner(mode, timeout_ms=60000, probe=None, mapper=None, far_future="TIMESTAMP '2099-01-01 00:00:00'", extra=(), data=None, instance=TID + "-1"):
    """스텁 시나리오 1회 실행 → (result, exception|json 값, exit, 전체 stdout 줄). data 기본은 {"mailId":"m1"} (bad-json 은 모르는 필드 포함)."""
    st = _RUNNER_STATE
    payload = data if data is not None else ('{"mailId":"m1","extra":1}' if mode == "bad-json" else '{"mailId":"m1"}')
    args = ["--bbtg.dbjob.task=send-mail", "--bbtg.dbjob.instance=" + instance, "--bbtg.dbjob.data-b64=" + base64.b64encode(payload.encode()).decode(),
            "--bbtg.dbjob.timeout-ms=" + str(timeout_ms)]
    if far_future is not None:
        args.append("--bbtg.dbjob.far-future=" + far_future)
    if probe:
        args.append("--bbtg.dbjob.probe=" + probe)
    args += list(extra)
    cp = st["cp_nojackson"] if mode == "no-jackson" else st["cp"]
    props = ["-Dstub.mode=" + ("started" if mode in ("no-jackson", "bad-json") else mode)] + (["-Dstub.mapper=bean"] if mapper else [])
    e = dict(os.environ)
    e.pop("JAVA_TOOL_OPTIONS", None)
    r = subprocess.run([JAVA, "-XX:TieredStopAtLevel=1", "-Dfile.encoding=UTF-8"] + props + ["-cp", cp, "bbtg.selftest.DbJobRunnerHarness"] + args,
                       capture_output=True, text=True, timeout=120, env=e)
    lines = r.stdout.splitlines()
    inv = [l for l in lines if l.startswith("BBTG_INVOKE ")]
    exit_code = next((int(l[7:]) for l in lines if l.startswith("R exit=")), None)
    if len(inv) != 1:
        return ("NOLINE x%d" % len(inv), (r.stdout + r.stderr)[-1500:], exit_code, lines)
    kv = dict(re.findall(r"(\w+)=(\S+)", inv[0].split(" message=")[0]))
    return (kv.get("result"), kv.get("exception") or ("json=" + kv["json"] if "json" in kv else ""), exit_code, lines)


def _logs(res):
    return [l[6:] for l in res[3] if l.startswith("R log=")]


def _bean_names_with_runner():
    """4빈 컨텍스트(2차 BbtgOverrideConfig + DbJobInvokeRunner)의 io.bbtg.override 빈 이름 (정렬)."""
    r = subprocess.run([JAVA, "-cp", _RUNNER_STATE["cp"], "bbtg.selftest.BeansProbe",
                        "--spring.main.sources=io.bbtg.override.BbtgOverrideConfig,io.bbtg.override.DbJobInvokeRunner", "--bbtg.invoke.mode=block-only"],
                       capture_output=True, text=True, timeout=120)
    return sorted(l[5:] for l in r.stdout.splitlines() if l.startswith("BEAN "))


def runner_checks():
    entries = _fixture_cp_entries()
    if entries is None:
        skip("DbJobInvokeRunner selftest 전체", "mvn 없음 또는 fixture classpath 해석 실패 (완료 판정에서는 SKIP 금지)")
        return
    cp_nojackson = _cp(entries, drop=("db-scheduler", "jackson-"))
    # REQ-341a: db-scheduler·Jackson jar 가 classpath 에 없어도 러너 단독 컴파일 (리플렉션 전용)
    r = _javac_cp(cp_nojackson, _WORK / "runner-only", [_RUNNER_SRC])
    check("REQ-341a: 스텁·db-scheduler·Jackson 없이 러너 단독 컴파일(리플렉션 전용)", (r.returncode, r.stderr[-800:] if r.returncode else ""), (0, ""))
    if r.returncode != 0:
        return
    # 하니스: 러너 + 2차 override + 스텁 + BeansProbe + 하니스 (db-scheduler 실제 jar 는 뺀다 — 스텁이 그 이름을 대신)
    full = _WORK / "harness-classes"
    files = [_OVERRIDE_SRC / (n + ".java") for n in ("BbtgOverrideConfig", "NoopTaskScheduler", "InvokeRunner")] + [_RUNNER_SRC] + sorted(_STUB_DIR.rglob("*.java")) \
        + [SUPPORT / "BeansProbe.java", SUPPORT / "DbJobRunnerHarness.java"]
    cp_full = _cp(entries, drop=("db-scheduler",))
    r = _javac_cp(cp_full, full, files)
    check("selftest 하니스(스텁 + override 3종 + 러너) 컴파일", (r.returncode, r.stderr[-1200:] if r.returncode else ""), (0, ""))
    if r.returncode != 0:
        return
    _RUNNER_STATE.update(cp=str(full) + os.pathsep + cp_full, cp_nojackson=str(full) + os.pathsep + cp_nojackson)

    # 정상·오류 코드 (spec §2.3 1~7)
    ok = _run_runner("started")
    check("정상: OK + exit 0 (json=class 표기)", ok[:3], ("OK", "json=class", 0))
    inv_lines = [l for l in ok[3] if l.startswith("BBTG_INVOKE ")]
    check("정상: BBTG_INVOKE 정확히 1줄 (block-only 2차 설정이 줄을 찍지 않음)", len(inv_lines), 1)
    check("정상: 줄 형식 BBTG_INVOKE target=dbscheduler:send-mail result=OK durationMs=<n> json=class",
          bool(re.fullmatch(r"BBTG_INVOKE target=dbscheduler:send-mail result=OK durationMs=\d+ json=class", inv_lines[0] if inv_lines else "")), True)
    check("스펙 §2.3-2: 비대상 recurring(heartbeat·purge-expired)만 far_future(SQL 리터럴 → UTC)로 reschedule, 대상 recurring·일회성 비대상은 제외",
          sorted(l for l in _logs(ok) if l.startswith("reschedule=")),
          ["reschedule=heartbeat/recurring@2099-01-01T00:00:00Z", "reschedule=purge-expired/recurring@2099-01-01T00:00:00Z"])
    check("스펙 §2.3-4·5: JSON 이 task 데이터 클래스로 바인딩되어 task.instance(<instance>, data) 로 스케줄",
          [l for l in _logs(ok) if l.startswith("schedule=")], ["schedule=send-mail/" + TID + "-1 data=MailData[mailId=m1]"])
    default_ff = _run_runner("started", far_future=None)
    check("far-future 미지정 → 기본값 ISO 2099-01-01T00:00:00Z", ("reschedule=heartbeat/recurring@2099-01-01T00:00:00Z" in _logs(default_ff), default_ff[0]), (True, "OK"))
    check("far-future ISO 지정값 사용", "reschedule=heartbeat/recurring@2037-12-31T00:00:00Z" in _logs(_run_runner("started", far_future="2037-12-31T00:00:00Z")), True)
    check("far-future SQL 리터럴 소수초 허용", "reschedule=heartbeat/recurring@2099-01-01T00:00:00.500Z" in _logs(_run_runner("started", far_future="TIMESTAMP '2099-01-01 00:00:00.5'")), True)
    check("far-future 해석 불가 → ERROR InvalidFarFuture exit 1", _run_runner("started", far_future="NOW() + INTERVAL 1 DAY")[:3], ("ERROR", "InvalidFarFuture", 1))
    pf = _run_runner("park-fail")
    check("park 수렴: 첫 reschedule 1회 실패 → 재시도로 OK, 비대상 2건 모두 주차 + 실패 1건 기록",
          (pf[:3], sorted(l for l in _logs(pf) if l.startswith("reschedule="))),
          (("OK", "json=class", 0), ["reschedule=heartbeat/recurring@2099-01-01T00:00:00Z", "reschedule=purge-expired/recurring@2099-01-01T00:00:00Z"]))
    check("park 수렴: 실패 기록 1건", len([l for l in _logs(pf) if l.startswith("reschedule-failed=")]), 1)
    pa = _run_runner("park-fail-always", extra=["--bbtg.dbjob.park-timeout-ms=300"])
    check("park 끝내 실패 → ERROR ParkFailed exit 1, 스케줄하지 않음", (pa[:3], [l for l in _logs(pa) if l.startswith("schedule=")]), (("ERROR", "ParkFailed", 1), []))
    check("park 실패 메시지에 대상 이름과 원인 FQN", any("[heartbeat]" in l and "java.lang.IllegalStateException" in l for l in pa[3]), True)
    check("far-future 오프셋 붙은 리터럴 거부", [_run_runner("started", far_future=f)[:3] for f in ("TIMESTAMP '2099-01-01 00:00:00+09:00'", "2099-01-01 00:00:00 Asia/Seoul", "TIMESTAMP '2099-01-01 00:00:00' + INTERVAL 1 DAY")],
          [("ERROR", "InvalidFarFuture", 1)] * 3)
    check("far-future 따옴표 없는 날짜시각·DATE 허용", [_run_runner("started", far_future=f)[0] for f in ("2099-01-01 00:00:00", "2099-01-01")], ["OK", "OK"])
    no_task = _run_runner("no-task")
    check("REQ-341b: TaskNotFound", no_task[:3], ("ERROR", "TaskNotFound", 1))
    check("REQ-341b: 메시지에 candidates 목록(heartbeat, unrelated-task)", any("candidates: [heartbeat, unrelated-task]" in l for l in no_task[3]), True)
    check("REQ-341c: SchedulerNotStarted", _run_runner("never-start", timeout_ms=500)[:3], ("ERROR", "SchedulerNotStarted", 1))
    check("REQ-341e: TaskFailed", _run_runner("fail")[:3], ("ERROR", "TaskFailed", 1))
    check("REQ-341e: InvokeTimeout", _run_runner("hang", timeout_ms=300)[:3], ("ERROR", "InvokeTimeout", 1))
    check("REQ-341g: probe=json class", _run_runner("started", probe="json")[:3], ("OK", "json=class", 0))
    check("REQ-341g: probe=json ObjectMapper 빈 → json=bean", _run_runner("started", probe="json", mapper=True)[:3], ("OK", "json=bean", 0))
    check("REQ-341g: probe=json 은 스케줄러를 건드리지 않음(스텁 호출 기록 없음)", _logs(_run_runner("started", probe="json")), [])
    check("REQ-341g: probe=json 불가(Jackson 없음) → exit 1", _run_runner("no-jackson", probe="json")[2], 1)
    bad = _run_runner("bad-json")
    check("REQ-398a: 바인딩 오류 FQN 은 Jackson 예외", bad[1].startswith("com.fasterxml.jackson."), True)
    check("REQ-398a: 바인딩 실패 시 스케줄하지 않음", [l for l in _logs(bad) if l.startswith("schedule=")], [])
    check("REQ-398b: JacksonMissing", _run_runner("no-jackson")[:3], ("ERROR", "JacksonMissing", 1))
    check("필수 인자 누락 → InvalidArgument", _run_runner("started", instance="")[:3], ("ERROR", "InvalidArgument", 1))
    check("timeout-ms 비정수 → InvalidTimeout", _run_runner("started", extra=["--bbtg.dbjob.timeout-ms=abc"])[:3], ("ERROR", "InvalidTimeout", 1))

    # REQ-341h: 빈 이름 — 2차 기준 3개는 구현 전에 실측해 커밋(expected_beans.json base), 러너 추가분은 규칙 예상값
    expected = json.loads((SUPPORT / "expected_beans.json").read_text(encoding="utf-8"))
    check("REQ-341h: base 빈 3개 이름(Step 0 실측 정본)", sorted(expected["base"]),
          ["bbtgLastSchedulingConfigurer", "bbtgLastSchedulingConfigurerRegistrar", "bbtgOverrideConfig"])
    check("REQ-341h: io.bbtg.override 빈 4개 (2차 3개 + dbJobInvokeRunner)", _bean_names_with_runner(), sorted(expected["with_runner"]))


def _valid_compile():
    mvn = shutil.which("mvn")
    if not mvn:
        skip("REQ-369d: dbjob-valid 컴파일", "mvn 없음")
        return
    cpf = _WORK / "fixture.cp"
    r = subprocess.run([mvn, "-q", "-o", "-f", str(_REPO / "tests/springboot-dbjob/pom.xml"), "dependency:build-classpath",
                        "-Dmdep.outputFile=" + str(cpf), "-Dmdep.includeScope=test"], capture_output=True, text=True, timeout=300)
    if r.returncode != 0 or not cpf.exists():
        r = subprocess.run([mvn, "-q", "-f", str(_REPO / "tests/springboot-dbjob/pom.xml"), "dependency:build-classpath",
                            "-Dmdep.outputFile=" + str(cpf), "-Dmdep.includeScope=test"], capture_output=True, text=True, timeout=600)
    if r.returncode != 0 or not cpf.exists():
        skip("REQ-369d: dbjob-valid 컴파일", "fixture classpath 해석 실패: " + (r.stdout + r.stderr)[-300:])
        return
    pkg = "com.example.dbjob.blackbox"
    src = _WORK / "valid-src"
    files = _sources(src, pkg, with_wiremock=True, with_fake=False)
    files += [str(p) for p in sorted((_REPO / "tests/validate-fixtures/dbjob-valid").glob("*.java"))]
    out = _WORK / "valid-classes"
    out.mkdir(parents=True, exist_ok=True)
    c = subprocess.run([JAVAC, "--release", "17", "-encoding", "UTF-8", "-cp", cpf.read_text(encoding="utf-8").strip(), "-d", str(out)] + files,
                       capture_output=True, text=True, timeout=300)
    check("REQ-369d: dbjob-valid 3종 + 지원 클래스·어댑터 fixture classpath 컴파일", (len(files) - len(SUPPORT_CLASSES) - 2 - len(DBJOB_CLASSES), c.returncode,   # 2 = WireMockStubs + J8Http (4d)
                                                                                     c.stderr[-1500:] if c.returncode else ""), (3, 0, ""))


# ─── 4d Task 10: dbjob 템플릿 + override Java 8 (REQ-601a), 2행 표식 (REQ-601b) ───
import struct as _struct  # noqa: E402
sys.path.insert(0, str(_REPO / "skills"))
from common_lib import java_level as _jl  # noqa: E402
from common_lib import run_resources as _rr  # noqa: E402
from common_lib.selftest_support.closures import BOOT3_CLOSURE, m2_paths  # noqa: E402

CHECK_601A = "REQ-601a: dbjob templates (+override) javac --release 8 (0 errors, class major 52)"
CHECK_601B = "REQ-601b: copy-and-substitute keeps marker — dbjob family"
_DBJOB_RUNNER = TEMPLATES / "override/io/bbtg/override/DbJobInvokeRunner.java"


def _class_majors(root):
    out = {}
    for f in sorted(Path(root).rglob("*.class")):
        with open(f, "rb") as fh:
            out[f.relative_to(root).as_posix()] = _struct.unpack(">I", fh.read(8)[4:])[0]
    return out


def _closure_cp(m2=None):
    """Task 0 boot3 폐포 → ~/.m2 jar classpath (DbJobInvokeRunner 가 org.springframework.boot.* 를 import). 없는 jar → (None, 사유) = SKIP."""
    jars = m2_paths(BOOT3_CLOSURE) if m2 is None else m2_paths(BOOT3_CLOSURE, Path(m2))
    missing = [j.name for j in jars if not j.exists()]
    if missing:
        return None, "SKIP: run Task 0 fetch-deps.sh (boot3 폐포 jar 없음: %s)" % ", ".join(missing[:5])
    return os.pathsep.join(str(j) for j in jars), ""


def closure_checks(m2=None, check_fn=None, skip_fn=None, tag=""):
    """dbjob 가족 지원 클래스 전부(1·2차 + J8 + WireMockStubs·J8Http + dbjob 5종) + DbJobInvokeRunner 를 boot3 폐포만으로
    javac --release 8 (+ java_level.javac_common_flags) 컴파일 → 오류 0, 모든 class major 52. 러너는 리플렉션 전용이라 db-scheduler·jobrunr 스텁이 필요 없다."""
    check_fn = check_fn or check
    skip_fn = skip_fn or skip
    cp, why = _closure_cp(m2)
    if cp is None:
        skip_fn(CHECK_601A, why)
        return
    files = _sources(_WORK / ("closure-src" + tag), PKG, with_wiremock=True, with_fake=False) + [str(_DBJOB_RUNNER)]
    dest = _WORK / ("closure-classes" + tag)
    dest.mkdir(parents=True, exist_ok=True)
    cmd = [JAVAC, "--release", "8", "-encoding", "UTF-8"] + _jl.javac_common_flags(_javac_major(JAVAC), 8) + ["-cp", cp, "-d", str(dest)]
    r = subprocess.run(cmd + files, capture_output=True, text=True, timeout=300)
    majors = _class_majors(dest)
    tops = sorted({k.split("$")[0].split("/")[-1].replace(".class", "") for k in majors})
    errors = [l for l in (r.stderr or "").splitlines() if ": error:" in l][:20]
    want = sorted([n for _d, n in SUPPORT_CLASSES] + ["WireMockStubs", "J8Http"] + list(DBJOB_CLASSES) + ["DbJobInvokeRunner"])
    check_fn(CHECK_601A, (r.returncode, errors, tops, sorted(set(majors.values()))), (0, [], want, [52]))
    if not tag:
        print("  boot3 closure: %d class files, majors=%s" % (len(majors), sorted(set(majors.values()))))


def closure_skip_selftest():
    """selftest-of-selftest: 폐포 jar 가 없으면 REQ-601a 는 FAIL 이 아니라 SKIP."""
    empty = Path(tempfile.mkdtemp(prefix="bbtg-gdt-empty-m2-"))
    try:
        res, sk = [], []
        closure_checks(m2=empty, check_fn=lambda n, a, e: res.append((n, a == e)), skip_fn=lambda n, w: sk.append((n, w)), tag="-empty")
        check("REQ-601a: missing boot3 closure jars → dbjob Java 8 compile check SKIP (not FAIL)",
              (res, [n for n, _ in sk], all(w.startswith("SKIP: run Task 0 fetch-deps.sh") for _n, w in sk)), ([], [CHECK_601A], True))
    finally:
        shutil.rmtree(empty, ignore_errors=True)


def marker_checks():
    """REQ-601b (R-7): SKILL.md 절차대로 1행 package ${PACKAGE}; 만 치환해 복사한 dbjob 가족 사본(+ J8·J8Http, override 는 1행 고정) —
    2행이 SUPPORT_VERSION_LINE, 모든 사본에 "bbtg" 문구(표식 줄 밖), stale_support_classes == []. Java 불필요."""
    proj = Path(tempfile.mkdtemp(prefix="bbtg-gdt-marker-"))
    try:
        pkg_dir = proj / "src/test/java/com/x"
        ovr_dir = proj / "src/test/java/io/bbtg/override"
        pkg_dir.mkdir(parents=True)
        ovr_dir.mkdir(parents=True)
        common = _REPO / "skills/common_lib/java_templates"
        fam = [(TEMPLATES / (n + ".java"), "package ${PACKAGE};", "package com.x;", pkg_dir) for n in DBJOB_CLASSES]
        fam += [(common / (n + ".java"), "package ${PACKAGE};", "package com.x;", pkg_dir) for n in ("J8", "J8Http")]
        fam += [(_DBJOB_RUNNER, "package io.bbtg.override;", "package io.bbtg.override;", ovr_dir)]
        line2, bad_line1, bbtg_less = {}, [], []
        for f, line1, sub, out_dir in fam:
            ls = f.read_text(encoding="utf-8").split("\n")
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
        marker_checks()
        if not _JDK17:
            skip("generate-dbjob-tests JVM 케이스 전체", "JDK 17+ 없음 (JAVA_HOME 을 JDK 17 로 지정)")
            skip(CHECK_601A, "JDK 17+ 없음 (JAVA_HOME 을 JDK 17 로 지정)")
        else:
            closure_checks()
            closure_skip_selftest()
            jvm_checks()
            runner_checks()
    finally:
        shutil.rmtree(_WORK, ignore_errors=True)
    ok = sum(1 for r in _results if r[1])
    for name, passed, actual, expected in _results:
        if not passed:
            print("  FAIL %s\n     actual=%r\n     expected=%r" % (name, actual, expected))
    for name, reason in _skips:
        print("  SKIP  %s: %s" % (name, reason))
    print("generate-dbjob-tests selftest: %d/%d passed, %d skipped" % (ok, len(_results), len(_skips)))
    return 0 if ok == len(_results) else 1


if __name__ == "__main__":
    sys.exit(main())
