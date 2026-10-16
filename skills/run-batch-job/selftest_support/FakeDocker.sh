#!/bin/sh
echo "$@" >> "${FAKE_DOCKER_LOG:-/dev/null}"
case "$1" in
  ps) printf '%s' "$FAKE_DOCKER_PS";;
esac
exit 0
