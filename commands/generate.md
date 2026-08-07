---
description: 대상 Controller/API에 대한 Black-Box Integration Test 생성 (테스트 코드 + SQL + WireMock 스텁)
argument-hint: <Controller 파일 경로 또는 API 설명>
---

`test-generation` 스킬(bbtg 플러그인)을 사용하여 다음 대상에 대한 Black-Box API Integration Test를 생성하라.

대상: $ARGUMENTS

스킬의 Step 0 → 6 파이프라인을 순서대로 수행하고, 테스트 코드·setup/teardown SQL·WireMock 스텁을 함께 산출하라.
