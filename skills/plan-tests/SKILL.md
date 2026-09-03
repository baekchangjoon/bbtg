---
name: plan-tests
description: >
  collect-key-params와 collect-test-scenarios 출력을 통합하여 필수 테스트 케이스 매핑 산출물을 자동 생성합니다.
  RED 파라미터의 모든 분기 조건(BRANCH_CONDITION, EQUALITY_CHECK)에서 분기값을 파싱하여
  각 값별로 필수 Happy Path/Invalid Input/Error Path 테스트 케이스를 도출합니다.
  산출물은 .bbtg/artifacts/test-plan/{ClassName}_{MethodName}.md에 저장되며,
  이후 테스트 코드 생성 시 이 산출물의 체크리스트를 1:1 대조하여 누락을 방지합니다.
---

# Generate Test Plan

`collect-key-params`의 파라미터 영향도 분석과 `collect-test-scenarios`의 분기 시나리오를 통합하여,
필수 테스트 케이스 매핑 산출물을 자동 생성하는 스킬입니다.

## 목적

- 파라미터 분석 결과를 테스트 케이스로 변환할 때 누락 방지
- RED 파라미터의 모든 분기값(MOBILE, M2M, BLANK, C, P, R 등)별로 필수 케이스 자동 도출
- 산출물이 체크리스트 역할 → 테스트 코드 생성 시 빠뜨리면 바로 확인 가능
- 동일 API에 대해 반복 요청해도 항상 동일한 테스트 케이스 목록 보장

## Usage

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/plan-tests/cli.py --file <SERVICE_FILE> --method <METHOD_NAME>
```

## Arguments

- `--file` (필수): Service Java 파일 경로
- `--method` (필수): 분석 대상 메서드명
- `--http-method` (선택): HTTP 메서드 오버라이드 (GET, POST, PUT, DELETE).
  생략 시 **대상 핸들러에 붙은** 매핑 어노테이션(`@GetMapping` 등,
  `@RequestMapping(method=...)` 포함)에서 자동 감지한다. Service 파일이면 그 메서드를
  호출하는 컨트롤러 핸들러를 찾아 감지하며, 실패 시 POST.
- `--output` (선택): 산출물 저장 디렉토리 (기본: `.bbtg/artifacts/test-plan`)
- `--key-params-output` (선택): `collect-key-params` 원본 JSON 저장 디렉토리
  (기본: `--output`의 형제 `key-params`). `mutate-red-params --params-json`이 이 파일을 읽는다.

## 내부 동작

1. `collect-key-params` 실행 (lib/collect-key-params/) → RED 파라미터 + 분기 조건 추출
   → 원본 JSON을 `.bbtg/artifacts/key-params/{ClassName}_{MethodName}.json`에 저장한다 (D8).
   generate-tests Step 2-B의 `mutate-red-params --params-json`이 이 경로를 참조한다.
   이때 JSON에 **감지된 `http_method`와 파라미터별 `http_name`**(컨트롤러 핸들러의
   `@RequestParam`/`@PathVariable`/`request.getParameter` 이름)을 함께 싣는다 (B4) —
   mutate-red-params는 이 값으로 요청 메서드와 실제 요청 파라미터명(예: `order_id`)을 쓴다.
2. `collect-test-scenarios` 실행 (lib/collect-test-scenarios/) → exception_paths + business_branches 추출.
   throw 분기 외에 **상태값 동등 비교 + 조기 return 분기**
   (예: `if ("CANCELLED".equals(order.get("STATUS"))) return null;`)도 Happy Path
   분기 진입 시나리오(`source=early_return`)로 낸다 (B2).
3. RED 파라미터의 BRANCH_CONDITION/EQUALITY_CHECK에서 분기값 파싱
4. 각 분기값별 필수 테스트 케이스 생성:
   - null/empty + ERROR_TRIGGER → Invalid Input
   - 각 분기값 (MOBILE, C, P, R 등) → Happy Path
   - 2개 이상 분기값이 있으면 else(기타) 경로 → Happy Path
   - DB_WHERE만 있는 파라미터 → Error Path — 조회 결과 null 검사의 **방향**을 따른다 (E1):
     `조회결과 != null → throw`(result_check=throw_if_present)는 `errorPath_{param}_duplicate`
     (데이터가 이미 존재/중복 시 예외, happy = 미존재), `== null → throw`(throw_if_absent)는
     `errorPath_{param}_noData`(데이터 미존재 시 예외, happy = 존재). 방향 정보가 없을 때만
     기존 noData 폴백("미존재 시 예외 또는 빈 응답")을 쓴다.
   - STREAM_FILTER → Error Path (필터 미통과)
5. collect-test-scenarios의 미커버 시나리오 보충
6. **DTO Bean Validation 제약 반영** (아래 참조)
7. 마크다운 산출물 저장 + JSON stdout 출력

## DTO Bean Validation 제약 반영

정적 taint 분석은 `@NotNull`/`@Size` 같은 선언적 제약을 보지 못한다. 그래서 제약만 있고
서비스 코드에 if 분기가 없는 API는 Invalid Input이 0건으로 나왔다. 이 스킬은 메서드 시그니처의
DTO 타입(및 `@Valid`로 연결된 중첩 DTO)을 찾아 필드 제약을 읽고 케이스를 생성한다.

**클래스형 DTO와 `record` DTO를 모두 지원한다 (D2).** record는 필드 선언(`private String x;`)이
없고 헤더의 컴포넌트 목록(`record Req(@NotBlank String userId, @NotNull @Min(1) Integer score)`)이
계약이므로 별도로 파싱한다. 접근제어자 기반 필드 정규식만 쓰던 시절에는 record DTO의 제약이
0건으로 잡혀 Invalid Input 계획이 통째로 비었다.

| 어노테이션 | 생성되는 케이스 |
|-----------|----------------|
| `@NotNull` | 필드 생략(null) |
| `@NotEmpty` / `@NotBlank` | 빈 값 / 공백만 |
| `@Size(min,max)` / `@Length` | max+1 길이, min-1 길이 (각 1건) |
| `@Min` / `@Max` / `@DecimalMin` / `@DecimalMax` | 경계 밖 값 |
| `@Pattern(regexp)` | 정규식 위반 값 |
| `@Email` | 이메일 형식 위반 |
| `@Positive` / `@Negative` / `@PositiveOrZero` / `@NegativeOrZero` | 부호 위반 |
| `@AssertTrue` / `@AssertFalse` | 반대 boolean |
| `@Past` / `@Future` (+`OrPresent`) | 반대 방향 날짜 |
| `@Digits(integer,…)` | 자릿수 초과 |

규칙:

- **한 케이스에는 위반을 정확히 1건만 주입한다.** 한 요청에 여러 위반을 몰아넣으면 단축평가로
  첫 조건만 검증되고 나머지는 검증되지 않은 채 통과한다.
- 각 케이스의 `case_rule` 컬럼에 근거 어노테이션이 그대로 기록된다.
- 컨트롤러 파라미터에 `@Valid`/`@Validated`가 없으면 **제약이 강제되지 않을 수 있다**는 경고가
  cross-check warnings에 추가된다. 이 경우 케이스가 통과해버리면 SUT 결함으로 보고한다.
- 기대 응답 본문은 채우지 않는다("실측 후 확정"). 프레임워크 기본 ProblemDetail 문구를 그대로
  계약으로 고정하면, SUT의 커스텀 예외 핸들러가 죽어 있는 결함을 "정상"으로 굳히게 된다.

## Output

### 산출물 파일 (Markdown)

`.bbtg/artifacts/test-plan/{ClassName}_{MethodName}.md`:

- 파라미터 영향도 요약 테이블
- 필수 테스트 케이스 목록 (Happy Path/Invalid Input/Error Path 그룹별)
- 테스트 코드 생성 시 체크리스트 (체크박스)

### stdout (JSON)

```json
{
  "class": "MblCntcProdService",
  "method": "retrieveProdInfoByTlnoStusApim",
  "artifact_path": ".bbtg/artifacts/test-plan/MblCntcProdService_retrieveProdInfoByTlnoStusApim.md",
  "key_params_path": ".bbtg/artifacts/key-params/MblCntcProdService_retrieveProdInfoByTlnoStusApim.json",
  "test_cases": [
    {
      "id": "invalidInput_missing_entrId",
      "prefix": "Invalid Input",
      "param": "entrId",
      "condition": "entrId = null/empty",
      "branch_value": "null/empty",
      "expected": "BizException",
      "source": "collect-key-params (BRANCH_CONDITION + ERROR_TRIGGER)"
    },
    {
      "id": "happyPath_svcCd_MOBILE",
      "prefix": "Happy Path",
      "param": "svcCd",
      "condition": "svcCd = MOBILE",
      "branch_value": "MOBILE",
      "expected": "분기 진입: svcCd=MOBILE 경로",
      "source": "collect-key-params (BRANCH_CONDITION/EQUALITY_CHECK)"
    }
  ],
  "summary": { "Happy Path": 8, "Invalid Input": 6, "Error Path": 3, "total": 17 }
}
```

## 산출물 활용

generate-tests.md 파이프라인에서:

1. Step 2 (Test Plan Generation) 실행 시 이 스킬 실행
2. 산출물의 체크리스트를 Step 4 (Test Code Generation)에서 1:1 대조
3. Step 5~6 (Coverage Augmentation)에서 미체크 항목 확인 → 추가 테스트 생성
