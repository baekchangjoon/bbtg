---
description: 생성된 Black-Box 테스트 실행 + JaCoCo 커버리지 측정·보강 루프 (목표 70%+)
argument-hint: <테스트 클래스명 (생략 시 전체)>
---

`test-execution` 스킬(bbtg 플러그인)을 사용하여 Black-Box 테스트를 실행하고 커버리지를 측정하라.

대상: $ARGUMENTS

Docker 테스트 환경(app + DB + WireMock, JaCoCo agent 포함)을 기동하고, 테스트 실행 → 커버리지 판정 → 미달 시 테스트 보강 루프를 수행하라.
