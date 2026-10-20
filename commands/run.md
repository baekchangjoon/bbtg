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
- `*DbJobBlackBoxTest` → `run-dbjob-tests`
- 배치 실행 형태(4a): F2는 `*BatchBlackBoxTest`(`run-batch-job`이 `runtime.json`·batch-map의 `runtime`을 읽어 `jvm-props`·overlay를 붙임), F6a는 `*ScheduledBlackBoxTest`(`run-scheduled-job`, 원래 진입점 + 프로퍼티 경로). 접미사 라우팅은 위와 같다.
- 혼합 선택 → `run-batch-job` → `run-scheduled-job` → `run-listener-tests` → `run-dbjob-tests` 순차 실행하고, `--server-dir`를 공유해 JaCoCo exec를 함께 머지한다. 여러 러너를 함께 쓰면 dbjob `--build-override`를 마지막에 실행한다(`run-dbjob-tests --build-override`는 `DbJobInvokeRunner`와 함께 리스너 `ListenerIsolationConfig`도 `override.jar`에 넣으므로 세 실행기 모두 동작한다). dbjob 없이 스케줄과 리스너만 함께 쓰면 `run-listener-tests --build-override`를 마지막에 실행한다.
- 그 외 → `run-tests`

Docker 테스트 환경을 기동하고(HTTP: app + DB + WireMock, 배치: DB + WireMock + `batch` 서비스, 스케줄: DB + `scheduled`/`scheduled-inject` 서비스, 리스너: DB + Kafka/RabbitMQ + `listener`/`listener-isolated` 서비스, DB 잡: DB + WireMock + `dbjob`/`dbjob-isolated` 서비스, 모두 JaCoCo agent 포함), 테스트 실행 → 커버리지 판정 → 미달 시 테스트 보강 루프를 수행하라.
