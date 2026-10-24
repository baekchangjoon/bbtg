#!/bin/sh
# 가짜 docker CLI (run-scheduled-job selftest 전용). 모든 호출 인자를 FAKE_DOCKER_LOG 에 한 줄로 기록한다.
#   compose … config            → FAKE_COMPOSE_JSON 파일 내용 (없으면 exit 14)
#   compose … up|build|down     → exit 0
#   compose … exec … mysql …    → stderr FAKE_MYSQL_ERR, stdout FAKE_MYSQL_ROWS, exit FAKE_MYSQL_EXIT (stdin 은 읽지 않는다)
#                                 ShedLock 대조 UPDATE(locked_at = '2000-01-01…') 뒤에는 FAKE_MYSQL_ROWS_RESET 을 출력 (FAKE_STATE_DIR 필요)
#   compose … run -d …          → 컨테이너 id 1줄
#   compose … run …             → FAKE_RUN_LINES 줄("line N password=hunter2") + BBTG_INVOKE 줄(FAKE_INVOKE_LINE, 미설정 시 OK 줄) → exit FAKE_RUN_EXIT
#   logs                        → FAKE_LOGS_LINE (기본 "Started App in 4.2 seconds …")
#   inspect                     → Status 형식이면 "running 0", 아니면 "false"
#   ps                          → FAKE_DOCKER_PS, rm → FAKE_DOCKER_RM_EXIT, stop → 0
echo "$@" >> "${FAKE_DOCKER_LOG:-/dev/null}"
if [ -n "$FAKE_DOCKER_ENV_LOG" ] && [ -n "$MYSQL_PWD" ]; then echo "MYSQL_PWD=$MYSQL_PWD" >> "$FAKE_DOCKER_ENV_LOG"; fi   # 4c T12-c: 비밀번호가 env 로 왔는지
case "$1" in
  ps) printf '%s' "$FAKE_DOCKER_PS"; exit 0;;
  rm) exit "${FAKE_DOCKER_RM_EXIT:-0}";;
  stop) exit 0;;
  logs) echo "${FAKE_LOGS_LINE-Started App in 4.2 seconds (process running for 5.1)}"; exit 0;;
  inspect)
    case "$*" in
      *Status*) echo "running 0";;
      *) echo "false";;
    esac
    exit 0;;
  compose)
    for a in "$@"; do
      case "$a" in
        config)
          if [ -n "$FAKE_COMPOSE_JSON" ] && [ -f "$FAKE_COMPOSE_JSON" ]; then cat "$FAKE_COMPOSE_JSON"; exit 0; fi
          echo "fake compose: no config" >&2; exit 14;;
        up|build|down) exit 0;;
        exec)
          if [ -n "$FAKE_MYSQL_ERR" ]; then echo "$FAKE_MYSQL_ERR" >&2; fi
          case "$*" in
            *"locked_at = '2000-01-01"*) [ -n "$FAKE_STATE_DIR" ] && : > "$FAKE_STATE_DIR/shedlock-reset";;
          esac
          if [ -n "$FAKE_STATE_DIR" ] && [ -f "$FAKE_STATE_DIR/shedlock-reset" ] && [ -n "${FAKE_MYSQL_ROWS_RESET+x}" ]; then
            printf '%s' "$FAKE_MYSQL_ROWS_RESET"
          else
            printf '%s' "$FAKE_MYSQL_ROWS"
          fi
          exit "${FAKE_MYSQL_EXIT:-0}";;
        run)
          case " $* " in
            *" -d "*) echo "fakecid0001"; exit 0;;
          esac
          i=1
          while [ "$i" -le "${FAKE_RUN_LINES:-0}" ]; do echo "line $i password=hunter2"; i=$((i + 1)); done
          if [ -z "${FAKE_INVOKE_LINE+x}" ]; then
            echo "BBTG_INVOKE target=none result=OK durationMs=0"
          elif [ -n "$FAKE_INVOKE_LINE" ]; then
            echo "$FAKE_INVOKE_LINE"
          fi
          exit "${FAKE_RUN_EXIT:-0}";;
      esac
    done;;
esac
exit 0
