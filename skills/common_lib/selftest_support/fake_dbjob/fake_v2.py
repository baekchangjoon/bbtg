"""가짜 어댑터 fake_v2 — fake_v1 과 의미론(능력값)만 다르다(spec §4.5 표, C-I5).

recurring 이 같은 인스턴스에서 재트리거 가능(메모이즈 없음), one-time 주입 불가. 판정 차이가 kind 이름이 아니라
능력값에서 온다는 것을 보이는 대조군.
"""
from __future__ import annotations

from common_lib.dbjob_adapters.base import Capabilities
from fake_v1 import FakeV1


class FakeV2(FakeV1):
    id = "fake_v2"
    inject_runner = None

    _CAPS = {
        "fakesched.recurring": Capabilities(
            schedule="recurring", retriggerable_in_same_instance=True, supports_inject=False, data_writable={},
            trigger_steps=["nudge", "repark_after"], completion_baseline="none", first_failure_marker=None, non_target_probe=True),
        "fakesched.onetime": Capabilities(
            schedule="onetime", retriggerable_in_same_instance=True, supports_inject=False,
            data_writable={"void": True, "json": True, "custom": False},
            trigger_steps=["insert"], completion_baseline="none", first_failure_marker=None, non_target_probe=True),
    }
