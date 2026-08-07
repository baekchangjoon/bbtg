---
name: assess-coverage
description: >
  JaCoCo 커버리지 리포트(XML/HTML)를 분석하여 타겟 클래스의 커버리지 판정,
  메서드별 커버리지 분석, 미커버 라인 추출을 수행합니다.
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

```
============================================================
  Coverage Analysis
============================================================

  Class Coverage (threshold: 70%)
  ──────────────────────────────────────────────────────
  SampleChgDataPgController  1540/2434  63.3%  ❌ FAIL
  PartnerService                 12/12   100.0%  ✅ PASS
  DchgOpenApiService             24/24   100.0%  ✅ PASS

  Method Coverage (missed > 0)
  ──────────────────────────────────────────────────────
  SampleChgDataPgController:
    sampleChgDataPg  1530/2424  63.1%  (missed=894)

  Overall: 2/3 PASS, 1/3 FAIL
============================================================
```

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

## 워크플로우 (run-tests.md 연계)

```
Phase 2: server-coverage --stop-and-report → 리포트 생성
Phase 3: assess-coverage --classes "..." → 커버리지 판정
Phase 4: assess-coverage --classes "..." --uncovered → 미커버 분석 → 테스트 추가
```
