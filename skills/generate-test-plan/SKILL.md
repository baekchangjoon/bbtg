---
name: generate-test-plan
description: >
  extract-key-params와 extract-test-scenarios 출력을 통합하여 필수 테스트 케이스 매핑 산출물을 자동 생성합니다.
  RED 파라미터의 모든 분기 조건(BRANCH_CONDITION, EQUALITY_CHECK)에서 분기값을 파싱하여
  각 값별로 필수 NTC/VTC/ATC 테스트 케이스를 도출합니다.
  산출물은 .bbtg/artifacts/test-plan/{ClassName}_{MethodName}.md에 저장되며,
  이후 테스트 코드 생성 시 이 산출물의 체크리스트를 1:1 대조하여 누락을 방지합니다.
---

# Generate Test Plan

`extract-key-params`의 파라미터 영향도 분석과 `extract-test-scenarios`의 분기 시나리오를 통합하여,
필수 테스트 케이스 매핑 산출물을 자동 생성하는 스킬입니다.

## 목적

- 파라미터 분석 결과를 테스트 케이스로 변환할 때 누락 방지
- RED 파라미터의 모든 분기값(MOBILE, M2M, BLANK, C, P, R 등)별로 필수 케이스 자동 도출
- 산출물이 체크리스트 역할 → 테스트 코드 생성 시 빠뜨리면 바로 확인 가능
- 동일 API에 대해 반복 요청해도 항상 동일한 테스트 케이스 목록 보장

## Usage

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/generate-test-plan/main.py --file <SERVICE_FILE> --method <METHOD_NAME>
```

## Arguments

- `--file` (필수): Service Java 파일 경로
- `--method` (필수): 분석 대상 메서드명
- `--output` (선택): 산출물 저장 디렉토리 (기본: `.bbtg/artifacts/test-plan`)

## 내부 동작

1. `extract-key-params` 실행 (lib/extract-key-params/) → RED 파라미터 + 분기 조건 추출
2. `extract-test-scenarios` 실행 (lib/extract-test-scenarios/) → exception_paths + business_branches 추출
3. RED 파라미터의 BRANCH_CONDITION/EQUALITY_CHECK에서 분기값 파싱
4. 각 분기값별 필수 테스트 케이스 생성:
   - null/empty + ERROR_TRIGGER → VTC
   - 각 분기값 (MOBILE, C, P, R 등) → NTC
   - 2개 이상 분기값이 있으면 else(기타) 경로 → NTC
   - DB_WHERE만 있는 파라미터 → ATC (데이터 미존재)
   - STREAM_FILTER → ATC (필터 미통과)
5. extract-test-scenarios의 미커버 시나리오 보충
6. 마크다운 산출물 저장 + JSON stdout 출력

## Output

### 산출물 파일 (Markdown)

`.bbtg/artifacts/test-plan/{ClassName}_{MethodName}.md`:

- 파라미터 영향도 요약 테이블
- 필수 테스트 케이스 목록 (NTC/VTC/ATC 그룹별)
- 테스트 코드 생성 시 체크리스트 (체크박스)

### stdout (JSON)

```json
{
  "class": "MblCntcProdService",
  "method": "retrieveProdInfoByTlnoStusApim",
  "artifact_path": ".bbtg/artifacts/test-plan/MblCntcProdService_retrieveProdInfoByTlnoStusApim.md",
  "test_cases": [
    {
      "id": "VTC_missing_entrId",
      "prefix": "VTC",
      "param": "entrId",
      "condition": "entrId = null/empty",
      "branch_value": "null/empty",
      "expected": "BizException",
      "source": "extract-key-params (BRANCH_CONDITION + ERROR_TRIGGER)"
    },
    {
      "id": "NTC_svcCd_MOBILE",
      "prefix": "NTC",
      "param": "svcCd",
      "condition": "svcCd = MOBILE",
      "branch_value": "MOBILE",
      "expected": "분기 진입: svcCd=MOBILE 경로",
      "source": "extract-key-params (BRANCH_CONDITION/EQUALITY_CHECK)"
    }
  ],
  "summary": { "NTC": 8, "VTC": 6, "ATC": 3, "total": 17 }
}
```

## 산출물 활용

test-generation.md 파이프라인에서:

1. Step 2 (Test Plan Generation) 실행 시 이 스킬 실행
2. 산출물의 체크리스트를 Step 4 (Test Code Generation)에서 1:1 대조
3. Step 5~6 (Coverage Augmentation)에서 미체크 항목 확인 → 추가 테스트 생성
