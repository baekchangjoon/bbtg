# 기존 테스트 자산 스캔 (Existing Test Asset Scan) 설계

- 상태: 설계 확정 + 구현 완료 (같은 커밋에 동반) — 3-벤더 design-doc 리뷰 반영 후 개정
- 대상 산출물: `skills/scan-test-assets/` (SKILL.md + cli.py), `skills/generate-tests/SKILL.md`
  Step 0.5 / Step 4 생성 규칙 / Step 5-B / Step 6-0 연결
- 작성일: 2026-08-10
- **근거 저장소(재현용)**: 본 문서가 인용하는 petclinic 사례는 bbtg 저장소 내부가 아니라 회귀 산출물
  사본이다. 검증 시 그 사본을 읽기 전용으로 지정해야 REQ-001~REQ-009, REQ-011을 재현할 수 있다
  (검증 당시 경로: `<scratchpad>/reg-petclinic`, 대상 파일:
  `build.gradle`, `pom.xml`, `src/test/java/.../api/{ApiBlackBoxTestSupport,OwnerApiBlackBoxIT,PerTestCoverageExtension}.java`,
  `src/test/java/.../blackbox/{ApiOwnersBlackBoxTest,ApiOwnersByIdBlackBoxTest}.java`).

---

## 1. 배경과 문제 정의

4개 실제 프로젝트에 bbtg 파이프라인을 회귀 적용한 뒤 수행한 독립 감사에서, **대상 저장소에 이미
존재하는 테스트 자산을 파이프라인이 전혀 인지하지 못한다**는 사실이 확인됐다. 증상은 세 가지로
나뉘며, 그중 하나는 "테스트가 통과했다"는 잘못된 신호를 만들어 낸다.

### 증거 1 — 공용 지원 클래스를 무시하고 플럼빙을 복붙

`spring-petclinic` 저장소에는 이미 다음이 존재했다.

- `src/test/java/.../api/ApiBlackBoxTestSupport.java` — `@Tag("blackbox")`, 스레드 안전한 토큰
  캐싱(`cachedToken`, lock 1회 획득), REST Assured 커넥션 풀 설정, `authenticated()` 헬퍼를 제공하는
  package-private abstract 베이스 클래스
- `src/test/java/.../api/PerTestCoverageExtension.java` — `@ExtendWith`로 베이스에 부착된 per-test
  커버리지 라우팅 확장
- `src/test/java/.../api/OwnerApiBlackBoxIT.java` — `/api/owners` 계열 엔드포인트를 이미 커버하는
  블랙박스 테스트

bbtg는 이를 인지하지 못하고 `src/test/java/.../blackbox/` 패키지에 별도 하네스를 만들면서, JDBC
연결·로그인 토큰 획득·SQL 템플릿 실행 플럼빙 약 150줄을 `ApiOwnersBlackBoxTest`와
`ApiOwnersByIdBlackBoxTest` 두 클래스에 각각 복붙했다.

### 증거 2 — 태그 규약 미준수로 "공허한 green" (가장 심각)

petclinic의 빌드 필터는 다음과 같다.

`build.gradle`:

```groovy
test {
  useJUnitPlatform {
    excludeTags 'blackbox'          // ← 태그 없는 클래스는 여기서 "선택된다"
  }
}

tasks.register('blackboxTest', Test) {
  useJUnitPlatform {
    includeTags 'blackbox'          // ← 태그 없는 클래스는 여기서 "0건 선택"
  }
}
```

`pom.xml`(surefire 기본 + `blackbox` 프로파일):

```xml
<!-- 기본 -->
<excludedGroups>blackbox</excludedGroups>
<!-- profile: blackbox -->
<groups>blackbox</groups>
<includes><include>**/*IT.java</include></includes>
```

bbtg가 생성한 `ApiOwnersBlackBoxTest`에는 `@Tag("blackbox")`가 없고 클래스명 접미사도 `IT`가 아니다.
그 결과:

- `./gradlew blackboxTest` → **0건 선택 후 green** (아무것도 검증하지 않았는데 성공으로 보인다)
- `./gradlew test` → 서버·DB 인프라 없이 33건이 실행되어 **깨진다** (블랙박스 테스트가 단위 테스트
  런에 섞여 들어감)
- `./mvnw test -Pblackbox` → `<groups>blackbox</groups>` + `**/*IT.java` 이중 필터로 역시 0건

즉 규약 미준수는 단순한 스타일 문제가 아니라 **검증 신호를 무효화**한다. 이것이 이 스캔 단계를
도입하는 1순위 근거다.

### 증거 3 — 기존 커버리지와 중복 생성

`graph-rag`의 order-service에서는 기존 `OrderExpressApiTest`가 이미 커버하던 분기 6개 중 5개를
bbtg가 다시 생성했다. 산출물은 컴파일·실행 모두 성공하지만, CI 시간과 유지보수 대상이 중복만큼
늘어난다.

---

## 2. 목표 / 비목표

### 목표

1. 테스트 생성 **이전에** 대상 저장소의 기존 테스트 자산을 정적으로 스캔하여 기계가 읽을 수 있는
   산출물로 남긴다.
2. 생성기가 그 산출물을 근거로 (a) 중복 시나리오를 생략하거나 "기존 커버"로 명시 표기하고,
   (b) 기존 공용 지원 클래스를 재사용하고, (c) 저장소의 태그·네이밍 규약을 따르게 한다.
3. 생성한 테스트가 **실제로 목표 빌드 태스크에 선택되는지**를 정적 예측 + 실행 확인 두 단계로
   검증하는 절차를 파이프라인에 넣어 증거 2의 재발을 막는다.

### 비목표

- 기존 테스트의 **품질 평가·리팩터링·삭제**는 하지 않는다. 스캔은 **소스와 기존 테스트 자산을
  수정하지 않는다**(파일시스템 무변경이라는 뜻은 아니다 — 산출물 `scan.json` 하나는
  `--output` 디렉토리에 쓴다. `--no-save`를 주면 stdout으로만 출력하며, 디렉토리 생성/쓰기가
  실패하면 그 사실이 그대로 오류로 드러난다).
- 커버리지 도구(JaCoCo) 기반 동적 커버리지 측정은 이 단계의 범위가 아니다(그것은 `run-tests` /
  `server-coverage` / `assess-coverage`의 역할). 이 스캔은 **소스 정적 분석**만 수행한다.
- Java 외 언어(Kotlin/Groovy 테스트 DSL)의 본문 파싱은 범위 밖이다. 다만 빌드 파일은
  `build.gradle.kts`도 읽는다.
- 기존 테스트를 수정하지 않는다. 규약 불일치가 발견돼도 보고만 한다.

---

## 3. 스캔 대상

| # | 대상 | 추출 항목 | 근거 |
|---|------|-----------|------|
| 1 | 테스트 클래스/메서드 | FQN, 파일 경로, `extends`, 클래스/메서드 어노테이션, `@DisplayName`, 메서드 본문 | 중복 판정·규약 추론의 원자료 |
| 2 | 커버 엔드포인트 | 메서드 본문에서 (HTTP method, path) 추출 — REST Assured / MockMvc / TestRestTemplate / WebTestClient | 중복 판정 1차 필터 |
| 3 | 기대 상태 코드 | `statusCode(200)`, `status().isNotFound()`, `assertEquals(404, ...)` 등 | 시나리오 분류(2차 비교) |
| 4 | 공용 지원 클래스 | abstract 베이스, `*Support`/`*Base`/`Abstract*`, 테스트 클래스가 실제로 `extends`하는 클래스 | 재사용 대상 |
| 5 | 태그·네이밍 규약 | `@Tag` 값(상속 포함), 클래스명 접미사 분포(`IT`/`Test`/`Tests`/`ITCase`), 패키지 분포 | 규약 준수 |
| 6 | 빌드 태스크 필터 | Gradle `useJUnitPlatform { includeTags/excludeTags }`, `include`/`exclude` 패턴, `Test` 타입 태스크 등록 / Maven surefire·failsafe `<groups>`, `<excludedGroups>`, `<includes>`, `<excludes>` (프로파일 포함) | 선택 여부 예측 |

### 3.1 태그 상속 (중요)

petclinic의 `@Tag("blackbox")`는 **베이스 클래스에만** 달려 있고 `OwnerApiBlackBoxIT`에는 없다.
JUnit 5는 클래스 레벨 `@Tag`를 상속하므로, **effective tag는 superclass 체인을 따라 합집합으로
계산**해야 한다. 클래스에 붙은 태그만 보면 petclinic 전체가 "태그 없음"으로 오판된다.

### 3.2 경로 상수 해석 (중요)

bbtg가 생성한 테스트는 `private static final String API_PATH = "/api/owners";` 후 `.post(API_PATH)`를
쓴다. 리터럴만 찾으면 자기 산출물조차 인식하지 못하므로, 클래스 내 `static final String` 상수를
수집해 식별자를 치환한다. 해석 불가능한 연결(`API_PATH + "/" + id`)의 미해석 부분은 `{}`
플레이스홀더로 축약한다.

---

## 4. 중복 판정 기준 (핵심 설계 결정)

### 4.1 선택지

| 안 | 판정 단위 | 오탐(있는데 없다고 잘못 판정 → 중복 생성) | 미탐 방향의 사고 |
|----|-----------|--------------------------------------------|------------------|
| A. 엔드포인트 단위 | (HTTP method, 정규화 path)가 겹치면 중복 | 낮음 | **높음/치명적** — `GET /api/owners` happy path 1건이 있다는 이유로 invalid input·401·404 케이스까지 전부 생략 → 조용한 커버리지 구멍 |
| B. 시나리오/분기 단위 | 케이스 의미까지 비교해야 중복 | 높음 — 네이밍이 다르면(`listingOwnersRequiresAuthentication` vs `errorPath_unauthorized_noToken`) 같은 시나리오를 못 알아봄 → 중복 생성 | 낮음 |
| C. **하이브리드 (채택)** | 엔드포인트로 후보를 좁히고, 후보 안에서 시나리오 서명으로 세부 비교 | 중간 | 낮음 |

### 4.2 결정: **C — 2단 하이브리드. 단, 비대칭 임계값을 둔다.**

**비용 비대칭이 결정 근거다.**

- **오탐(false "duplicate")의 비용**: 실제로는 커버되지 않은 시나리오를 "이미 있음"으로 처리해
  생성하지 않는다. 결과는 **아무도 모르는 커버리지 구멍**이며, 증거 2의 "공허한 green"과 정확히
  같은 부류의 실패다 — 겉으로 드러나는 신호가 없다.
- **미탐(false "new")의 비용**: 중복 테스트 1건이 더 생긴다. CI 시간과 유지보수가 늘지만
  **눈에 보이고, 리뷰에서 잡히며, 사후 삭제가 가능**하다. 증거 3(5/6 중복)의 비용이 이쪽이다.

따라서 순수 A안(엔드포인트 단위)은 **채택 불가**다. 오탐 비용이 가장 큰 쪽으로 편향돼 있다.
순수 B안은 정적 분석만으로는 신뢰도가 낮다(의미 비교를 텍스트로 해야 한다).

C안을 다음 규칙으로 구체화한다.

**1단계 — 엔드포인트 후보 축소 (coarse).**
정규화 키 `"{HTTP_METHOD} {canonical_path}"`로 후보를 뽑는다. 정규화 규칙:

- 쿼리스트링 분리: `/api/owners?lastName=Davis` → path `/api/owners`, query `[lastName]`
- 가변 세그먼트 통일: `{id}`, `{ownerId}`, 순수 숫자(`1`, `99999`), UUID 형태 → 모두 `{}`
- 즉 `/api/owners/1`, `/api/owners/{id}`, `/api/owners/{ownerId}` → `GET /api/owners/{}`

이 단계에서 후보가 0이면 **중복 없음(`new`)** 으로 확정하고 2단계를 생략한다.

**2단계 — 시나리오 서명 비교 (fine).**
후보 메서드마다 다음 서명을 만든다.

```
scenario_signature = "{HTTP_METHOD} {canonical_path}?{정렬된 쿼리 키}#{expected_status}"
scenario_class     = happy_path | invalid_input | error_path   (status로부터 도출)
```

`scenario_class` 매핑: 2xx → `happy_path`, 400/415/422 → `invalid_input`,
401/403 → `error_path`(하위 `unauthorized`), 404/409/5xx → `error_path`.

> **쿼리 키를 서명에 포함하는 이유**: 이를 빼면 `GET /api/owners`(전체 조회)와
> `GET /api/owners?lastName=Davis`(조건 검색)가 같은 서명이 되어, 검색 시나리오가 전체 조회로
> 덮여 사라진다. 쿼리 키는 경로의 쿼리스트링과 체인 상의 `queryParam("k", ...)` 호출에서 수집한다.

**3단계 — 의도 일치 + 1:1 매칭 (가장 중요).**

서명 일치만으로는 부족하다. **같은 (method, path, status)를 공유하는 서로 다른 시나리오가 실제로
존재하기 때문이다.** 회귀 산출물 `ApiOwnersBlackBoxTest` 하나만 봐도 `POST /api/owners#201`을
공유하는 시나리오가 3건(정상 생성 / 경계 길이 / 특수문자 저장), `POST /api/owners#500`을 공유하는
시나리오가 3건(EMPTY / WHITE_SPACE / overflow)이다. 서명만으로 `duplicate`를 선언하면, 기존
`OwnerApiBlackBoxIT#createOwner`(201 단일값) 하나 때문에 새로 계획된 201 케이스 전부가 조용히
사라진다 — §4.2가 가장 비싸다고 규정한 그 실패다.

따라서 `duplicate` 선언에는 서명 일치에 더해 **의도 일치**와 **1:1 소비**를 요구한다.

- **의도 토큰**: 메서드명과 `@DisplayName`을 camelCase/snake_case 분해 → 소문자화 → 불용어
  (`test`, `api`, `happypath`, `invalidinput`, `errorpath`, `ntc`/`vtc`/`atc`, `success`,
  `valid` 등) 제거. 스캔 산출물이 각 기존 메서드에 대해 `intent_tokens[]` 로 제공한다.
- **변별 토큰(discriminating tokens)**: 의도 토큰에서 **엔드포인트에서 파생되는 토큰**을 뺀 나머지.
  엔드포인트 파생 토큰 = 경로 세그먼트 토큰(+단복수 변형) ∪ HTTP 메서드 동의어
  (POST → create/add/register/insert/save/submit, GET → get/list/find/fetch/…).
  **이것이 없으면 판정이 무너진다**: `POST /api/owners` 의 모든 시나리오는 이름에 `create`·`owner`
  를 갖기 때문에, 정상 생성 케이스가 경계 길이 케이스와 "의도 일치"로 오인된다.
- **의도 일치**: 양쪽 변별 토큰이 모두 비어 있으면(둘 다 '기본 시나리오') 일치. 한쪽만 비어 있으면
  불일치(서로 다른 시나리오). 둘 다 있으면 교집합이 있어야 일치.
- **1:1 소비**: 하나의 기존 메서드는 최대 하나의 계획 케이스만 소비한다. 이미 소비된 후보는
  다음 케이스의 후보에서 제외한다.

이 3단 판정은 **`cli.py --check-duplicate <plan.json>` 으로 코드화**되어 있다. 산문 지시로
LLM에 위임하면 "이미 소비된 후보" 같은 상태 추적이 매 케이스 수동이 되고, 판정이 재현되지 않아
회귀로 고정할 수도 없다. 코드화한 덕분에 §8의 수용 기준을 `selftest.py` 로 고정할 수 있다.

계획된 케이스 1건에 대한 최종 판정:

| 판정 | 조건 | 생성기 동작 |
|------|------|-------------|
| `duplicate` | 서명 일치 + 후보의 `status_certain == true` + 의도 토큰이 겹치는 미소비 후보가 **정확히 하나** | **생성하지 않고**, 생성 클래스 Javadoc의 `Existing coverage:` 블록에 `{signature} <- {FQN}#{method}` 로 명시 표기 |
| `partial` | 서명은 맞지만 `status_certain == false`(예: `anyOf(is(401), is(403))`)이거나, 의도 토큰이 안 겹치거나, 조건을 만족하는 후보가 **둘 이상**이거나, 후보가 이미 소비됨 | **생성한다.** 메서드 Javadoc에 `Similar existing test: {FQN}#{method}` 를 남긴다 |
| `new` | 1단계 후보 자체가 없음 | 생성한다 |

`partial`을 "생성한다" 쪽에 몰아둔 것이 비대칭 임계값의 실체다. **확신이 없으면 생성한다**(미탐 허용),
확신이 있을 때만 생략한다(오탐 회피).

> 한 메서드가 여러 엔드포인트를 호출하면 (엔드포인트 × 상태코드) 교차곱으로 실재하지 않는 서명이
> 생길 수 있다. 그 경우 스캔이 `status_certain = false` 로 표시하므로 `duplicate` 판정에 쓰이지 않는다.

### 4.3 판정 결과는 절대 조용히 버리지 않는다

`duplicate`로 생략된 케이스는 다음 **두 곳 모두**에 남긴다. 사람이 "왜 이 케이스가 없지?"를 5초 안에
확인할 수 있어야 오탐이 사고로 커지지 않는다.

1. **생성된 테스트 클래스의 Javadoc** — 클래스 선언 바로 위:

   ```java
   /**
    * Existing coverage (scan-test-assets):
    *   GET /api/owners/{}#200 <- org.springframework.samples.petclinic.api.OwnerApiBlackBoxIT#getOwnerById
    *   GET /api/owners/{}#404 <- ...OwnerApiBlackBoxIT#getMissingOwnerReturns404
    */
   ```

2. **테스트 플랜 대조 리포트** — Step 2에서 각 계획 케이스에 판정을 붙여둔다. 항목 형태:
   `{case_id, endpoint, expected_status, verdict, matched_fqn, matched_method}`.

`skipped_cases[]`는 **스캔 산출물(`scan.json`)의 필드가 아니다.** 스캔은 저장소 상태만 기술하고,
계획 케이스와의 대조는 Step 2/Step 4(생성기)의 책임이기 때문이다.

계획된 케이스가 **전부** `duplicate`이면 새 테스트 클래스를 만들지 않고, 기존 커버 목록만 보고한다
(빈 클래스를 만들지 않는다).

---

## 5. 산출물 스키마

경로: `.bbtg/artifacts/test-assets/scan.json` (stdout에도 동일 JSON 출력)

```jsonc
{
  "schema_version": "1.0",
  "project_root": "/abs/path",
  "test_roots": ["src/test/java"],

  "build": {
    // petclinic 처럼 두 빌드 파일이 공존할 수 있으므로 systems 는 배열이다.
    // system 은 사람이 읽기 위한 요약 문자열("gradle" | "maven" | "gradle+maven" | "unknown").
    "system": "gradle+maven",
    "systems": ["gradle", "maven"],
    "tasks": [
      {
        "id": "gradle:test",               // 이름이 겹칠 수 있어 id 를 부여 (선택 결과의 키)
        "name": "test",
        "kind": "gradle-test",             // gradle-test | surefire | failsafe
        "profile": null,                    // maven 프로파일 id (있을 때)
        "include_tags": [], "exclude_tags": ["blackbox"],
        "include_patterns": [], "exclude_patterns": [],
        "source": "build.gradle"
      },
      { "id": "gradle:blackboxTest", "name": "blackboxTest", "kind": "gradle-test",
        "include_tags": ["blackbox"], "exclude_tags": [],
        "include_patterns": [], "exclude_patterns": [], "source": "build.gradle" },
      { "id": "maven:test", "name": "test", "kind": "surefire", "profile": null,
        "include_tags": [], "exclude_tags": ["blackbox"],
        "include_patterns": [], "exclude_patterns": [], "source": "pom.xml" },
      { "id": "maven:test@blackbox", "name": "test@blackbox", "kind": "surefire",
        "profile": "blackbox", "include_tags": ["blackbox"], "exclude_tags": [],
        "include_patterns": ["**/*IT.java"], "exclude_patterns": [], "source": "pom.xml" }
    ],
    "warnings": []
  },

  "conventions": {
    "class_suffixes": { "IT": 7, "Tests": 15, "Test": 4 },
    "tags": { "blackbox": 7 },
    "blackbox": {                           // 블랙박스 규약 추론 결과 (없으면 null)
      "task": "blackboxTest",
      "task_id": "gradle:blackboxTest",
      "equivalent_tasks": ["maven:test@blackbox"],
      "required_tags": ["blackbox"],
      "recommended_class_suffix": "IT",
      "recommended_package": "org.springframework.samples.petclinic.api",
      "member_classes": ["OwnerApiBlackBoxIT", "..."],
      "evidence": ["build.gradle: blackboxTest includeTags ['blackbox']"]
    }
  },

  "support_classes": [
    {
      "name": "ApiBlackBoxTestSupport",
      "fqn": "org.springframework.samples.petclinic.api.ApiBlackBoxTestSupport",
      "path": "src/test/java/.../ApiBlackBoxTestSupport.java",
      "package": "org.springframework.samples.petclinic.api",
      "visibility": "package-private",      // 같은 패키지에 생성해야 상속 가능
      "is_abstract": true,
      "tags": ["blackbox"],
      "extensions": ["PerTestCoverageExtension"],
      "reusable_members": [
        // 실제 소스 기준: authenticated() 는 protected **인스턴스** 메서드다(static 아님).
        {"name": "authenticated", "return_type": "RequestSpecification",
         "parameters": [], "modifiers": ["protected"]},
        {"name": "authToken", "return_type": "String", "parameters": [], "modifiers": ["protected", "static"]}
      ],
      "black_box_safe": true,               // 내부 프로덕션 클래스 import / @SpringBootTest / @MockBean 없음
      "black_box_violations": [],
      "subclass_count": 7
    }
  ],

  "test_classes": [
    {
      "name": "OwnerApiBlackBoxIT",
      "fqn": "...", "path": "...", "package": "...",
      "extends": "ApiBlackBoxTestSupport",
      "declared_tags": [],
      "effective_tags": ["blackbox"],
      "all_tags": ["blackbox"],              // 클래스 상속 태그 ∪ 메서드 레벨 태그 (선택 예측에 사용)
      "tag_sources": {"blackbox": "ApiBlackBoxTestSupport"},
      "selected_by": ["gradle:blackboxTest", "maven:test@blackbox"],   // 정적 예측 (태스크 id)
      "not_selected_by": ["gradle:test", "maven:test"],
      "selection_reasons": {"gradle:test": "excludeTags ['blackbox'] 에 해당"},
      "http_style": "restassured",
      "in_process": false,                   // @SpringBootTest 계열이면 true (블랙박스 규약 대상 아님)
      "in_process_markers": [],
      "methods": [
        {
          "name": "getOwnerById",
          "display_name": "GET /api/owners/1 returns George Franklin and his pets",
          "intent_tokens": ["franklin", "george", "get", "owner", "owners", "pets"],
          "endpoints": [{"http_method": "GET", "path": "/api/owners/{}",
                         "raw_path": "/api/owners/{id}", "query_keys": []}],
          "expected_status": [200],
          "status_certain": true,            // 다중 매처(anyOf)이거나 상태코드가 여럿이면 false
          "scenario_class": "happy_path",
          "signatures": ["GET /api/owners/{}#200"]
        }
      ]
    }
  ],

  "endpoint_coverage": {
    "GET /api/owners/{}": [
      {"class": "OwnerApiBlackBoxIT", "fqn": "...", "method": "getOwnerById",
       "status": 200, "scenario_class": "happy_path", "certain": true,
       "query_keys": [], "intent_tokens": ["franklin", "george", "owner", "pets"]}
    ]
  },

  "query": {                                 // --endpoint 를 준 경우에만
    "requested": "POST /api/owners",
    "canonical": "POST /api/owners",
    "existing": [ /* endpoint_coverage 항목과 동형 */ ],
    "covered_signatures": ["POST /api/owners#201"],
    "covered_scenario_classes": ["happy_path"],
    "support_class_recommendation": {"fqn": "...", "package": "...", "visibility": "package-private"},
    "convention_requirement": {"tags": ["blackbox"], "class_suffix": "IT",
                               "verify_task": "blackboxTest"},
    "verdict": "existing_coverage_found"     // existing_coverage_found | no_existing_coverage
  },

  "warnings": ["ApiOwnersBlackBoxTest: 'blackbox' 태그 없음 — blackboxTest 태스크에서 선택되지 않음"]
}
```

`selected_by` / `not_selected_by` 예측 규칙:

- 패턴 필터: Ant 스타일(`**/*IT.java`, `**/*IT.class`)을 정규식으로 변환해 파일 경로·클래스명에 적용.
  패턴이 비어 있으면 도구 기본값을 적용한다 — surefire 기본 `**/Test*.java`, `**/*Test.java`,
  `**/*Tests.java`, `**/*TestCase.java`; failsafe 기본 `**/IT*.java`, `**/*IT.java`, `**/*ITCase.java`;
  Gradle `Test` 태스크 기본은 전체.
- 태그 필터: `include_tags`가 비어있지 않으면 `all_tags`와 교집합이 있어야 선택(JUnit 시맨틱스).
  `exclude_tags`와 교집합이 있으면 제외.
  > 선택 판정은 "교집합"이지만 §7(c)의 생성 규칙은 `required_tags`를 **전부** 붙이라고 요구한다.
  > 모순이 아니라 안전 마진이다 — 전부 붙이면 어느 태스크 조합에서도 선택되고, 저장소가 나중에
  > 태그 필터를 좁혀도 깨지지 않는다.
- 판정 단위는 **클래스**다. 메서드마다 다른 태그를 붙인 클래스의 부분 선택은 표현하지 않는다
  (그래서 `all_tags`에 메서드 태그를 합쳐 "선택 안 됨"을 과대보고하지 않는 쪽으로 편향시켰다).

### 5.1 `conventions.blackbox` 추론 알고리즘

빈도가 아니라 **빌드 필터를 최우선 근거**로 삼는다.

1. `include_tags`가 비어있지 않은 태스크만 후보로 둔다. 없으면 2로 간다.
2. 후보를 `(이름/태그 힌트, 태그 사용 클래스 수)` 로 정렬해 1개를 고른다. 이름/태그 힌트는
   `blackbox`, `black-box`, `e2e`, `integration`, `it`, `api` 중 하나를 포함하는지 여부다.
   동률이면 태그를 쓰는 클래스가 많은 쪽, 그래도 동률이면 태스크 id 사전순(결정성 확보).
3. `required_tags` = 선택된 태스크의 `include_tags`.
   `recommended_class_suffix` / `recommended_package` = 그 태그를 가진 클래스들의 최빈 접미사/패키지
   (동률이면 사전순). 그런 클래스가 없으면 전체 테스트 클래스의 최빈값으로 폴백한다.
4. 같은 `include_tags`를 갖는 다른 태스크(예: Maven 프로파일)는 `equivalent_tasks`에 넣는다.
5. `include_tags` 태스크가 하나도 없고 failsafe 플러그인만 있으면
   `{required_tags: [], recommended_class_suffix: "IT"}` 로 둔다.
6. 위 어느 것도 아니면 `blackbox: null`. 이 경우 생성기는 규약을 강제하지 않고, **근거가 없다는
   사실을 사용자에게 보고**한다(임의 값을 지어내지 않는다).

---

## 6. 파이프라인 연결 지점

`generate-tests` 파이프라인에 **Step 0.5 — 기존 테스트 자산 스캔**을 신설한다.

```
Pre-Step (환경)
Step 0    Dependency Tree 산출물 확인 (Fast Path)
Step 0.5  ▶ 기존 테스트 자산 스캔  (scan-test-assets)      ← 신설
Step 1    Project Environment Discovery (inspect-stack)
Step 2    Test Plan Generation (plan-tests)
Step 2-B  Invalid Input Mutation Plan
Step 3    Parallel Analysis (Auth / External / DB)
Step 4    Test Code Generation          ← 스캔 결과를 소비 (중복 생략·재사용·규약)
Step 5    Test Code Validation          (check-test-code)
Step 5-B  ▶ 빌드 선택 여부 정적 검증  (--verify-selection)      ← 신설
Step 6    Test Execution
Step 6-0  ▶ 빌드 선택 여부 실행 확인  (실제 빌드 태스크)         ← 신설
```

**Step 0 뒤 / Step 1 앞**에 두는 이유:

- 스캔은 dependency-map처럼 **프로젝트 단위 1회 실행 + 엔드포인트 단위 질의**의 성격을 갖는다.
  Step 0의 fast-path 판단과 같은 층이다.
- Step 2(`plan-tests`)보다 **앞**이어야 계획 단계에서 이미 중복 케이스에 표식을 달 수 있다.
  Step 4에서 처음 알게 되면 그때는 이미 계획 대조 체크리스트가 오염돼 있다.
- 규약(태그/접미사/패키지)은 Step 4의 클래스 헤더를 쓰는 시점에 필요하므로, 그보다 앞이면 충분하다.

산출물은 프로젝트당 1회 생성 후 재사용하며, 엔드포인트별 질의는 `--endpoint` 인자로 같은 스캔을
재사용한다(캐시 파일이 있으면 재파싱을 생략).

**캐시 staleness는 의도적으로 허용한다.** 한 세션에서 엔드포인트 A→B를 순차 처리할 때, A에서 생성한
테스트는 B의 스캔 캐시에 반영되지 않는다. 이 누락은 §4.2의 비용 모델상 "중복 생성"(값싼 실패)
방향이므로 허용한다. 정확도가 필요하면 엔드포인트마다 전체 스캔을 다시 돌린다.

**단, `--verify-selection` 은 캐시를 쓰지 않는다.** Step 4에서 방금 만든 클래스를 검증해야 하므로
항상 저장소를 다시 파싱한다. 캐시를 썼다면 새 클래스를 못 찾아 게이트가 항상 실패했을 것이다.

---

## 7. 생성기가 이 정보를 쓰는 방식

### (a) 중복 케이스 처리

Step 2/2-B의 계획 케이스 목록과 `endpoint_coverage`를 §4.3의 3단 판정으로 대조한다.

- `duplicate` → 테스트 메서드를 생성하지 않는다. 대신 클래스 Javadoc에 다음 블록을 남긴다.
  마커 문구는 코드 산출물이므로 영어로 고정한다(`Existing coverage:` / `Similar existing test:`).

  ```java
  /**
   * Existing coverage (scan-test-assets, .bbtg/artifacts/test-assets/scan.json):
   *   GET /api/owners/{}#200 <- org.springframework.samples.petclinic.api.OwnerApiBlackBoxIT#getOwnerById
   *   GET /api/owners/{}#404 <- ...OwnerApiBlackBoxIT#getMissingOwnerReturns404
   */
  ```

- `partial` → 생성하되 메서드 Javadoc에 `Similar existing test: {FQN}#{method}` 한 줄을 남긴다.
- 계획 산출물 대조 규칙("산출물에 있는 케이스를 빠뜨리는 것은 금지")은 **`duplicate` 표기가 있는
  경우에만 예외**로 인정한다. 표기 없는 누락은 여전히 불합격이다.
- **FQN 충돌 방지**: 생성할 클래스 FQN이 `test_classes[]`에 이미 있으면 기존 파일을 절대 덮어쓰지
  않는다. 규약 접미사를 유지한 채 대상 API를 반영한 다른 이름을 고르고(예: `OwnerApiBlackBoxIT`가
  이미 있으면 `OwnerCreateApiBlackBoxIT`), 선택한 이름을 보고에 기록한다.

### (b) 기존 공용 지원 클래스 재사용

`support_classes[]` 중 `black_box_safe: true`이고 대상 엔드포인트와 같은 계열(같은 패키지 또는 같은
태그)에 쓰이는 것이 있으면 **상속하고, 그 클래스가 제공하는 기능을 다시 구현하지 않는다.**

- **생성 클래스를 지원 클래스와 같은 패키지에 둔다**(petclinic:
  `org.springframework.samples.petclinic.api`). `visibility`가 `package-private`이면 상속을 위해
  필수이고, `public`이더라도 같은 패키지에 두면 **`import` 문이 아예 필요 없다**.
  이것이 Core Principle 1(내부 클래스 import 금지)과 `check-test-code`의 내부 패키지 import 검사를
  통과하는 방법이다 — `check-test-code`는 `import` 문만 검사하므로 규칙을 바꿀 필요가 없다.
  (다른 패키지에 두어 import가 필요해지는 배치는 선택하지 않는다.)
- 지원 클래스가 이미 제공하는 항목(base URI 설정, 인증 토큰 획득, 커넥션 풀, `@ExtendWith`)을
  생성 코드에서 중복 선언하지 않는다.
- `black_box_safe: false`(내부 프로덕션 클래스 import, `@SpringBootTest`, `@MockBean`, `@Autowired`
  포함)이면 **재사용하지 않는다.** bbtg의 Core Principle 1·3과 충돌하기 때문이다. 이 경우 재사용을
  포기한 사유를 리포트에 남긴다.
- 재사용 대상이 없으면 기존대로 자체 하네스를 생성한다.

### (c) 태그·네이밍 규약 준수

`conventions.blackbox`가 존재하면 그 값을 **강제**한다.

- `required_tags`의 모든 태그를 클래스에 붙인다(베이스 클래스를 상속해 이미 상속되는 경우는 중복
  선언하지 않는다 — `tag_sources`로 확인).
- 클래스명은 `recommended_class_suffix`를 따른다(petclinic이면 `OwnerApiBlackBoxIT`처럼 `IT`).
  기본 `*BlackBoxTest` 네이밍은 규약이 없을 때의 fallback으로 강등한다.
- 패키지는 `recommended_package`를 따른다.

### (d) 빌드 필터 선택 확인 (증거 2 재발 방지)

2단 게이트로 검증한다.

**정적 예측 (Step 5-B)** — 스캔을 `--verify-selection` 모드로 돌려, 새로 생성한 클래스가
`conventions.blackbox.task_id`의 `selected_by`에 들어오는지 확인한다. 들어오지 않으면 exit 1이며,
출력의 `remedy`(추가할 태그 / 접미사 / 패키지)를 적용해 재확인한다. 태스크 판정 불가는 exit 2.
이 모드는 **캐시를 쓰지 않고 항상 재스캔**하므로 방금 생성한 클래스가 그대로 검증된다.

**실행 확인 (Step 6-0, 테스트 본 실행 직전)** — 실제 빌드 도구로 선택 건수가 0이 아님을 확인한다.
정적 예측은 Kotlin DSL의 동적 필터·JUnit 태그 표현식·Maven property 치환을 완전히 해석하지 못하므로,
이 실행 확인이 **최종 권위**다.

```bash
# Gradle: 선택 0건이면 "No tests found for given includes" 로 실패한다
./gradlew blackboxTest --tests '*.OwnerApiBlackBoxIT'
grep -h 'tests="' build/test-results/blackboxTest/TEST-*.OwnerApiBlackBoxIT.xml

# Maven surefire (프로파일)
./mvnw test -Pblackbox -Dtest=OwnerApiBlackBoxIT
grep -h 'tests="' target/surefire-reports/TEST-*.OwnerApiBlackBoxIT.xml

# Maven failsafe
./mvnw verify -Dit.test=OwnerApiBlackBoxIT
grep -h 'tests="' target/failsafe-reports/TEST-*.OwnerApiBlackBoxIT.xml
```

- 실행 전에 해당 결과 디렉토리의 이전 XML을 지우거나, 위처럼 **파일명에 생성 클래스명을 포함**시켜
  이번 실행 결과만 보도록 한다(여러 XML이 섞여 남는 문제 방지).
- `tests="0"` 이거나 XML 자체가 없으면 **green으로 보고하지 않는다.** Step 5-B로 되돌아간다.
- `conventions.blackbox == null`(블랙박스 전용 태스크 없음)이면 이 확인을 생략하되 그 사실을 보고한다.

---

## 8. E2E / 수용 기준

이 변경은 스킬(정적 분석 CLI)이므로 최고 수준의 out-of-process 검증은 **실제 저장소를 입력으로 CLI를
실행해 산출물을 검사하는 블랙박스 실행**이다. 대상 서버가 필요 없으므로 이것이 최고 실현 가능 수준이다.

**전제조건**: Python 환경에 `tree-sitter`, `tree-sitter-java` 가 설치되어 있어야 한다. 없으면
`source_parser`가 regex 폴백으로 내려가 메서드 본문·어노테이션 추출이 열화되고, 기존 러너도 함께
실패한다(`pip install tree-sitter tree-sitter-java`).

| REQ-ID | 요구사항 | Given-When-Then | 검증 방법 |
|--------|----------|-----------------|-----------|
| REQ-001 | 기존 테스트 클래스·메서드 수집 | Given petclinic 저장소, When `cli.py --path <repo>`, Then `test_classes[]`에 `OwnerApiBlackBoxIT`가 있고 메서드 ≥ 7 | CLI 실행 + JSON 검사 |
| REQ-002 | 엔드포인트 추출·정규화 | Given `OwnerApiBlackBoxIT`, When 스캔, Then `endpoint_coverage`에 `GET /api/owners/{}`와 `GET /api/owners` 키가 있고 `/api/owners/1`과 `/api/owners/{id}`가 같은 키로 병합 | JSON 검사 |
| REQ-003 | 태그 상속 해석 | Given `@Tag("blackbox")`가 베이스에만 있는 `OwnerApiBlackBoxIT`, When 스캔, Then `effective_tags == ["blackbox"]`, `tag_sources.blackbox == "ApiBlackBoxTestSupport"` | JSON 검사 |
| REQ-004 | 공용 지원 클래스 탐지 | Given `ApiBlackBoxTestSupport`, When 스캔, Then `support_classes[]`에 포함되고 `is_abstract=true`, `visibility="package-private"`, `black_box_safe=true`, `reusable_members`에 `authenticated` 포함 | JSON 검사 |
| REQ-005 | Gradle 빌드 필터 파싱 | Given petclinic `build.gradle`, When 스캔, Then `build.tasks`에 `test`(excludeTags=blackbox)와 `blackboxTest`(includeTags=blackbox)가 있음 | JSON 검사 |
| REQ-006 | Maven 빌드 필터 파싱(프로파일 포함) | Given petclinic `pom.xml`, When 스캔, Then surefire 기본(`excludedGroups=blackbox`)과 `blackbox` 프로파일(`groups=blackbox`, `includes=**/*IT.java`)이 모두 수집됨 | JSON 검사 |
| REQ-007 | 선택 여부 예측 | Given 태그 없는 `ApiOwnersBlackBoxTest`, When 스캔, Then `not_selected_by`에 `blackboxTest`가 있고 `selected_by`에 `test`가 있으며 `warnings`에 경고가 남음 | JSON 검사 (= 증거 2의 정적 재현) |
| REQ-008 | 규약 추론 | Given petclinic, When 스캔, Then `conventions.blackbox.required_tags == ["blackbox"]`, `recommended_class_suffix == "IT"`, `task == "blackboxTest"` | JSON 검사 |
| REQ-009 | 엔드포인트 질의 | Given `--endpoint "GET /api/owners/{ownerId}"`, When 스캔, Then `query.verdict == "existing_coverage_found"`이고 `covered_signatures`에 `GET /api/owners/{}#200` 포함 | JSON 검사 |
| REQ-010 | 기존 자산이 없는 프로젝트 | Given bbtg 픽스처 `tests/springboot-mybatis`(테스트 코드 없음), When 스캔, Then exit 0, `test_classes == []`, `query.verdict == "no_existing_coverage"` (오류 아님) | CLI 실행 |
| REQ-011 | 경로 상수 해석 | Given `API_PATH` 상수를 쓰는 `ApiOwnersBlackBoxTest`, When 스캔, Then `POST /api/owners`가 엔드포인트로 추출됨 | JSON 검사 |
| REQ-012 | `--verify-selection` 게이트 | Given 태그 없는 클래스 FQN, When `--verify-selection <fqn> --task blackboxTest`, Then exit 1 + `remedy` 출력. 태그 있는 클래스면 exit 0 | exit code 검사 |
| REQ-013 | 기존 회귀 무손상 | Given tree-sitter 설치 환경, When `tests/run_tests.py` 실행, Then 기존 23건 전부 통과 유지 | 기존 러너 |
| REQ-014 | in-process 테스트 오탐 억제 | Given `@SpringBootTest` 기반 `CrashControllerIntegrationTests`, When 스캔, Then `in_process == true` 이고 "공허한 green 위험" 경고 대상이 아님 | JSON 검사 |

완료 정의 = REQ-001~REQ-017 전부 green.

| REQ-015 | 상태코드 귀속 | Given 사전조건 GET 만 `statusCode(200)` 을 갖고 대상 POST 는 DB로 검증하는 메서드, When 스캔, Then POST 엔드포인트에 상태코드가 붙지 않고 `status_certain=false` | `selftest.py` A1 |
| REQ-016 | 3단 중복 판정 | Given 기존 `createOwner`(201), When 계획 케이스 `happyPath_createOwner_maxColumnLength`(201) 대조, Then `partial`(생성) — 서명은 같지만 변별 토큰이 다르므로 | `selftest.py` D1b |
| REQ-017 | 자체 회귀 스위트 | When `skills/scan-test-assets/selftest.py` 실행, Then 전 케이스 통과 | selftest |

**회귀 자동화**: `tests/run_tests.py` 는 수정 금지 대상이므로, 이 스킬의 회귀는
`skills/scan-test-assets/selftest.py` 로 고정한다(리뷰에서 발견된 결함의 재현 케이스를 그대로 담았다).
러너에 `scan-test-assets` 빌더/체커를 등록하는 것은 여전히 후속 작업이며, 그때 기존 기대 건수 23이
증가한다.

---

## 9. 한계와 리스크

1. **정적 분석의 한계.** 헬퍼 메서드로 감싼 HTTP 호출(`callApi(path)`)이나 런타임에 조립되는 경로는
   추출되지 않는다. 이 경우 미탐(=중복 생성) 방향으로 실패하므로 §4.2의 비대칭 원칙과 일치한다.
   추출 실패는 `warnings`에 남긴다.
2. **상태 코드가 없는 테스트.** `assertEquals(expected, actual)`만 쓰는 테스트는 상태 코드를 얻지
   못해 `status_certain=false`가 되고, 결과적으로 항상 `partial`(생성)로 떨어진다. 안전한 방향이다.
3. **Groovy/Kotlin DSL 빌드 파일.** `build.gradle.kts`는 문자열 패턴으로 읽되, 동적으로 구성되는
   태스크(변수·루프로 만든 필터)는 놓칠 수 있다. 그래서 §7(d)의 **실행 확인**이 정적 예측과 별도로
   반드시 남아 있어야 한다 — 정적 예측만으로는 증거 2를 100% 막지 못한다.
4. **멀티모듈.** 초판은 `--path`가 가리키는 단일 모듈을 스캔한다. 멀티모듈은 모듈별로 실행한다.
5. **베이스 클래스 재사용이 항상 옳지는 않다.** 기존 지원 클래스가 저장소 고유 인프라(예:
   per-test 커버리지 확장)에 묶여 있으면 "테스트 코드 이식성"(Core Principle 9)과 충돌한다.
   이 설계는 **저장소 규약 준수를 이식성보다 우선**한다 — 이식성은 테스트가 실제로 실행될 때만
   의미가 있고, 증거 2는 규약 위반이 실행 자체를 무효화함을 보여준다.
6. **경로 세그먼트 정규화의 한계.** `{var}`·숫자·UUID·인코딩 문자만 `{}` 로 통일한다.
   `/api/owners/abc`(문자열 변조 케이스)는 별개 키로 남아 커버리지 맵이 분절된다. 결과는
   "기존 커버 없음 → 생성"이므로 안전한 방향이다.
7. **선택 예측은 이진값이다.** 태스크당 selected/not_selected만 표현하며 "판정 불가"는 없다.
   JUnit 태그 표현식(`includeTags 'a & !b'`), Maven property 치환, 커스텀 sourceSet, Kotlin DSL의
   동적 필터는 정확히 해석하지 못한다. 삼상태(unknown)를 도입하지 않은 것은 의도적 선택이다 —
   §7(d)의 실행 확인이 이미 최종 권위이고, 정적 단계에 unknown을 늘리면 게이트가 무력화되기 쉽다.
   대신 실행 확인을 **필수 단계로 고정**했다.
8. **Java 텍스트 블록(`"""`).** 주석 제거기는 문자열 리터럴을 보존하지만 텍스트 블록은
   일반 문자열 3개로 오인한다. 테스트에서 텍스트 블록으로 JSON 본문을 쓰는 경우 그 구간의
   경로/상태 추출이 부정확해질 수 있다 — 추출 실패 방향이므로 중복 생성(안전) 쪽으로 떨어진다.
9. **파서 확장은 필요 없다.** `source_parser.py`의 필드 추출은 `(이름, 타입)`만 주고 초기화 리터럴을
   주지 않지만, §3.2의 상수 해석은 이 스킬이 클래스 소스에 직접 정규식을 적용해 수행한다.
   공용 파서를 수정하지 않으므로 기존 스킬에 회귀 위험이 없다.
