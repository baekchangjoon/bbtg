"""가짜 테스트 명령 (run-listener-tests selftest 전용, `--test-cmd` 로 넘긴다).

인자의 `-Dtest.*` 를 읽어 FAKE_TESTS_MODE 에 따라 행동한다. 시작 시 FAKE_DOCKER_LOG 에 `TESTS-START` 줄을 남기고(순서 단언용),
끝나면 FAKE_STATE_DIR/tests-done 마커를 만든다(가짜 docker 의 종료 후 시나리오 전환용).
  pass    — surefire 요약 1건 통과
  fail    — 1건 실패
  zero    — "No tests matching pattern" (선택 0건)
  noisy   — 'bbtg ' 진단 줄 2개 + 긴 로그(출력 tail 밖으로 밀림) 후 통과
  leakreg — resources.txt 에 `+kafka-group:stats-svc.T<run>AAAA0001` 만 쓰고 통과 (close 우회 모의)
  hang    — resources.txt 에 `+kafka-topic:page-views.T<run>AAAA0001`, schemas.txt 에 `+<base>_T<run>AAAA0001` 을 쓰고
            FAKE_TESTS_MARKER 를 만든 뒤 오래 잔다 (SIGINT/타임아웃 경로)
FAKE_TESTS_ARGV 가 있으면 받은 argv 를 그 파일에 JSON 으로 남긴다.
"""
import json
import os
import sys
import time


def prop(name, default=""):
    key = "-D%s=" % name
    for arg in sys.argv[1:]:
        if arg.startswith(key):
            return arg[len(key):]
    return default


def append(path, line):
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")


def done():
    state = os.environ.get("FAKE_STATE_DIR")
    if state:
        open(os.path.join(state, "tests-done"), "w").close()


def main():
    append(os.environ.get("FAKE_DOCKER_LOG"), "TESTS-START")
    if os.environ.get("FAKE_TESTS_ARGV"):
        with open(os.environ["FAKE_TESTS_ARGV"], "w", encoding="utf-8") as fh:
            json.dump(sys.argv[1:], fh)
    if os.environ.get("FAKE_TESTS_ENV"):          # 4c T12-c·e: 비밀이 env 로만 왔는지 (BBTG_* 만 기록)
        with open(os.environ["FAKE_TESTS_ENV"], "w", encoding="utf-8") as fh:
            json.dump({k: v for k, v in os.environ.items() if k.startswith("BBTG_")}, fh)
    mode = os.environ.get("FAKE_TESTS_MODE", "pass")
    run = prop("test.run.id", "local")
    if mode == "zero":
        print("[ERROR] No tests matching pattern \"NoSuchTest\" were executed!")
        done()
        sys.exit(1)
    if mode == "leakreg":
        append(prop("test.listener.resources"), "+kafka-group:stats-svc.T%sAAAA0001" % run)
    if mode == "hang":
        append(prop("test.listener.resources"), "+kafka-topic:page-views.T%sAAAA0001" % run)
        append(prop("test.schema.registry"), "+%s_T%sAAAA0001" % (prop("test.schema.base", "orderdb")[:40], run))
        open(os.environ["FAKE_TESTS_MARKER"], "w").close()
        time.sleep(120)
    if mode == "noisy":                                   # 지원 클래스 진단 줄 뒤에 kafka-clients 설정 덤프 같은 긴 로그
        print("bbtg ListenerLauncher BBTG_LISTENER_READY target=com.example.order.listener.StatsListener#onPageView group=stats-svc.T1 assigned=1 (4s)")
        print("bbtg RabbitProbe 장벽 대기 0.8초 queue=stock.q source=rabbitmqctl")
        for i in range(400):
            print("INFO org.apache.kafka.clients.producer.ProducerConfig - ProducerConfig values: key.serializer = StringSerializer %d" % i)
    done()
    if mode == "fail":
        print("[ERROR] Tests run: 1, Failures: 1, Errors: 0, Skipped: 0")
        sys.exit(1)
    print("[INFO] Tests run: 1, Failures: 0, Errors: 0, Skipped: 0")
    sys.exit(0)


if __name__ == "__main__":
    main()
