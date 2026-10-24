#!/bin/sh
echo "$@" >> "${FAKE_DOCKER_LOG:-/dev/null}"
if [ -n "$FAKE_DOCKER_ENV_LOG" ]; then   # 비밀이 argv 가 아니라 env 로 왔는지 보는 selftest 용
  [ -n "$MYSQL_PWD" ] && echo "MYSQL_PWD=$MYSQL_PWD" >> "$FAKE_DOCKER_ENV_LOG"
  [ -n "$JAVA_TOOL_OPTIONS" ] && echo "JAVA_TOOL_OPTIONS=$JAVA_TOOL_OPTIONS" >> "$FAKE_DOCKER_ENV_LOG"
fi
if [ -n "$FAKE_DOCKER_STDIN_LOG" ] && [ "$1" = "compose" ]; then
  for a in "$@"; do [ "$a" = "exec" ] && { cat >> "$FAKE_DOCKER_STDIN_LOG"; echo >> "$FAKE_DOCKER_STDIN_LOG"; break; }; done
fi
case "$1" in
  ps) printf '%s' "$FAKE_DOCKER_PS";;
  rm) exit "${FAKE_DOCKER_RM_EXIT:-0}";;
  compose)
    for a in "$@"; do
      case "$a" in
        config)   # `docker compose -f <file> config --format json` → FAKE_COMPOSE_JSON 파일 내용 (없으면 실패)
          if [ -n "$FAKE_COMPOSE_JSON" ] && [ -f "$FAKE_COMPOSE_JSON" ]; then cat "$FAKE_COMPOSE_JSON"; exit 0; fi
          echo "fake compose: no config" >&2; exit 14;;
        exec)     # FAKE_EXEC_EXIT 가 있으면 `compose … exec …`(mysql 등)가 그 코드로 실패한다 (4c T12: 스키마 누수 조회 실패 경로)
          if [ -n "$FAKE_EXEC_EXIT" ]; then echo "ERROR 2002 (HY000): fake exec failure" >&2; exit "$FAKE_EXEC_EXIT"; fi;;
        run)      # `docker compose … run …` → FAKE_RUN_LINES 줄 출력 후 FAKE_RUN_EXIT 로 종료
          i=1
          while [ "$i" -le "${FAKE_RUN_LINES:-0}" ]; do echo "line $i password=hunter2"; i=$((i + 1)); done
          exit "${FAKE_RUN_EXIT:-0}";;
      esac
    done;;
esac
exit 0
