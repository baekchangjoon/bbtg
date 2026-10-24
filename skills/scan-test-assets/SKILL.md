---
name: scan-test-assets
description: >
  대상 저장소에 이미 존재하는 테스트 자산을 정적으로 스캔한다.
  기존 테스트 클래스/메서드가 커버하는 엔드포인트(HTTP method + path)와 기대 상태 코드,
  공용 지원 클래스(abstract 베이스, *Support), 태그·네이밍 규약(@Tag 상속 포함),
  Gradle/Maven 빌드 태스크의 include/exclude 필터를 수집하고,
  각 테스트 클래스가 어느 빌드 태스크에서 실제로 선택되는지를 예측한다.
  산출물은 .bbtg/artifacts/test-assets/scan.json 에 저장되며,
  generate-tests 파이프라인의 Step 0.5에서 중복 생성 방지·지원 클래스 재사용·규약 준수의 근거가 된다.
---

# Scan Test Assets

테스트를 **생성하기 전에** 대상 저장소에 이미 무엇이 있는지 파악하는 스킬이다.

## 왜 필요한가

실제 회귀에서 확인된 세 가지 실패가 이 스킬의 존재 이유다 (상세: `docs/design/existing-test-asset-scan.md`).

1. 이미 있는 공용 지원 클래스(`ApiBlackBoxTestSupport`)를 못 보고 JDBC·로그인 플럼빙 ~150줄을 복붙했다.
2. 저장소 규약인 `@Tag("blackbox")`를 붙이지 않아 `./gradlew blackboxTest`가 **0건을 선택하고 green**을
   반환했다(공허한 green). 반대로 `./gradlew test`는 인프라 없이 33건을 실행해 깨졌다.
3. 기존 테스트가 이미 커버하던 분기를 5/6 중복 생성했다.

## Usage

```bash
# 1) 프로젝트 전체 스캔 (프로젝트당 1회, 산출물 저장)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/scan-test-assets/cli.py --path .

# 2) 특정 엔드포인트에 대한 기존 커버리지 질의
python3 "$CLAUDE_PLUGIN_ROOT"/skills/scan-test-assets/cli.py --path . \
  --endpoint "POST /api/owners"

# 3) 계획 케이스를 기존 커버리지와 대조해 duplicate/partial/new 판정
python3 "$CLAUDE_PLUGIN_ROOT"/skills/scan-test-assets/cli.py --path . \
  --check-duplicate .bbtg/artifacts/test-plan/cases.json

# 4) 생성한 테스트가 목표 빌드 태스크에서 실제로 선택되는지 검증 (exit 0/1)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/scan-test-assets/cli.py --path . \
  --verify-selection ApiOwnersBlackBoxIT --task blackboxTest
```

## 자체 회귀 테스트

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/scan-test-assets/selftest.py
```

리뷰에서 발견된 결함의 재현 케이스를 고정해 둔 회귀 스위트다. 이 스킬을 수정하면 반드시 실행한다.

## Arguments

- `--path` (필수): 프로젝트 루트
- `--test-root` (선택, 반복 가능): 테스트 소스 루트. 미지정 시 `src/test/java`,
  `src/it/java`, `src/integration-test/java` 등을 자동 탐지
- `--endpoint` (선택): `"POST /api/owners"` 또는 `"/api/owners"` 형태. 주면 `query` 블록을 추가로 산출
- `--entry` (선택, `--endpoint`와 상호 배타): `"batch settlementJob"`, `"runner PurgeRunner"`, `"scheduled <FQN#method>"`(예: `scheduled com.example.settle.schedule.SettleScheduler#settleDaily`), `"quartz <group.name>"`(예: `quartz settle.nightly`), `"listener <FQN#method>"`(예: `listener com.example.order.listener.OrderEventListener#onOrderCreated`), `"dbjob <lib>:<id>"`(예: `dbjob jobrunr:settle-daily`; lib 은 소문자). `"resident <FQN#method>"`(F6a), 4b `"quartz <SCHED_NAME>/<group>.<name>"`(예: `quartz settleScheduler/settle.settleJob`)·`"executor <FQN>#<method>@<k>"`(예: `executor com.example.jx.Main#main@5`). 4b 선택자는 `.bbtg/artifacts/batch-map` 의 저장 `pascal_name` 으로 `<pascal_name>ScheduledBlackBoxTest` 를 찾는다(클래스명을 다시 만들지 않는다 — batch-map 이 없으면 오류). 4c `"cron <main FQN>#<method>@<k>"`(F9, 예 `cron com.example.cu.ReportMain#settle@2`)도 저장 `pascal_name` 을 쓰며, 상주형(`resident`)이면 `<pascal_name>ScheduledBlackBoxTest`, 1회 실행형(`terminating`)이면 `<pascal_name>BatchBlackBoxTest` 를 찾는다. batch/runner 는 `BatchLauncher.launch(`를 쓰는 기존 배치 테스트를, scheduled/quartz/listener/dbjob 은 테스트 클래스명(`<Class><Method>ScheduledBlackBoxTest` / `<Group><Name>QuartzBlackBoxTest` / `<Class><Method>ListenerBlackBoxTest` / `<Pascal(lib-id)>DbJobBlackBoxTest`, 예 `JobrunrSettleDailyDbJobBlackBoxTest`)의 단어 경계 일치로 기존 테스트를 찾아 `query` 블록(`existing`, `covered_signatures`, `verdict`)을 산출
- `--check-duplicate` (선택): 계획 케이스 JSON 경로. 3단 중복 판정을 수행해
  `duplicate`/`partial`/`new` 를 산출한다. 입력 형식은 리스트 또는 `{"cases": [...]}`이며
  각 항목은 `{"case_id", "http_method", "path", "query_keys"?, "expected_status"}`
- `--verify-selection` (선택): 클래스 FQN / 클래스명 / 파일 경로(`.java` 포함 가능). 그 클래스가
  빌드 태스크에서 선택되면 exit 0, 아니면 exit 1(사유와 remedy 출력), 판정 불가면 exit 2.
  단순 클래스명이 여러 패키지에 중복되면 exit 2 + 후보 목록을 낸다(조용히 첫 번째를 고르지 않는다).
  **항상 저장소를 다시 스캔한다** — 캐시된 `scan.json`을 쓰지 않으므로 방금 생성한 클래스도 검증된다
- `--task` (선택): `--verify-selection` 대상 태스크. `gradle:blackboxTest` 같은 id 또는 `blackboxTest`
  같은 이름. 생략하면 추론된 블랙박스 태스크를 쓴다
- `--output` (선택): 산출물 디렉토리 (기본 `.bbtg/artifacts/test-assets`)
- `--no-save` (선택): 파일을 저장하지 않고 stdout으로만 출력

## Output

`.bbtg/artifacts/test-assets/scan.json` (stdout에도 동일 JSON).

주요 필드:

| 필드 | 내용 |
|------|------|
| `build.systems` / `build.tasks[]` | `gradle`/`maven` 감지 결과와 태스크별 `include_tags`/`exclude_tags`/`include_patterns`/`exclude_patterns`. 태스크는 `gradle:test`, `maven:test@blackbox` 형태의 고유 `id`를 갖는다 |
| `conventions.class_suffixes` / `conventions.tags` | 클래스명 접미사·태그 사용 빈도 |
| `conventions.blackbox` | 추론된 블랙박스 규약: `task`/`task_id`, `required_tags`, `recommended_class_suffix`, `recommended_package` |
| `support_classes[]` | 재사용 후보. `visibility`, `is_abstract`, `tags`, `reusable_members`, `subclass_count`, `black_box_safe`(내부 프로덕션 import·`@SpringBootTest`·`@MockBean` 등이 없는가) |
| `test_classes[]` | `effective_tags`(superclass 상속 반영) + `tag_sources`, `selected_by`/`not_selected_by`, `in_process`(=`@SpringBootTest` 계열), 메서드별 `endpoints`/`expected_status`/`signatures`/`intent_tokens` |
| `endpoint_coverage` | `"GET /api/owners/{}"` → 이를 커버하는 (클래스, 메서드, 상태코드, `certain`, `intent_tokens') 목록 |
| `query` | `--endpoint` 질의 결과: `covered_signatures`, `support_class_recommendation`, `convention_requirement`, `verdict` |
| `warnings` | 공허한 green 위험 경고 등 |

## 중복 판정 규칙 (`--check-duplicate` 가 코드로 수행)

계획된 테스트 케이스 1건을 `endpoint_coverage`와 대조해 다음 3단으로 판정한다.
**확신이 없으면 생성한다** — 조용한 커버리지 구멍(오탐)이 중복 생성(미탐)보다 훨씬 비싸기 때문이다.

1. **후보 축소** — `"{METHOD} {canonical_path}"` 키가 일치하는 항목만 후보. 후보가 없으면 `new`(생성).
2. **서명 비교** — `"{METHOD} {canonical_path}?{정렬된 쿼리키}#{상태코드}"` 가 일치하는 후보만 남긴다.
3. **의도 일치 + 1:1 매칭** — 남은 후보 중 계획 케이스 ID의 **변별 토큰**이 후보의 변별 토큰과 맞는
   것이 정확히 하나이고, 그 후보의 `certain`이 `true`일 때만 `duplicate`.
   하나의 기존 메서드는 최대 하나의 계획 케이스만 소비한다(이미 소비된 후보는 제외).

**변별 토큰**: 메서드명/`@DisplayName`의 토큰에서 **엔드포인트에서 파생되는 토큰**
(경로 세그먼트 + 단복수 변형 + HTTP 메서드 동의어: POST→create/add/register…)과
무의미한 수식어(success, valid, ok…)를 뺀 나머지. `POST /api/owners` 의 모든 시나리오는
이름에 `create`/`owner` 를 갖기 때문에, 그것으로 의도를 판정하면 정상 생성 케이스와
경계 길이 케이스가 같은 것으로 오인된다. 양쪽 다 변별 토큰이 없으면 일치로 보고,
한쪽만 가지면 서로 다른 시나리오로 본다(→ 생성).

| 판정 | 조건 | 생성기 동작 |
|------|------|-------------|
| `duplicate` | 3단계까지 모두 통과 | 생성하지 않고 클래스 Javadoc `Existing coverage:` 에 `{FQN}#{method}` 로 명시 |
| `partial` | 서명은 맞지만 `certain=false`이거나 의도 토큰이 안 겹치거나 후보가 여럿 | **생성한다.** 메서드 Javadoc에 `Similar existing test: {FQN}#{method}` |
| `new` | 후보 없음 | 생성한다 |

`duplicate`로 생략한 케이스는 반드시 클래스 Javadoc과 테스트 플랜 대조 리포트 양쪽에 남긴다.
표기 없이 누락하는 것은 금지한다.

## 지원 클래스 재사용 규칙

- `black_box_safe: true` 이고 `subclass_count > 0` 인 지원 클래스를 우선 재사용한다.
- **생성 클래스를 지원 클래스와 같은 패키지에 둔다.** 그러면 `import` 문이 필요 없으므로
  bbtg의 "내부 클래스 import 금지" 규칙 및 `check-test-code` 검증과 충돌하지 않는다.
  `visibility: package-private` 인 경우에는 같은 패키지가 **필수**다.
- 지원 클래스가 이미 제공하는 것(base URI 설정, 인증 토큰, 커넥션 풀, `@ExtendWith`)을 다시 만들지 않는다.
- `black_box_safe: false` 이면 재사용하지 않고, 그 사유를 리포트에 남긴다.

## 한계

- 정적 분석이다. 헬퍼로 감싼 HTTP 호출이나 런타임 조립 경로는 추출되지 않으며, 그 경우 미탐(=중복 생성)
  방향으로 실패한다.
- 경로 세그먼트 정규화는 숫자/UUID/`{var}`/인코딩 문자만 `{}` 로 바꾼다. `/api/owners/abc` 같은
  문자열 변조 케이스는 별도 키로 남아 커버리지 맵이 분절될 수 있다(역시 안전한 방향).
- 한 메서드가 여러 엔드포인트를 호출하면 서명이 교차곱으로 생성되지만, 그 경우 `certain=false`가 되어
  `duplicate` 판정에 쓰이지 않는다.
- `selected_by` 예측은 **보조 수단**이다. Gradle Kotlin DSL의 동적 필터, JUnit 태그 표현식,
  Maven property 치환은 완전히 해석하지 못한다. 최종 확인은 실제 빌드 실행으로 한다
  (`generate-tests` Step 6-0).
- 단일 모듈 스캔이다. 멀티모듈은 모듈별로 실행한다.
- 주석(`//`, `/* */`)은 제거한 뒤 분석하므로 주석 처리된 코드는 잡히지 않는다. 다만 Java
  텍스트 블록(`"""`)은 일반 문자열로 오인할 수 있어, 그 구간의 추출이 부정확할 수 있다.
