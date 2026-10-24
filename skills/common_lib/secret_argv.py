#!/usr/bin/env python3
"""비밀이 없는 argv + 그 실행에만 쓸 env (4c Ruling T12-a·T12-c: 비밀번호를 어떤 argv 에도 싣지 않는다).

mysql_command(run_resources)·startup_probe·shared_sut.run_cmd 가 함께 쓴다. common_lib 안의 다른 모듈을 import 하지 않는다(순환 방지).
"""
from __future__ import annotations

import os


class SecretArgv(list):
    """비밀이 없는 argv + 그 실행에만 쓸 env(비밀) — 4c Ruling T12-a: 비밀은 어떤 argv 에도 싣지 않는다.
    `+` 로 앞뒤에 인자를 이어 붙여도 env 를 잃지 않는다(list(cmd) 처럼 복사하면 잃으므로 실행 지점은 run_env(cmd) 로 env 를 넘긴다)."""

    def __init__(self, argv=(), env=None):
        super().__init__(argv)
        self.env = dict(env or {})

    def __add__(self, other):
        return SecretArgv(list(self) + list(other), self.env)

    def __radd__(self, other):
        return SecretArgv(list(other) + list(self), self.env)


def run_env(cmd, env=None):
    """subprocess env: cmd 가 SecretArgv 이면 그 비밀 env 를 현재 환경(또는 env)에 더한 사본, 아니면 env 그대로(None = 현재 환경)."""
    extra = getattr(cmd, "env", None)
    if not extra:
        return env
    return {**(os.environ if env is None else env), **extra}


def with_args(cmd, extra) -> list:
    """cmd(list·tuple·SecretArgv) + extra — SecretArgv 의 비밀 env 를 유지한다."""
    return SecretArgv(list(cmd) + list(extra), getattr(cmd, "env", None))
