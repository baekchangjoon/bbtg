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
| `--uncovered` | ❌ | 미커버 라인 상세 분석 출력 |
| `--threshold` | ❌ | PASS/FAIL 판정 임계값 % (기본: 70) |
| `--report-dir` | ❌ | 리포트 디렉토리 (미지정 시 빌드 시스템에 따라 자동 감지) |

## 산출 범위 표기 규칙 (반드시 지킬 것)

커버리지 수치는 **어느 범위로 계산했는지**를 함께 말하지 않으면 거짓말이 된다.
`--dependency-map`으로 메서드 필터를 걸면 호출되지 않는 메서드가 분모에서 빠지므로 수치가
크게 올라간다. 이 값을 "대상 클래스 커버리지"로 옮겨 적으면 실제보다 좋아 보이는 오보가 된다.

- 출력 헤더에 `산출 범위: 메서드 필터 적용 / 클래스 전체`가 항상 표시된다.
- 필터를 건 행에는 `↳ 클래스 전체(참고)` 줄이 함께 출력된다. **보고서에는 두 값을 모두 적거나,
  최소한 어느 범위인지 명시**한다.
- **BRANCH 커버리지를 항상 병기**한다. LINE/INSTRUCTION만 높고 BRANCH가 낮으면 조건 분기가
  한쪽만 실행된 것이므로, 커버는 됐지만 검증되지 않은 경로가 남아 있다는 뜻이다.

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
      ↳ 클래스 전체(참고): INSTRUCTION 140/210 (66.7%), BRANCH 19/38 (50.0%)
  PartnerService                           12/12 100.0%        분기 없음      -  ✅ PASS
      ↳ 대상 메서드: getPartnerSeq
      ↳ 클래스 전체(참고): INSTRUCTION 12/12 (100.0%), BRANCH 분기 없음

  Method Coverage (missed > 0)
  ──────────────────────────────────────────────────────────────────
  OrderService:
    createOrder                     135/145    93.1%  (missed=10)  BRANCH 19/26 (73.1%)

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

## 워크플로우 (run-tests.md 연계)

```
Phase 1: server-coverage --stop-and-report → 리포트 생성
Phase 2: assess-coverage --classes "..." → 커버리지 판정 (+ TAUTOLOGY 경고)
Phase 3: assess-coverage --classes "..." --uncovered → 미커버 분석 → 테스트 추가
Phase 4: assess-mutation run ... → 뮤테이션 충분성 게이트 (보완)
```
