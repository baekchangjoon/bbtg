"""런타임 판정의 기동 패턴 정본 (spec §3.5) — boot·spring·registry 가 같은 객체를 import 한다(동점 판정과 점수 판정이 어긋나지 않게).

- BOOT_RUN: Boot 기동(SpringApplication.run / new SpringApplicationBuilder(..) / new SpringApplication(..) — spec §18 E-13).
- NONBOOT_CTX_NEW: 비 Boot 컨텍스트 생성. 컨텍스트 이름은 forms 레지스트리의 F2 신호(`contexts`)에 GenericApplicationContext 를 더한 것이다
  (registry 동점 판정 쪽의 기존 동작이 정본 — spring 점수 판정이 따라온다). 캡처 그룹 1 = 컨텍스트 단순명.
"""
from __future__ import annotations

import re

from common_lib import forms

BOOT_RUN = re.compile(r"\bSpringApplication\s*\.\s*run\s*\(|\bnew\s+SpringApplicationBuilder\s*\(|\bnew\s+SpringApplication\s*\(")
GENERIC_CONTEXT = "GenericApplicationContext"
NONBOOT_CONTEXTS = tuple(forms.signal("F2", "contexts")) + (GENERIC_CONTEXT,)
NONBOOT_CTX_NEW = re.compile(r"\bnew\s+(%s)\s*\(" % "|".join(NONBOOT_CONTEXTS))
