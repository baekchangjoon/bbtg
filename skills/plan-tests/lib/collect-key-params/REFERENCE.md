---
name: collect-key-params
description: Java Controller 메서드의 요청 파라미터를 정적 분석하여 비즈니스 로직 영향도(🔴/🟡/⚪)를 자동 분류합니다. 전체 호출 체인(Controller → Service → 하위 메서드)을 재귀 추적하여 각 파라미터가 분기 조건, DB WHERE 조건, 에러 트리거, 단순 저장 중 어디에 해당하는지 판별합니다.
---

# Extract Key Parameters

API 요청 파라미터의 비즈니스 로직 영향도를 Taint Analysis 기반 정적 분석으로 자동 분류합니다.

## 핵심 전략

1. Focal method의 입력 파라미터에서 시작 (Taint Source)
2. getter 호출, 변수 대입, for-each 루프, 내부 메서드 호출을 통한 taint 전파
3. 분기 조건, DB 조회, 에러 트리거 등에서 tainted 변수 사용 감지
   - DB 호출은 메서드명 동사로 read/write를 구분한다: 조회(find/select/get 등)형
     호출 인자만 DB_WHERE("DB 조회 조건"), 쓰기(insert/update/delete/save 등)형
     호출 인자는 DB_WRITE("DB 저장/변경 인자")로 분류한다 (E2)
4. Enum 상수, 유틸리티 클래스, 서버 내부 생성 값은 자동 필터링

## Usage

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/plan-tests/lib/collect-key-params/cli.py --file [SERVICE_JAVA_FILE] --method [METHOD_NAME]
```

## Arguments

- `--file`: Service Java 파일 경로 (Controller가 호출하는 Service 클래스)
- `--method`: 분석 대상 메서드명

## 분류 기준

| 등급 | 의미 | 감지 패턴 |
|------|------|-----------|
| 🔴 RED | 직접 영향 | BRANCH_CONDITION, ERROR_TRIGGER, DB_WHERE, DB_WRITE, EQUALITY_CHECK, STREAM_FILTER |
| 🟡 YELLOW | 간접 영향 | OVERRIDDEN, PASSED_TO_SUBMETHODS (setter로 전달만) |
| ⚪ WHITE | 저장만 | MAPPER_ONLY (Mapper 변환 → DB 저장, 분기 없음) |

## 지원하는 파라미터 유형

- DTO 파라미터: `prodChgApimDTO.getMblProdChgEntrApimDTO().getMrktId()`
- 개별 파라미터: `String entrId`, `String svcCd` 등 primitive/String 타입
- 리스트 요소: `for (Type item : taintedList)` → `item.getXxx()` 추적
- HttpServletRequest: `request.getParameter("key")` → taint 전파
- Map.put 전파: `paramMap.put("key", request.getParameter("xxx"))` → Map을 통한 taint 추적
- request.getAttribute: `request.getAttribute("KEY")` → taint 전파

## Output (JSON)

```json
{
  "class": "MblCntcProdPrssService",
  "method": "handleProdMainApimForMvno",
  "input_params": ["prodChgApimDTO"],
  "parameters": [
    {
      "name": "mrktId",
      "accessor": "prodChgApimDTO.getMblProdChgEntrApimDTO().getMrktId()",
      "dto": "MblProdChgEntrApimDTO",
      "impact": "RED",
      "reasons": [
        {"type": "BRANCH_CONDITION", "location": "handleProdMainApimForMvno", "depth": 1, "detail": "StringUtil.isEmpty(entrInfo.getMrktId())"},
        {"type": "ERROR_TRIGGER", "location": "handleProdMainApimForMvno", "depth": 1, "detail": "nucm.err.004"},
        {"type": "EQUALITY_CHECK", "location": "handleProdMainApimForMvno", "depth": 1, "detail": "encnDTO.getMrktId().equals(entrInfo.getMrktId())"}
      ],
      "depth_used": [1],
      "test_suggestion": "에러 트리거: nucm.err.004, nucm.err.551 | 빈값/null → Invalid Input 에러 케이스 | equals 비교 → 일치/불일치 케이스",
      "also_used_in_deep_path": true,
      "java_type": "String",
      "ddl_max_length": 20,
      "has_format_constraint": false
    }
  ],
  "summary": {
    "direct_input": {"RED": 13, "YELLOW": 0, "WHITE": 0, "total": 13},
    "via_internal_transform": {"RED": 31, "YELLOW": 0, "WHITE": 0, "total": 31},
    "total": 44
  }
}
```

### DB_WHERE reason의 `result_check` (조회 결과 null 검사 방향, E1)

DB 조회 호출의 결과 변수에 null 검사 + throw 분기가 있으면 해당 DB_WHERE reason에
`result_check`를 싣는다:

- `"throw_if_present"` — `조회결과 != null → throw` (데이터가 이미 존재/중복이면 에러, happy = 미존재)
- `"throw_if_absent"` — `조회결과 == null → throw` (데이터가 없으면 에러, happy = 존재)
- 두 방향이 모두 있으면 콤마로 연결, 검사가 없으면 필드 자체를 생략

plan-tests는 이 방향으로 `errorPath_{param}_duplicate` / `errorPath_{param}_noData` 케이스의
방향을 결정한다.

### 파라미터 메타데이터 필드 (Invalid Input rule 지원)

| 필드 | 타입 | 설명 |
|------|------|------|
| `java_type` | `string \| null` | Java 타입 (String, int, Date 등). DTO getter 리턴 타입 또는 메서드 시그니처에서 추출. 추출 불가 시 null |
| `ddl_max_length` | `int \| null` | DDL의 VARCHAR(N)/CHAR(N) 길이. `.bbtg/references/*.sql`, `docker/init-db/*.sql`, `db/*.sql`에서 탐색. 매칭 불가 시 null |
| `has_format_constraint` | `bool` | 코드에서 날짜 파싱(SimpleDateFormat, LocalDate.parse) 또는 숫자 파싱(Integer.parseInt 등)이 감지되었는지 여부 |

이 메타데이터는 `mutate-red-params` 스킬에서 Invalid Input 표준 rule의 조건부 적용 판단에 사용된다.
```

## 출력 구분

- `direct_input`: API 요청에서 직접 제어 가능한 파라미터
- `via_internal_transform`: 내부 mapper 변환 후 사용되는 파라미터 (입력 DTO 필드와 이름이 같으면 매핑 가능)

## 제한사항

- 같은 클래스 내 메서드만 재귀 추적 (외부 Service 클래스 호출은 추적하지 않음)
- Mapper 변환 로직 내부는 추적하지 않음 (필드명 기반 매핑만)
- stream/lambda 내부의 복잡한 조건은 일부 누락 가능
