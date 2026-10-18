---
description: 생성된 Black-Box 테스트 실행 + JaCoCo 커버리지 측정·보강 루프 (목표 70%+)
argument-hint: <테스트 클래스명 (생략 시 전체)>
---

bbtg 플러그인으로 Black-Box 테스트를 실행하고 커버리지를 측정하라.

대상: $ARGUMENTS

## 실행 스킬 라우팅

- `*BatchBlackBoxTest`/`*RunBlackBoxTest` → `run-batch-job`
- `*ScheduledBlackBoxTest`/`*QuartzBlackBoxTest` → `run-scheduled-job`
- `*ListenerBlackBoxTest` → `run-listener-tests`
- 혼합 선택 → `run-batch-job` → `run-scheduled-job` → `run-listener-tests` 순차 실행하고, `--server-dir`를 공유해 JaCoCo exec를 함께 머지한다. 스케줄과 리스너 러너를 함께 쓰면 `run-listener-tests --build-override`를 마지막에 실행한다(`run-scheduled-job`의 override.jar에는 `ListenerIsolationConfig`가 없다).
- 그 외 → `run-tests`

Docker 테스트 환경을 기동하고(HTTP: app + DB + WireMock, 배치: DB + WireMock + `batch` 서비스, 스케줄: DB + `scheduled`/`scheduled-inject` 서비스, 리스너: DB + Kafka/RabbitMQ + `listener`/`listener-isolated` 서비스, 모두 JaCoCo agent 포함), 테스트 실행 → 커버리지 판정 → 미달 시 테스트 보강 루프를 수행하라.
