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
| `--uncovered` | ❌ | 미커버 라인 상세 분석 출력 |
| `--threshold` | ❌ | PASS/FAIL 판정 임계값 % (기본: 70) |
| `--report-dir` | ❌ | 리포트 디렉토리 (미지정 시 빌드 시스템에 따라 자동 감지) |

## Output

### 기본 모드 (--classes만)

INSTRUCTION과 BRANCH 커버리지를 병기한다. PASS/FAIL 판정은 **INSTRUCTION 기준**으로,
기존 게이트와 동일하다(BRANCH는 정보 제공용).

```
============================================================
  Coverage Analysis
============================================================

  Class Coverage (threshold: 70% — INSTRUCTION 기준)
  ──────────────────────────────────────────────────────────────────
  클래스                                   INSTR         BRANCH  판정
  ──────────────────────────────────────────────────────────────────
  SampleChgDataPgController      1540/2434 63.3%      12/40 30.0%  ❌ FAIL
  PartnerService                     12/12 100.0%         분기 없음  ✅ PASS
  DchgOpenApiService                 24/24 100.0%       2/8 25.0%  ✅ PASS

  Method Coverage (missed > 0)
  ──────────────────────────────────────────────────────────────────
  SampleChgDataPgController:
    sampleChgDataPg              1530/2424  63.1%  BR 12/40     (missed=894)

  ⚠️  커버리지 한계 경고 — TAUTOLOGY
  ──────────────────────────────────────────────────────────────────
  아래 항목은 조건 분기가 0개입니다. 분기가 없으면 happy path 1건만으로
  커버리지가 100%가 되며, '70% 이상' 게이트는 항상 참인 명제가 됩니다.
  즉 이 항목들의 100%는 테스트 충분성에 대해 아무 정보도 주지 않습니다.
  (실제 사례: 커버리지 100%인데 이벤트 발행을 제거해도 전 테스트 통과)

   • PartnerService.getPartnerSeq  INSTR 12/12 100% / 분기 0개

  → 다음 단계(필수): assess-mutation 스킬로 뮤테이션 검증을 수행하세요.

  Overall: 2/3 PASS, 1/3 FAIL
============================================================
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

합성 JaCoCo XML로 TAUTOLOGY 경고, BRANCH 병기, 종료 코드 비파괴를 검증한다.

## 워크플로우 (run-tests.md 연계)

```
Phase 1: server-coverage --stop-and-report → 리포트 생성
Phase 2: assess-coverage --classes "..." → 커버리지 판정 (+ TAUTOLOGY 경고)
Phase 3: assess-coverage --classes "..." --uncovered → 미커버 분석 → 테스트 추가
Phase 4: assess-mutation run ... → 뮤테이션 충분성 게이트 (보완)
```
