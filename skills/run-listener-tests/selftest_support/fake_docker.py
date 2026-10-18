#!/usr/bin/env python3
"""가짜 docker CLI (run-listener-tests selftest 전용). 2차 run-scheduled-job/selftest_support/FakeDocker.sh 를 Python 으로 옮겨 확장했다.

모든 호출 인자를 FAKE_DOCKER_LOG 에 한 줄로 남긴다. 상태(호출 횟수·마커)는 FAKE_STATE_DIR 에 둔다.
  compose … config                         → FAKE_COMPOSE_JSON 파일 내용
  compose … ps --services --status running → FAKE_COMPOSE_RUNNING (공백·쉼표 구분)
  compose … up|build|rm|down               → exit 0 (up 은 FAKE_UP_EXIT)
  compose … run -d …                       → 컨테이너 id. listener-isolated 면 마커 iso-started. exit FAKE_RUN_D_EXIT
  compose … exec -T db mysql …             → stderr FAKE_MYSQL_ERR, stdout FAKE_MYSQL_ROWS, exit FAKE_MYSQL_EXIT
  compose … exec -T kafka /opt/kafka/bin/kafka-consumer-groups.sh --describe --group G [--state]
        FAKE_SCENARIO: ready(기본) | progress(미할당 → '-' → 숫자) | never | missing | dash | lag | lag_end(tests-done 뒤 LAG>0)
        구독 토픽은 FAKE_GROUP_TOPICS(JSON {group: [topic…]}), 없으면 ["t"]. 멤버 수 FAKE_MEMBERS(1),
        iso-started 뒤에는 FAKE_MEMBERS_AFTER_ISO. 이름에 ".T" 가 든 group 은 FAKE_ISO_GROUP_EXISTS(1|0)
  … kafka-consumer-groups.sh --list        → FAKE_GROUPS,  … kafka-topics.sh --list → FAKE_TOPICS
  … kafka-topics.sh --create --if-not-exists --topic T → FAKE_EXISTING_TOPICS(쉼표) 에 있으면 출력 없음, 아니면 "Created topic T."
  … kafka-topics.sh --describe --topic T   → PartitionCount 1
  … --delete / rabbitmqctl delete_queue    → exit 0 (FAKE_DELETE_EXIT)
  … rabbitmqctl list_queues                → FAKE_RABBITMQCTL_QUEUES (iso-started 뒤에는 FAKE_RABBITMQCTL_QUEUES_AFTER_ISO 가 있으면 그것)
  inspect -f …Status… <name>               → <name> 이 -listener 로 끝나면 FAKE_INSPECT(기본 "running 0 false"),
                                             tests-done 뒤에는 FAKE_INSPECT_AFTER(있으면). 그 밖에 "running 0 false"
  logs [--tail N] <name>                   → probe-iso 면 FAKE_ISO_LOGS, 아니면 FAKE_LOGS
  ps -aq --filter …                        → FAKE_DOCKER_PS,  stop·rm → 0
  FAKE_SIGNAL_ON=<부분 문자열>              → 그 호출에서 부모 프로세스(실행기)에 SIGINT
"""
import json
import os
import sys
from pathlib import Path

ARGS = sys.argv[1:]
JOINED = " ".join(ARGS)
STATE = Path(os.environ.get("FAKE_STATE_DIR") or "/nonexistent")


def log():
    path = os.environ.get("FAKE_DOCKER_LOG")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(JOINED + "\n")


def marker(name):
    return STATE.is_dir() and (STATE / name).exists()


def touch(name):
    if STATE.is_dir():
        (STATE / name).write_text("", encoding="utf-8")


def bump(key):
    if not STATE.is_dir():
        return 1
    f = STATE / ("count-" + key.replace("/", "_"))
    n = int(f.read_text() or "0") + 1 if f.exists() else 1
    f.write_text(str(n), encoding="utf-8")
    return n


def count(key):
    f = STATE / ("count-" + key.replace("/", "_"))
    return int(f.read_text() or "0") if STATE.is_dir() and f.exists() else 0


def arg_after(flag):
    return ARGS[ARGS.index(flag) + 1] if flag in ARGS and ARGS.index(flag) + 1 < len(ARGS) else ""


def phase(group, n):
    sc = os.environ.get("FAKE_SCENARIO", "ready")
    if ".T" in group:
        return "ready" if os.environ.get("FAKE_ISO_GROUP_EXISTS", "1") == "1" else "missing"
    if sc == "progress":
        return "unassigned" if n <= 1 else ("dash" if n == 2 else "ready")
    if sc == "lag_end":
        return "lag" if marker("tests-done") else "ready"
    return sc


def describe(group):
    state_mode = "--state" in ARGS
    n = count("describe-" + group) if state_mode else bump("describe-" + group)
    ph = phase(group, max(n, 1))
    if ph == "missing":
        sys.stderr.write("Error: Consumer group '%s' does not exist.\n" % group)
        return 0
    members = os.environ.get("FAKE_MEMBERS", "1")
    if marker("iso-started") and os.environ.get("FAKE_MEMBERS_AFTER_ISO"):
        members = os.environ["FAKE_MEMBERS_AFTER_ISO"]
    st = {"unassigned": "PreparingRebalance", "never": "Empty"}.get(ph, "Stable")
    if state_mode:
        print("\nGROUP                     COORDINATOR (ID)          ASSIGNMENT-STRATEGY  STATE           #MEMBERS")
        print("%-25s localhost:9092 (1)        range                %-15s %s" % (group, st, "0" if ph == "never" else members))
        return 0
    if ph == "unassigned":
        print("\nConsumer group '%s' has no active members.\n" % group)
        return 0
    topics = json.loads(os.environ.get("FAKE_GROUP_TOPICS") or "{}").get(group) or ["t"]
    print("\nGROUP           TOPIC           PARTITION  CURRENT-OFFSET  LOG-END-OFFSET  LAG             CONSUMER-ID     HOST            CLIENT-ID")
    for t in topics:
        if ph == "never":
            row = (group, t, "0", "-", "0", "-", "-", "-", "-")
        elif ph == "dash":
            row = (group, t, "0", "-", "0", "-", "consumer-1-abc", "/172.18.0.5", "consumer-1")
        elif ph == "lag":
            row = (group, t, "0", "5", "9", "4", "consumer-1-abc", "/172.18.0.5", "consumer-1")
        else:
            row = (group, t, "0", "5", "5", "0", "consumer-1-abc", "/172.18.0.5", "consumer-1")
        print("%-15s %-15s %-10s %-15s %-15s %-15s %-15s %-15s %s" % row)
    return 0


def kafka():
    tool = next((a for a in ARGS if a.startswith("/opt/kafka/bin/")), "")
    if "--delete" in ARGS:
        return int(os.environ.get("FAKE_DELETE_EXIT", "0"))
    if tool.endswith("kafka-consumer-groups.sh"):
        if "--list" in ARGS:
            sys.stdout.write(os.environ.get("FAKE_GROUPS", ""))
            return 0
        if "--describe" in ARGS:
            return describe(arg_after("--group"))
    if tool.endswith("kafka-topics.sh"):
        if "--list" in ARGS:
            sys.stdout.write(os.environ.get("FAKE_TOPICS", ""))
            return 0
        topic = arg_after("--topic")
        if "--create" in ARGS:
            if topic in [x for x in os.environ.get("FAKE_EXISTING_TOPICS", "").split(",") if x]:
                return 0
            print("Created topic %s." % topic)
            return int(os.environ.get("FAKE_CREATE_EXIT", "0"))
        if "--describe" in ARGS:
            print("Topic: %s\tTopicId: abc\tPartitionCount: 1\tReplicationFactor: 1\tConfigs: " % topic)
            return 0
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
        if "kafka" in ARGS:
            return kafka()
        if "rabbitmqctl" in ARGS:
            if "list_queues" in ARGS:
                after = os.environ.get("FAKE_RABBITMQCTL_QUEUES_AFTER_ISO")
                sys.stdout.write(after if after is not None and marker("iso-started") else os.environ.get("FAKE_RABBITMQCTL_QUEUES", ""))
                return 0
            return int(os.environ.get("FAKE_DELETE_EXIT", "0"))
        if os.environ.get("FAKE_MYSQL_ERR"):
            sys.stderr.write(os.environ["FAKE_MYSQL_ERR"] + "\n")
        sys.stdout.write(os.environ.get("FAKE_MYSQL_ROWS", ""))
        return int(os.environ.get("FAKE_MYSQL_EXIT", "0"))
    if "ps" in ARGS:
        sys.stdout.write(os.environ.get("FAKE_COMPOSE_RUNNING", "").replace(",", "\n"))
        return 0
    if "run" in ARGS:
        if "listener-isolated" in ARGS:
            touch("iso-started")
        print("fakecid0001")
        return int(os.environ.get("FAKE_RUN_D_EXIT", "0"))
    if "up" in ARGS:
        return int(os.environ.get("FAKE_UP_EXIT", "0"))
    return 0


def main():
    log()
    trigger = os.environ.get("FAKE_SIGNAL_ON")
    if trigger and trigger in JOINED:                    # 이 호출 시점에 실행기(부모)로 SIGINT — 정리 중 중단 모의
        import signal
        os.kill(os.getppid(), signal.SIGINT)
    cmd = ARGS[0] if ARGS else ""
    if cmd == "compose":
        return compose()
    if cmd == "ps":
        sys.stdout.write(os.environ.get("FAKE_DOCKER_PS", ""))
        return 0
    if cmd == "inspect":
        name = ARGS[-1]
        if "Status" in JOINED and name.endswith("-listener"):
            val = os.environ.get("FAKE_INSPECT", "running 0 false")
            if marker("tests-done") and os.environ.get("FAKE_INSPECT_AFTER"):
                val = os.environ["FAKE_INSPECT_AFTER"]
            print(val)
        elif "Status" in JOINED:
            print(os.environ.get("FAKE_ISO_INSPECT", "running 0 false") if "probe-iso" in name else "running 0 false")
        else:
            print("false")
        return 0
    if cmd == "logs":
        name = ARGS[-1]
        if "probe-iso" in name:
            print(os.environ.get("FAKE_ISO_LOGS", "BBTG_LISTENER_READY target=t group=g assigned=1"))
        else:
            print(os.environ.get("FAKE_LOGS", "app log password=hunter2\nStarted App in 3.1 seconds (process running for 4.0)"))
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
