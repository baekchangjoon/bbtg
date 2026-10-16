---
description: 생성된 Black-Box 테스트 실행 + JaCoCo 커버리지 측정·보강 루프 (목표 70%+)
argument-hint: <테스트 클래스명 (생략 시 전체)>
---

bbtg 플러그인으로 Black-Box 테스트를 실행하고 커버리지를 측정하라.

대상: $ARGUMENTS

## 실행 스킬 라우팅

테스트 클래스명이 `*BatchBlackBoxTest`/`*RunBlackBoxTest`면 `run-batch-job` 스킬을, 그 외는 `run-tests`를 사용한다.

Docker 테스트 환경을 기동하고(HTTP: app + DB + WireMock, 배치: DB + WireMock + `batch` 서비스, 모두 JaCoCo agent 포함), 테스트 실행 → 커버리지 판정 → 미달 시 테스트 보강 루프를 수행하라.
