#!/usr/bin/env python3
"""가짜 docker CLI (run-dbjob-tests selftest 전용). 3a run-listener-tests/selftest_support/fake_docker.py 를 복사해 DB 잡 게이트용으로 바꿨다.

모든 호출 argv 를 FAKE_DOCKER_LOG 에 JSON 한 줄(["docker", …])로 남긴다(argv 대조용). 상태(호출 횟수·마커)는 FAKE_STATE_DIR 에 둔다.
  compose … config                         → FAKE_COMPOSE_JSON 파일 내용
  compose … ps --services --status running → FAKE_COMPOSE_RUNNING (공백·쉼표 구분)
  compose … up|build|rm|down               → exit 0 (up 은 FAKE_UP_EXIT)
  compose … run -d …                       → 컨테이너 id, exit FAKE_RUN_D_EXIT
  compose … exec -T db mysql|mariadb|psql … <-e|-c> <sql>
        FAKE_SQL_RULES(JSON 목록 [[needle, 응답], …]) 중 SQL 에 needle 이 든 첫 규칙의 응답. 응답 형식:
          "문자열"                 → stdout, exit 0
          {"rc": n, "err": "…"}    → stderr, exit n
          {"seq": [r1, r2, …]}     → 그 규칙의 n 번째 호출에 rn (마지막 값 반복). 원소 "E" 는 exit 1 (SQL 오류)
        일치 규칙이 없으면 stdout 빈 문자열, exit 0. SQL 인자가 없으면(DDL 을 stdin 으로) stdin 을 읽고 exit 0.
        SQL 에 "CREATE DATABASE" 가 있으면 그 시점의 FAKE_REGISTRY 파일 내용을 ["REGISTRY-AT-CREATE", 내용] 줄로 남긴다(순서 단언용).
  inspect -f …Status… <name>               → <name> 이 -dbjob 으로 끝나면 FAKE_INSPECT(기본 "running 0 false"),
                                             tests-done 뒤에는 FAKE_INSPECT_AFTER(있으면). 그 밖에 "running 0 false"
  logs [--tail N] <name>                   → FAKE_LOGS
  ps -aq --filter …                        → FAKE_DOCKER_PS,  stop·rm → 0
Task 15(--probe-startup) 확장:
  compose … run --name N … (-d 아님)       → stdout FAKE_INJECT_OUT(기본 프로브 OK 줄), exit FAKE_INJECT_EXIT (주입 실측 ⑤)
  자원 추적(FAKE_STATE_DIR): compose run --name → containers.log `+N@프로젝트`, docker rm → `-N`, compose up → projects.log `+P`,
        compose down → `-P`(그 프로젝트 컨테이너 전부 제거), SQL 의 CREATE|DROP DATABASE → schemas.log `+x`/`-x` (순서대로)
  FAKE_SIGNAL_ON=<부분 문자열>              → 그 호출에서 부모 프로세스(실행기)에 시그널 (FAKE_SIGNAL_NAME=TERM 이면 SIGTERM, 기본 SIGINT)
"""
import json
import os
import re
import sys
from pathlib import Path

ARGS = sys.argv[1:]
STATE = Path(os.environ.get("FAKE_STATE_DIR") or "/nonexistent")


def log(entry):
    path = os.environ.get("FAKE_DOCKER_LOG")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def marker(name):
    return STATE.is_dir() and (STATE / name).exists()


def bump(key):
    if not STATE.is_dir():
        return 1
    f = STATE / ("count-" + key)
    n = int(f.read_text() or "0") + 1 if f.exists() else 1
    f.write_text(str(n), encoding="utf-8")
    return n


def track(kind, entry):
    if STATE.is_dir():
        with open(STATE / (kind + ".log"), "a", encoding="utf-8") as fh:
            fh.write(entry + "\n")


def arg_after(flag):
    return ARGS[ARGS.index(flag) + 1] if flag in ARGS and ARGS.index(flag) + 1 < len(ARGS) else None


def respond(resp, n):
    if isinstance(resp, dict) and "seq" in resp:
        seq = resp["seq"] or [""]
        resp = seq[min(n, len(seq)) - 1]
    if resp == "E":
        sys.stderr.write("ERROR 1146 (42S02): fake SQL error\n")
        return 1
    if isinstance(resp, dict):
        if resp.get("err"):
            sys.stderr.write(resp["err"] + "\n")
        sys.stdout.write(resp.get("out", ""))
        return int(resp.get("rc", 0))
    sys.stdout.write(str(resp))
    return 0


def sql_exec():
    sql = ARGS[-1] if len(ARGS) >= 2 and ARGS[-2] in ("-e", "-c") else None
    if sql is None:
        sys.stdin.read()
        return 0
    for verb, schema in re.findall(r"(CREATE|DROP) DATABASE (?:IF (?:NOT )?EXISTS )?[`\"]?(\w+)", sql):
        track("schemas", ("+" if verb == "CREATE" else "-") + schema)
    if "CREATE DATABASE" in sql and os.environ.get("FAKE_REGISTRY"):
        reg = Path(os.environ["FAKE_REGISTRY"])
        log(["REGISTRY-AT-CREATE", reg.read_text(encoding="utf-8") if reg.exists() else ""])
    rules = json.loads(os.environ.get("FAKE_SQL_RULES") or "[]")
    for i, (needle, resp) in enumerate(rules):
        if needle in sql:
            return respond(resp, bump("rule%d" % i))
    return 0


def compose():
    if "config" in ARGS:
        p = os.environ.get("FAKE_COMPOSE_JSON")
        if p and Path(p).is_file():
            sys.stdout.write(Path(p).read_text(encoding="utf-8"))
            return 0
        sys.stderr.write("fake compose: no config\n")
        return 14
    if "exec" in ARGS:
        return sql_exec()
    if "ps" in ARGS:
        sys.stdout.write(os.environ.get("FAKE_COMPOSE_RUNNING", "").replace(",", "\n"))
        return 0
    project = arg_after("-p") or ""
    if "run" in ARGS:
        name = arg_after("--name")
        if name:
            track("containers", "+%s@%s" % (name, project))
            if "--rm" in ARGS and "-d" not in ARGS:
                track("containers", "-" + name)
        if "-d" not in ARGS and name:                       # 블록 실행(주입 프로브 ⑤)
            sys.stdout.write(os.environ.get("FAKE_INJECT_OUT", "BBTG_INVOKE target=dbscheduler:probe result=OK durationMs=7 json=bean\n"))
            return int(os.environ.get("FAKE_INJECT_EXIT", "0"))
        print("fakecid0001")
        return int(os.environ.get("FAKE_RUN_D_EXIT", "0"))
    if "up" in ARGS:
        track("projects", "+" + project)
        return int(os.environ.get("FAKE_UP_EXIT", "0"))
    if "down" in ARGS:
        track("projects", "-" + project)
        track("containers", "-@" + project)
        return 0
    return 0


def main():
    log(["docker"] + ARGS)
    trigger = os.environ.get("FAKE_SIGNAL_ON")
    if trigger and trigger in " ".join(ARGS):               # 이 호출 시점에 실행기(부모)로 시그널 — 프로브 중단 경로
        import signal
        os.kill(os.getppid(), signal.SIGTERM if os.environ.get("FAKE_SIGNAL_NAME") == "TERM" else signal.SIGINT)
    cmd = ARGS[0] if ARGS else ""
    if cmd == "compose":
        return compose()
    if cmd == "ps":
        sys.stdout.write(os.environ.get("FAKE_DOCKER_PS", ""))
        return 0
    if cmd == "stop":
        if STATE.is_dir():
            (STATE / "stopped").write_text("1")
        return 0
    if cmd == "rm" and ARGS:
        track("containers", "-" + ARGS[-1])
        return 0
    if cmd == "inspect":
        name = ARGS[-1]
        if "Status" in " ".join(ARGS) and name.endswith("-dbjob"):
            val = os.environ.get("FAKE_INSPECT", "running 0 false")
            if marker("stopped") and os.environ.get("FAKE_STOP_CODE"):
                val = "exited %s false" % os.environ["FAKE_STOP_CODE"]
            if marker("tests-done") and os.environ.get("FAKE_INSPECT_AFTER"):
                val = os.environ["FAKE_INSPECT_AFTER"]
            print(val)
        elif "Status" in " ".join(ARGS):
            print("running 0 false")
        else:
            print("false")
        return 0
    if cmd == "logs":
        print(os.environ.get("FAKE_LOGS", "app log password=hunter2\nStarted DbJobApp in 3.1 seconds (process running for 4.0)"))
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
