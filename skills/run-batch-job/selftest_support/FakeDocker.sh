#!/bin/sh
echo "$@" >> "${FAKE_DOCKER_LOG:-/dev/null}"
case "$1" in
  ps) printf '%s' "$FAKE_DOCKER_PS";;
  rm) exit "${FAKE_DOCKER_RM_EXIT:-0}";;
  compose)
    for a in "$@"; do
      case "$a" in
        config)   # `docker compose -f <file> config --format json` → FAKE_COMPOSE_JSON 파일 내용 (없으면 실패)
          if [ -n "$FAKE_COMPOSE_JSON" ] && [ -f "$FAKE_COMPOSE_JSON" ]; then cat "$FAKE_COMPOSE_JSON"; exit 0; fi
          echo "fake compose: no config" >&2; exit 14;;
        run)      # `docker compose … run …` → FAKE_RUN_LINES 줄 출력 후 FAKE_RUN_EXIT 로 종료
          i=1
          while [ "$i" -le "${FAKE_RUN_LINES:-0}" ]; do echo "line $i password=hunter2"; i=$((i + 1)); done
          exit "${FAKE_RUN_EXIT:-0}";;
      esac
    done;;
esac
exit 0
