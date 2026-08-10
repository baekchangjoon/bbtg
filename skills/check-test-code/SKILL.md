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
6. **항상 참인 단언 검사**: `assertFalse(rs.next())`(PK 조회 후), `size() >= 0`, 리터럴 단언 등
   구조적으로 실패할 수 없는 단언 탐지
7. **SQL 스코프/내용 검사**:
   - teardown이 WHERE 없이 `DELETE`/`UPDATE`하거나 `TRUNCATE`를 쓰면 위반
   - `DELETE ... WHERE a = '${KEY}' OR status = 'X'`처럼 **OR 항이 이 테스트의
     `${PLACEHOLDER}`로 한정되지 않으면** 위반 (도메인 값 전역 삭제 = 스코프 격리 위반)
   - setup SQL에 `INSERT`가 하나도 없으면 위반 (시드 0건 → 조회 단언이 공허)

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
  ]
}
```

## Exit Code

| Code | 의미 |
|------|------|
| 0 | 검증 통과 |
| 1 | 검증 실패 (위반 사항 존재) |
