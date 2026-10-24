#!/bin/sh
# 가짜 docker CLI (generate-scheduled-tests selftest 전용): 호출 인자를 FAKE_DOCKER_LOG 에 한 줄씩 기록한다.
# FAKE_DOCKER_CONF(셸 변수 대입 파일)가 있으면 먼저 읽는다 — 한 JVM 안에서 시나리오마다 응답을 바꾸는 NonBootProbe 묶음 실행용
if [ -n "$FAKE_DOCKER_CONF" ] && [ -f "$FAKE_DOCKER_CONF" ]; then . "$FAKE_DOCKER_CONF"; fi
echo "$@" >> "${FAKE_DOCKER_LOG:-/dev/null}"
case "$1" in
  ps) printf '%s' "$FAKE_DOCKER_PS";;
  stop) exit "${FAKE_DOCKER_STOP_EXIT:-0}";;
  rm) exit "${FAKE_DOCKER_RM_EXIT:-0}";;
  exec) exit "${FAKE_DOCKER_EXEC_EXIT:-0}";;   # listen_port 준비 확인 (docker exec <c> bash -c 'exec 3<>/dev/tcp/…')
  kill) exit "${FAKE_DOCKER_KILL_EXIT:-0}";;   # docker kill --signal=QUIT <c> (스레드 덤프)
  logs) printf '%s\n' "${FAKE_DOCKER_LOGS-Started App in 3.2 seconds (process running for 3.9)}"
    # FAKE_DOCKER_LATE_LOGS: 이번이 FAKE_DOCKER_LATE_AFTER 번째 이후 logs 호출이면 덧붙인다 (실행 끝에야 나타나는 로그 흉내)
    if [ -n "$FAKE_DOCKER_LATE_LOGS" ] && [ "$(grep -c '^logs ' "${FAKE_DOCKER_LOG:-/dev/null}" 2>/dev/null)" -ge "${FAKE_DOCKER_LATE_AFTER:-1}" ]; then
      printf '%s\n' "$FAKE_DOCKER_LATE_LOGS"
    fi;;
  inspect)   # docker inspect -f '{{.State.Status}} {{.State.ExitCode}}' <name>
    # stop 이전: FAKE_DOCKER_INSPECT(기본 "running 0"). stop 이후: FAKE_DOCKER_INSPECT_AFTER_STOP → FAKE_DOCKER_INSPECT → "exited 143"(SIGTERM 정상 종료)
    if grep -q '^stop ' "${FAKE_DOCKER_LOG:-/dev/null}" 2>/dev/null; then
      printf '%s\n' "${FAKE_DOCKER_INSPECT_AFTER_STOP:-${FAKE_DOCKER_INSPECT:-exited 143}}"
    elif [ -n "$FAKE_DOCKER_EXIT_FLAG" ] && [ -f "$FAKE_DOCKER_EXIT_FLAG" ]; then
      printf '%s\n' "exited 1"   # 4c Task 17: 프로브가 효과를 쓴 뒤 만든 표식 파일 → SUT 가 스스로 끝난 상태 흉내
    else
      printf '%s\n' "${FAKE_DOCKER_INSPECT-running 0}"
    fi;;
  compose)
    for a in "$@"; do
      case "$a" in
        run)   # `docker compose … run -d …` → 컨테이너 id 출력 후 FAKE_RUN_EXIT 로 종료
          # FAKE_DOCKER_ENV_GREP(정규식 대안 목록)이 있으면 그 이름의 자식 env 를 "ENV <이름>=<값>" 줄로 기록 (값이 argv 가 아니라 env 로 왔는지 확인)
          if [ -n "$FAKE_DOCKER_ENV_GREP" ]; then env | grep -E "^(${FAKE_DOCKER_ENV_GREP})=" | sort | sed 's/^/ENV /' >> "${FAKE_DOCKER_LOG:-/dev/null}"; fi
          echo "fakecontainer0001"
          exit "${FAKE_RUN_EXIT:-0}";;
      esac
    done;;
esac
exit 0
