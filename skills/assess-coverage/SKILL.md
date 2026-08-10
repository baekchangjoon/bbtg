---
name: assess-coverage
description: >
  JaCoCo 커버리지 리포트(XML/HTML)를 분석하여 타겟 클래스의 커버리지 판정,
  메서드별 INSTRUCTION/BRANCH 커버리지 분석, 미커버 라인 추출을 수행하고,
  분기 0개 메서드에서 커버리지가 tautology가 되는 한계를 경고합니다.
  server-coverage 스킬이 생성한 리포트를 입력으로 사용합니다.
license: Apache-2.0
metadata:
  author: custom
  version: "1.0"
  compatibility: "Java, JaCoCo"
---

# Analyze Coverage

JaCoCo 리포트를 파싱하여 타겟 클래스의 커버리지를 분석합니다.

## 전제 조건

- `server-coverage` 스킬로 리포트가 생성된 상태
- Maven: `target/site/server-coverage/server-coverage.xml` 존재
- Gradle: `build/reports/server-coverage/server-coverage.xml` 존재
- HTML 리포트 존재 (미커버 분석 시)

## 사용법

```bash
# 1. 타겟 클래스 커버리지 판정 (PASS/FAIL)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-coverage/cli.py \
  --classes "SampleChgDataPgController,PartnerService,DchgOpenApiService"

# 2. 미커버 라인 분석 (커버리지 부족 시)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-coverage/cli.py \
  --classes "SampleChgDataPgController" --uncovered

# 3. 커스텀 임계값 (기본 70%)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-coverage/cli.py \
  --classes "SampleChgDataPgController" --threshold 60

# 4. 커스텀 리포트 경로
python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-coverage/cli.py \
  --classes "SampleChgDataPgController" \
  --report-dir build/reports/server-coverage
```

## Arguments

| 인자 | 필수 | 설명 |
|------|------|------|
| `--classes` | ✅ | 분석 대상 클래스명 (쉼표 구분, 단순 클래스명) |
| `--dependency-map` | ❌ | dependency-map 산출물(.md). 지정 시 해당 엔드포인트가 호출하는 **메서드만** 합산 |
| `--uncovered` | ❌ | 미커버 라인 상세 분석 + **미커버 3분류 슬롯** 출력 |
| `--threshold` | ❌ | PASS/FAIL 판정 임계값 % (기본: 70) |
| `--report-dir` | ❌ | 리포트 디렉토리 (미지정 시 빌드 시스템에 따라 자동 감지) |
| `--classification` | ❌ | 미커버 3분류 파일. 미분류/근거 누락이 있으면 exit 1 (아래 "미커버 3분류") |

## 산출 범위 표기 규칙 (반드시 지킬 것)

커버리지 수치는 **어느 범위로 계산했는지**를 함께 말하지 않으면 거짓말이 된다.
`--dependency-map`으로 메서드 필터를 걸면 호출되지 않는 메서드가 분모에서 빠지므로 수치가
크게 올라간다. 이 값을 "대상 클래스 커버리지"로 옮겨 적으면 실제보다 좋아 보이는 오보가 된다.

- 출력 헤더에 `산출 범위: 메서드 필터 적용 / 클래스 전체`가 항상 표시된다.
- `📋 보고용 요약` 블록이 **필터 적용 여부와 무관하게 모든 클래스에 대해** 출력된다.
  **보고서에는 이 줄을 그대로 옮겨 적는다.**
- **BRANCH 커버리지를 항상 병기**한다. LINE/INSTRUCTION만 높고 BRANCH가 낮으면 조건 분기가
  한쪽만 실행된 것이므로, 커버는 됐지만 검증되지 않은 경로가 남아 있다는 뜻이다.

### metric type 명시 규칙 (C2) — 라벨 없는 숫자는 오보다

JaCoCo의 `INSTRUCTION` / `BRANCH` / `LINE` / `METHOD`는 **서로 다른 지표**다.
실측 오보: 어떤 메서드를 "81.9%"라고 보고했는데 그건 INSTRUCTION 값이고, JaCoCo의 실제
METHOD 카운터는 **42.9%(3/7)** 였다.

- 모든 수치에 metric type을 붙여 쓴다: `create() INSTRUCTION 81.9%` (❌ `create() 81.9%`)
- 메서드별 표의 %는 **전부 INSTRUCTION**이다. "메서드 커버리지 NN%"라고만 쓰지 않는다.
- 클래스 요약에는 4개 카운터를 모두 병기한다(카운터가 없으면 `해당 없음(카운터 없음)`).

### 클래스 BRANCH 병기 규칙 (C3)

클래스 INSTRUCTION만 보고하고 **클래스 BRANCH를 빠뜨리지 않는다**.
실측: 클래스 INSTRUCTION 22.7%는 병기했으나 클래스 BRANCH `0/6`이 누락됐다.
`0/6`은 "분기 없음"이 아니라 **분기가 6개인데 하나도 안 탔다**는 뜻이므로, 두 상태를
반드시 구분해서 적는다(`분기 없음` = 카운터 자체가 없음).

### 미커버 3분류 규칙 (C1) — "도달 불가"는 기본값이 아니다

미커버를 뭉뚱그려 "블랙박스로 도달 불가"라고 적고 보강을 생략하면 실제로 채울 수 있는
커버리지가 영원히 남는다. 실측: `decrypt`의 catch 블록을 "도달 불가"로 분류해 생략했는데,
setup의 대조군 행이 이미 GCM 태그보다 짧아 복호화 500을 유도할 수 있었다.
그 **7 instruction만 채우면 68.8% FAIL → 71.8% PASS**로 판정이 뒤집혔다.

`--uncovered`를 주면 아래 3분류 슬롯이 출력된다. 셋 중 **정확히 하나**를 고르고 근거를 적는다.

| 분류 | 뜻 | 근거로 적을 것 |
|------|-----|----------------|
| `OUT_OF_SCOPE` | 이 엔드포인트의 호출 경로에 아예 없는 코드 | 그 코드를 실행시키는 엔드포인트 이름 (dependency-map으로 확인) |
| `UNREACHABLE` | 경로에는 있으나 HTTP 표면의 **어떤 입력으로도** 실행 불가 | 왜 불가한지 (상위 계층이 이미 차단, 내부 상태 조작 필요 등) |
| `MISSING_TEST` | 도달 가능한데 케이스를 아직 안 씀 | 어떤 요청/시드 데이터로 도달시킬 수 있는지 |

> ⚠️ "만들기 어렵다"는 `UNREACHABLE`이 아니라 `MISSING_TEST`다.

채운 결과를 파일로 저장하고 `--classification <파일>`로 재실행하면 기계가 검증한다.

```bash
# 1) 슬롯 출력 → 채워서 저장
python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-coverage/cli.py \
  --classes "EnvelopeCryptoService" --uncovered

# 2) 채운 분류 파일 검증 (미분류/근거 누락이면 exit 1)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-coverage/cli.py \
  --classes "EnvelopeCryptoService" --classification .bbtg/artifacts/coverage/uncovered.txt
```

분류 파일 형식 (`#`으로 시작하는 줄은 주석):

```text
EnvelopeCryptoService#decrypt = MISSING_TEST : setup 대조군 행이 GCM 태그보다 짧아 복호화 500을 유도할 수 있다
OwnerRestController#getAllOwners = OUT_OF_SCOPE : GET /api/owners 전용 핸들러라 이번 POST 경로에 없다
```

검증 규칙:
- 미커버(`missed > 0`)가 있는 **모든 클래스**에 분류가 최소 1건 있어야 한다.
- 분류 라벨은 위 3개 중 하나여야 하고, **근거가 비어 있으면 실패**한다.
- 한 클래스의 미커버를 **전부 `UNREACHABLE`로 분류하면 재확인을 요구하며 실패**한다
  (도달 불가는 기본값이 아니다).
- `--classification`을 주지 않으면 기존 게이트 동작과 종료 코드가 그대로다(비파괴).

## Output

### 기본 모드

INSTRUCTION과 BRANCH 커버리지를 병기한다. PASS/FAIL 판정은 **INSTRUCTION 기준**으로,
기존 게이트와 동일하다(BRANCH는 정보 제공용).

```
========================================================================
  Coverage Analysis
========================================================================

  산출 범위: 메서드 필터 적용 (엔드포인트가 호출하는 메서드만 합산)
  판정 지표: INSTRUCTION (threshold: 70%) — BRANCH는 참고 병기
  ──────────────────────────────────────────────────────────────────
  Class                                    INSTR      %       BRANCH      %  Status
  ──────────────────────────────────────────────────────────────────
  OrderService                           135/145  93.1%        19/26  73.1%  ✅ PASS
      ↳ 대상 메서드: createOrder
  PartnerService                           12/12 100.0%        분기 없음      -  ✅ PASS
      ↳ 대상 메서드: getPartnerSeq

  📋 보고용 요약 (metric type 명시 — 이 문장을 그대로 옮겨 적을 것)
  ──────────────────────────────────────────────────────────────────
   • OrderService 클래스 전체: INSTRUCTION 140/210 (66.7%) | BRANCH 19/38 (50.0%) | LINE 40/70 (57.1%) | METHOD 3/7 (42.9%)
     └ 메서드 필터(createOrder) 기준: INSTRUCTION 135/145 (93.1%), BRANCH 19/26 (73.1%)
   • PartnerService 클래스 전체: INSTRUCTION 12/12 (100.0%) | BRANCH 해당 없음(카운터 없음) | LINE 4/4 (100.0%) | METHOD 1/1 (100.0%)
     └ 메서드 필터(getPartnerSeq) 기준: INSTRUCTION 12/12 (100.0%), BRANCH 해당 없음(카운터 없음)

  Method Coverage (missed > 0) — 아래 %는 모두 INSTRUCTION 기준
  ──────────────────────────────────────────────────────────────────
  OrderService:
    createOrder                     INSTRUCTION  135/145    93.1%  (missed=10)  BRANCH 19/26 (73.1%)

  ⚠️  커버리지 한계 경고 — TAUTOLOGY
  ──────────────────────────────────────────────────────────────────
  아래 항목은 조건 분기가 0개입니다. 분기가 없으면 happy path 1건만으로
  커버리지가 100%가 되며, '70% 이상' 게이트는 항상 참인 명제가 됩니다.
  즉 이 항목들의 100%는 테스트 충분성에 대해 아무 정보도 주지 않습니다.
  (실제 사례: 커버리지 100%인데 이벤트 발행을 제거해도 전 테스트 통과)

   • PartnerService.getPartnerSeq  INSTR 12/12 100% / 분기 0개

  → 다음 단계(필수): assess-mutation 스킬로 뮤테이션 검증을 수행하세요.
     python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-mutation/cli.py plan \
       --file <대상 Java 파일> --method <메서드명>

  Overall: 2/2 PASS, 0/2 FAIL

  ⚠️  위 수치는 **메서드 필터 기준**입니다. 보고서에 '대상 클래스 커버리지'로
      옮겨 적지 마세요 — 클래스 전체 수치는 각 행의 '클래스 전체(참고)' 값입니다.
========================================================================
```

### 커버리지 지표의 한계

| 신호 | 의미 |
|------|------|
| INSTRUCTION 100% + 분기 없음 | **TAUTOLOGY.** 지표가 움직일 수 없으므로 충분성 정보 0. 뮤테이션 검증 필수 |
| INSTRUCTION 100% + BRANCH < 100% | 실행은 했으나 한쪽 분기만 탔다. 반대 분기 테스트 필요 |
| INSTRUCTION < 70% | 실행조차 안 된 코드가 있다. 미커버 라인 보강 우선 |

TAUTOLOGY 경고는 **경고일 뿐 PASS/FAIL 판정과 종료 코드를 바꾸지 않는다**(기존 파이프라인 비파괴).

### 미커버 분석 모드 (--uncovered)

위 출력에 추가로:

```
  Uncovered Lines: SampleChgDataPgController
  ──────────────────────────────────────────────────────
  [NC] } catch(DemoException dEx) {
  [NC] code = "6021";
  [NC] throw new ApiException(200, "API.ERROR", code);
  [PC] if (!cas_resp_code.equals("00")) {
  ...
  (NC=not covered, PC=partially covered)

  🧭 미커버 분류 슬롯 (C1 — 보강 생략 전에 반드시 채울 것)
  ──────────────────────────────────────────────────────────────────
  분류 기준 (셋 중 정확히 하나를 고르고 근거를 적는다 — '미분류' 금지)
  ...
  SampleChgDataPgController#doPost = <OUT_OF_SCOPE|UNREACHABLE|MISSING_TEST> : <근거>
```

## 자체 검증

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-coverage/selftest.py
```

합성 JaCoCo XML로 다음을 검증한다.

- **산출 범위(S9)**: 메서드 필터 적용 시 `scope`와 클래스 전체 실측치(`class_*`)가 항상 병기되는가
- **TAUTOLOGY 경고**: 분기 0개 + INSTRUCTION 100% 항목이 지목되고 후속 단계가 안내되는가
- **BRANCH 병기**와 **종료 코드 비파괴**(경고가 PASS/FAIL을 바꾸지 않음)
- **판정 집합 보존**: INSTRUCTION 0/0 클래스가 조용히 제외되어 FAIL이 PASS로 뒤집히지 않는가
- **C2 metric type 라벨**: 같은 클래스의 INSTRUCTION(22.7%)과 METHOD(42.9%)가 라벨과 함께
  구분되어 나오는가 (라벨 없는 숫자로 오보가 났던 실측 사례 재현)
- **C3 클래스 BRANCH 병기**: `0/6`이 `분기 없음`으로 뭉개지지 않는가
- **C1 미커버 3분류**: 슬롯이 출력되는가 / 미분류·근거누락·알 수 없는 라벨·전부 UNREACHABLE 이
  각각 exit 1로 막히는가 / `--classification` 미지정 시 기존 종료 코드가 그대로인가

## 워크플로우 (run-tests.md 연계)

```
Phase 1: server-coverage --stop-and-report → 리포트 생성
Phase 2: assess-coverage --classes "..." → 커버리지 판정 (+ TAUTOLOGY 경고 + 보고용 요약)
Phase 3: assess-coverage --classes "..." --uncovered → 미커버 분석 + 3분류 슬롯 → 테스트 추가
Phase 3-B: assess-coverage --classes "..." --classification <파일> → 분류 완결성 검증
Phase 4: assess-mutation run ... → 뮤테이션 충분성 게이트 (보완)
```

**보고서 작성 시 (필수)**: Phase 2의 `📋 보고용 요약` 줄을 그대로 옮겨 적고,
보강을 생략한 미커버는 Phase 3-B의 분류와 근거를 함께 적는다.
"도달 불가라서 생략" 한 줄만 적는 보고는 불합격이다.
