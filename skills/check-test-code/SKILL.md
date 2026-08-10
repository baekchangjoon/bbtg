---
name: check-test-code
description: 생성된 블랙박스 테스트 코드(.java)와 관련 리소스(WireMock JSON, SQL)를 정적 검증합니다. 금지 키워드(@MockBean, stubFor 등), 내부 클래스 import, WireMock JSON 유효성, 병렬 활성화 설정을 자동 검사합니다.
---

# check-test-code

테스트 코드 생성 후, 빌드/실행 전에 정적 검증을 수행하는 1차 방어선입니다.

## 검증 항목

1. 금지 키워드 검사: `@MockBean`, `@Mock`, `@InjectMocks`, `mockStatic`, `MockedConstruction`, `stubFor(`, `@SpringBootTest`, `@Autowired` 등
2. 내부 클래스 import 검사: `import com.example.demo.*` 패턴 탐지
3. WireMock JSON 매핑 검증: 유효한 JSON + `request`/`response` 키 존재
4. SQL 파일 존재 확인: setup/teardown SQL 파일 유무
5. 병렬 활성화 검증: `@Execution(CONCURRENT)` 존재 + `src/test/resources/junit-platform.properties`에 `junit.jupiter.execution.parallel.enabled=true` 부재 → 경고 (조용한 순차 실행 방지)
6. **항상 참인 단언 검사**: `size() >= 0`, `assertTrue(true)`, 리터럴 `assertNotNull` 등
   **컨텍스트와 무관하게** 구조적으로 실패할 수 없는 단언만 위반으로 처리
7. **SQL 스코프/내용 검사**:
   - teardown이 WHERE 없이 `DELETE`/`UPDATE`하거나 `TRUNCATE`를 쓰면 위반
   - `DELETE ... WHERE a = '${KEY}' OR status = 'X'`처럼 **최상위 OR 항이 이 테스트의
     `${PLACEHOLDER}`로 한정되지 않으면** 위반 (도메인 값 전역 삭제 = 스코프 격리 위반)
   - setup SQL에 `INSERT`가 하나도 없으면 위반 (시드 0건 → 조회 단언이 공허)

## 검사 범위: 실행 코드만 (주석/Javadoc 제외) — D3

금지 키워드·내부 import·항상 참 단언 검사는 **주석 본문을 제외한 소스**에 대해 수행한다.
Step 0.5는 "기존 자산이 in-process(`@SpringBootTest` / MockMvc)라 재사용하지 않는다"는 판정
근거를 Javadoc에 남기라고 요구하는데, 주석까지 검사하면 그 설명 한 줄로 exit 1이 나서
두 지침이 정면 충돌했다.

- `//` 줄 주석, `/* */`·`/** */` 블록 주석(Javadoc)의 본문은 검사하지 않는다.
- **문자열 리터럴은 그대로 검사한다.** 리터럴 안의 `//`·`/*`를 주석으로 오인해 그 뒤 실제 코드를
  날려버리면 진짜 위반을 놓치기 때문이다(텍스트 블록 `"""..."""` 포함).

## 경고(warnings) — 실패 처리하지 않는 항목

정적으로 유효성을 단정할 수 없는 항목은 `violations`가 아니라 `warnings`로 보고하고
exit code에 영향을 주지 않는다. 사람이 판단해야 하는 항목이다.

- `assertFalse(rs.next())` **+ 선행 `next()` 소비 있음**: 조회 술어가 PK/unique면 DB가 유일성을
  이미 보장하므로 공허하고, non-unique 키면 중복 INSERT를 잡는 **유효한** cardinality 단언이다.
  술어 컬럼의 유일성은 소스만으로 알 수 없으므로 경고로만 남긴다.
  (선행 `next()` 없이 쓰인 `assertFalse(rs.next())`는 "행 없음/삭제됨" 검증이므로 경고도 없다.)

## SQL 파싱 정확도

`WHERE`/`OR` 판정은 **문자열 리터럴 밖 + 괄호 depth 0**에서만 이뤄진다.

- `WHERE id = '${ID}' AND (status='A' OR status='B')` → 괄호 안 OR은 상위 AND로 한정되므로 정상
- `DELETE ... WHERE x IN (SELECT ... WHERE a OR b) AND id = '${ID}'` → 서브쿼리 WHERE가 아니라
  **바깥 WHERE**를 검사
- 탭/개행으로 구분된 `WHERE`도 인식하며, 문자열 안의 `;`은 문장 분리에 쓰이지 않는다

## 사용법

```bash
# Java 파일만 검증
python3 "$CLAUDE_PLUGIN_ROOT"/skills/check-test-code/cli.py \
  --java-file src/test/java/.../ControllerBlackBoxTest.java

# 전체 리소스 검증
python3 "$CLAUDE_PLUGIN_ROOT"/skills/check-test-code/cli.py \
  --java-file src/test/java/.../ControllerBlackBoxTest.java \
  --wiremock-dir src/test/resources/wiremock \
  --sql-dir src/test/resources/sql
```

## 출력

```json
{
  "valid": false,
  "java_file": "src/test/java/.../Test.java",
  "violations": [
    "금지 키워드 발견: @MockBean",
    "내부 클래스 import 금지: import com.example.demo.api.service.XxxService;"
  ],
  "warnings": [
    "[warn] assertFalse(rs.next()): 선행 rs.next() 소비가 있는 cardinality 단언입니다. …"
  ]
}
```

`warnings`는 exit code에 영향을 주지 않는다 (`valid`는 `violations`만으로 결정된다).

## 셀프테스트

```bash
python3 skills/check-test-code/selftest.py     # 이 스킬만
python3 tests/run_selftests.py                 # 전체 스킬
```

## Exit Code

| Code | 의미 |
|------|------|
| 0 | 검증 통과 |
| 1 | 검증 실패 (위반 사항 존재) |
