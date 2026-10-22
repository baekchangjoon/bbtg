"""가짜 테스트 명령 (run-scheduled-job selftest 전용, `--test-cmd` 로 넘긴다).

인자로 붙는 `-Dtest.*` 시스템 프로퍼티를 읽어 FAKE_TESTS_MODE 에 따라 행동한다.
  pass  — surefire 요약 1건 통과
  zero  — "No tests matching pattern" (선택 0건)
  leak  — 레지스트리에 `+<base>_T<run>AAAA0001` 만 쓰고 통과 (drop 누락 모의)
  hang  — `+…0001`(생성 모의)·`+…0002`(예약만)·(4b) 이 run 의 agent 설정·overlay 를 쓰고 FAKE_TESTS_MARKER 를 만든 뒤 오래 잔다 (SIGINT/타임아웃 경로)
  cfgleak — (4b) 이 run 의 agent 설정 <agent-cfg-dir>/T<run>AAAA0001.properties·overlay <overlay-dir>/T<run>AAAA0001/ 를 남기고 통과
  recleak — (4b) <run-dir>/T<run>AAAA0001.leak (기록 없는 tid 의 markLeak 표식) 을 남기고 통과
FAKE_TESTS_ARGV 가 있으면 받은 argv 를, FAKE_TESTS_ENV 가 있으면 BBTG_* 환경 변수를 그 파일에 JSON 으로 남긴다.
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


def reg(line):
    path = prop("test.schema.registry")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")


def main():
    if os.environ.get("FAKE_TESTS_ARGV"):
        with open(os.environ["FAKE_TESTS_ARGV"], "w", encoding="utf-8") as fh:
            json.dump(sys.argv[1:], fh)
    mode = os.environ.get("FAKE_TESTS_MODE", "pass")
    schema = "%s_T%s" % (prop("test.schema.base", "settledb")[:40], prop("test.run.id", "local"))
    if mode == "zero":
        print("[ERROR] No tests matching pattern \"NoSuchTest\" were executed!")
        sys.exit(1)
    if os.environ.get("FAKE_TESTS_ENV"):          # 4b: 비밀이 env 로만 왔는지 (BBTG_* 만 기록)
        with open(os.environ["FAKE_TESTS_ENV"], "w", encoding="utf-8") as fh:
            json.dump({k: v for k, v in os.environ.items() if k.startswith("BBTG_")}, fh)
    tid = "T%sAAAA0001" % prop("test.run.id", "local")
    if mode in ("cfgleak", "hang"):               # 4b: ScheduledLauncher.close() 가 agent 설정·overlay 를 지우지 못한 모의 (hang: 중단 경로 정리 확인용)
        cfg_dir, ov_dir = prop("test.scheduled.agent-cfg-dir"), prop("test.scheduled.overlay-dir")
        os.makedirs(cfg_dir, exist_ok=True)
        open(os.path.join(cfg_dir, tid + ".properties"), "w").close()
        os.makedirs(os.path.join(ov_dir, tid), exist_ok=True)
        open(os.path.join(ov_dir, tid, "job.properties"), "w").close()
    if mode == "recleak":                          # 4b: 기록 없는 tid 의 markLeak 표식 (<run-dir>/<tid>.leak)
        run_dir = prop("test.batch.run-dir")
        os.makedirs(run_dir, exist_ok=True)
        with open(os.path.join(run_dir, tid + ".leak"), "w", encoding="utf-8") as fh:
            json.dump({"tid": tid, "leak": True}, fh)
    if mode == "leak":
        reg("+" + schema + "AAAA0001")
    if mode == "hang":
        reg("+" + schema + "AAAA0001")
        reg("+" + schema + "AAAA0002")
        open(os.environ["FAKE_TESTS_MARKER"], "w").close()
        time.sleep(120)
    print("[INFO] Tests run: 1, Failures: 0, Errors: 0, Skipped: 0")
    sys.exit(0)


if __name__ == "__main__":
    main()
