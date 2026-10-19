"""가짜 어댑터 fake_v3 — fake_v1 에서 `non_target_probe=False` 만 다르다(사전 점검 #17, REQ-404d 용 — Task 7 이 쓴다)."""
from __future__ import annotations

from common_lib.dbjob_adapters.base import Capabilities
from fake_v1 import FakeV1


class FakeV3(FakeV1):
    id = "fake_v3"

    def capabilities(self, kind: str) -> Capabilities:
        cap = super().capabilities(kind)
        cap.non_target_probe = False
        return cap
