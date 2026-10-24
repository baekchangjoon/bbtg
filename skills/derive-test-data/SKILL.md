---
name: derive-test-data
description: >
  SpringBoot/JPA 기반 REST API의 코드를 정적 분석하여 API 테스트에 필요한 DB 사전 데이터 삽입 SQL과
  테스트 후 데이터 복원 SQL을 자동 생성합니다.
  사용자가 API URL, 파라미터, 헤더, 요청 본문 정보를 제공하면, 컨트롤러 → 서비스 → 리포지토리 → JPA 엔티티 경로를
  추적하여 관련 DB 테이블/컬럼/조건을 식별합니다.
  JPA/Hibernate 기반 프로젝트와 MyBatis 기반 프로젝트 모두 지원합니다.
  다음 상황에서 이 스킬을 사용하세요:
  API 테스트 데이터 준비, 테스트 데이터 셋업/티어다운, API 엔드포인트의 DB 의존성 분석,
  JPA 엔티티 매핑 추적, MyBatis Mapper XML 분석, REST API의 데이터 플로우 분석, 테스트 데이터 삽입 SQL 생성,
  데이터 복원 SQL 생성, API 통합 테스트 준비, 마이크로서비스 API 테스트.
  "이 API 테스트하려면 어떤 데이터가 필요해?", "이 PUT API 호출하면 DB에 뭐가 바뀌어?",
  "테스트 데이터 셋업 SQL 만들어줘" 같은 요청에도 반드시 이 스킬을 활성화하세요.
license: Apache-2.0
metadata:
  author: custom
  version: "1.0"
  compatibility: "SpringBoot 1.x/2.x, JPA/Hibernate, MyBatis, MySQL"
---

# API Test Data Analyzer

SpringBoot/JPA REST API 코드를 정적 분석하여 API 테스트용 DB 데이터 셋업/티어다운 SQL을 생성하는 스킬입니다.

## 핵심 제약 사항

이 스킬이 다루는 환경의 제약을 반드시 숙지하세요:

- **기존 서비스 코드 변경 불가** — 분석만 수행, 코드 수정 금지
- **테스트 데이터 외부 반출 금지** — Stage DB의 실제 데이터를 출력하지 않음
- **CRUD 매핑이 불명확** — API URL만으로 어떤 테이블을 조작하는지 알 수 없음
- **MSA 구조** — 하나의 API가 다른 마이크로서비스를 호출할 수 있음
- **DB 크기** — 각 MS별 10TB, 전체 스캔 불가
- **병렬 실행 안전** — 생성하는 SQL의 PK/식별자는 `${PLACEHOLDER}` 형식의 플레이스홀더를 사용해야 합니다. 고정 ID를 하드코딩하면 병렬 테스트 실행 시 데이터 충돌이 발생합니다. 상세 규칙은 `fixture-sql-rules.md` 1.1절을 참조하세요.

## 워크플로우 개요

```
[사용자 입력: API 정보] 
    → Phase 1: 엔드포인트 식별
    → Phase 2: 코드 경로 추적 (Controller → Service → Repository → Entity)
    → Phase 3: DB 연산 분석 (SELECT/INSERT/UPDATE/DELETE)
    → Phase 4: 외부 서비스 호출 식별
    → Phase 5: 셋업 SQL 생성
    → Phase 6: 티어다운 SQL 생성
    → Phase 7: 검증 체크리스트 출력
```

## Phase 1: 사용자 입력 수집

사용자에게 다음 정보를 요청하세요:

```yaml
api_info:
  method: GET|POST|PUT|DELETE|PATCH
  url: "/api/v1/orders/{orderId}"
  query_params:
    - name: status
      value: "COMPLETED"
  headers:
    - name: X-User-Id
      value: "12345"
  request_body: |
    {
      "itemId": "ITEM001",
      "quantity": 3
    }
  target_microservice: "order-service"  # 분석 시작점이 되는 MS
```

선택 정보:

- **현재 DB 상태 참조 여부**: Stage DB에 접근 가능한 경우 현재 데이터 기준으로 SQL 생성
- **연관 마이크로서비스 범위**: 분석할 MS의 범위 (단일 MS / 호출 체인 전체)
- **Persistence 프레임워크**: JPA / MyBatis / 혼합 (자동 감지 가능)

### 프로젝트 타입 자동 감지

분석 시작 전에 대상 프로젝트의 Persistence 프레임워크를 자동 감지합니다:

```
감지 전략:
  1. @Entity 어노테이션이 있는 .java 파일 존재 → JPA
  2. *Mapper.xml 파일 또는 @Mapper 인터페이스 존재 → MyBatis
  3. 둘 다 존재 → 혼합 모드 (JPA + MyBatis 모두 분석)
```

- **JPA 모드**: 기존 워크플로우 (Entity → @Table/@Column 매핑)
- **MyBatis 모드**: Mapper XML/어노테이션 → SQL 직접 파싱 → 테이블/컬럼 추출
- **혼합 모드**: 두 경로 모두 추적하여 결과 병합

## Phase 2: 엔드포인트 식별

### Step 2.1: Controller 클래스 탐색

대상 마이크로서비스 소스에서 URL 매핑이 일치하는 Controller를 찾습니다.

**탐색 전략** (아래 순서로 시도):

1. **`@RequestMapping` 기반 검색**

   ```bash
   # URL 패턴과 HTTP 메서드로 검색
   grep -rn "@RequestMapping\|@GetMapping\|@PostMapping\|@PutMapping\|@DeleteMapping\|@PatchMapping" \
     --include="*.java" <service-src-dir>/
   ```

2. **URL 경로 분해 검색**
   - URL `/api/v1/orders/{orderId}` → "orders", "orderId" 키워드로 검색
   - 클래스 레벨 `@RequestMapping("/api/v1/orders")` + 메서드 레벨 `@GetMapping("/{orderId}")` 패턴

3. **패키지 관례 기반 검색**

   ```
   src/main/java/**/controller/
   src/main/java/**/web/
   src/main/java/**/api/
   src/main/java/**/rest/
   ```

### Step 2.2: 매핑 검증

찾은 Controller 메서드가 사용자 요청과 일치하는지 확인:

- HTTP 메서드 일치 (`GET`, `POST` 등)
- URL 패턴 일치 (Path Variable 포함)
- `@RequestParam`, `@RequestHeader`, `@RequestBody` 파라미터 매핑 확인

## Phase 3: 코드 경로 추적

### Step 3.1: Controller → Service 추적

```
Controller 메서드 본문 분석
  → 주입된(@Autowired, @Resource, 생성자 주입) Service 필드 식별
  → 호출되는 Service 메서드 식별
  → 조건 분기(if/switch)에 따른 분기 경로 모두 기록
```

**주의사항**:

- `@Transactional` 어노테이션 확인 — 트랜잭션 경계 파악
- AOP(`@Aspect`) 기반 전처리/후처리 확인
- 인터셉터(`HandlerInterceptor`) 체크
- `@Valid`, `@Validated` 기반 검증 로직 확인

### Step 3.1.5: 인터셉터/필터 DB 의존성 추적 (CRITICAL)

Controller의 DI 체인 외에, 인터셉터/필터가 요청 처리 전에 호출하는 Service/DAO의 DB 의존성도 반드시 추적해야 합니다.
인터셉터는 Spring MVC 레벨에서 적용되므로 Controller의 의존성 트리에 자동으로 포함되지 않습니다.

```
인터셉터/필터 DB 의존성 추적:
  1. WebMvcConfigurer.addInterceptors() 또는 FilterRegistration에서 URL 패턴 확인
  2. 대상 Controller의 URL이 인터셉터 매핑 범위에 포함되는지 확인
  3. 포함되면 → 인터셉터 클래스의 DI 주입 필드(Service, DAO, Repository) 식별
  4. 인터셉터 메서드(preHandle, doFilter 등)에서 DI 필드의 메서드 호출 추적
  5. 해당 Service/DAO → Repository/Mapper → SQL 쿼리 → 테이블/컬럼 추출
  6. 추출된 테이블/컬럼을 setup SQL 생성 범위에 포함
```

**이 단계를 건너뛰면**: 인터셉터가 호출하는 인증/인가 쿼리에 필요한 테이블/컬럼이 DDL에서 누락되어,
모든 API 테스트가 인증 단계에서 실패합니다 (예: SQL exception → 인증 에러 코드 반환).

**`inspect-auth` 스킬 연계**: `inspect-auth --ddl-path` 실행 시 `auth_db_dependencies`와
`ddl_missing_tables`/`ddl_missing_columns` 출력을 확인하여, 누락된 테이블/컬럼을 DDL과 setup SQL에 반영합니다.

### Step 3.2: Service → Repository/Mapper 추적

```
Service 메서드 본문 분석
  → Repository/Mapper 필드 식별
  → JPA Repository 메서드 호출 식별
  → MyBatis Mapper 인터페이스 호출 식별 (해당시)
  → 다른 Service 호출 (재귀 추적)
  → RestTemplate/WebClient/FeignClient 호출 식별 (Phase 4용)
```

**추적 깊이 제한**: 호출 체인이 5단계를 초과하면 경고하고 사용자에게 확인 요청

### Step 3.3: Repository → Entity/Query 추적

프로젝트 타입에 따라 분기합니다:

#### JPA 모드

**JPA Repository 패턴별 분석**:

| 패턴 | 분석 방법 |
|------|-----------|
| `JpaRepository<Entity, ID>` 기본 메서드 | Entity 클래스의 `@Table`, `@Column` 매핑 분석 |
| 메서드 이름 기반 쿼리 (`findByXxxAndYyy`) | 메서드 이름 파싱 → 조건 컬럼 식별 |
| `@Query` (JPQL) | JPQL 파싱 → 테이블/컬럼/조건 추출 |
| `@Query` (Native SQL) | SQL 직접 파싱 → 테이블/컬럼/조건 추출 |
| `Specification` / `Criteria API` | Specification 구현체 분석 → 동적 조건 식별 |
| `QueryDSL` | Q클래스 기반 쿼리 분석 |
| `EntityManager` 직접 사용 | `createQuery`, `createNativeQuery` 분석 |

**[Agent Rule] 반드시 파일 읽기 도구(view_file 등)를 사용하여 `${CLAUDE_PLUGIN_ROOT}/skills/derive-test-data/jpa-usage-guide.md` 파일을 읽고 분석에 적용하세요.**

#### MyBatis 모드

**MyBatis Mapper 패턴별 분석**:

| 패턴 | 분석 방법 |
|------|-----------|
| `@Mapper` 인터페이스 + `@Select`/`@Insert` 등 | 어노테이션 SQL 직접 파싱 |
| XML Mapper (`*Mapper.xml`) | `<select>`/`<insert>`/`<update>`/`<delete>` 태그 SQL 파싱 |
| `resultMap` | `<id>`, `<result>` → 컬럼 ↔ 필드 매핑 |
| `<association>` | N:1 / 1:1 FK 관계 추론 |
| `<collection>` | 1:N 관계 추론 |
| 동적 SQL (`<if>`, `<choose>`, `<foreach>`) | 모든 분기의 SQL 조각 수집 → 가능한 조건 나열 |
| `<sql>` / `<include>` | 재사용 SQL 조각 치환 후 분석 |
| JOIN ON 절 | `ON a.col = b.col` → FK 관계 추론 |

**[Agent Rule] 반드시 파일 읽기 도구(view_file 등)를 사용하여 `${CLAUDE_PLUGIN_ROOT}/skills/derive-test-data/mybatis-sql-guide.md` 파일을 읽고 분석에 적용하세요.**

### Step 3.4: Entity/ResultMap → DB 테이블 매핑

#### JPA 모드

```
@Entity 클래스 분석
  → @Table(name="xxx") → 물리 테이블명
  → @Column(name="xxx") → 물리 컬럼명
  → @JoinColumn, @ManyToOne, @OneToMany → FK 관계
  → @Embedded, @Embeddable → 복합 컬럼 매핑
  → @Enumerated → Enum ↔ DB값 매핑
  → @Convert → 커스텀 변환기 확인
  → @Where, @SQLDelete → Soft delete 조건 확인
```

#### MyBatis 모드

```
resultMap 분석
  → <id column="xxx"> → PK 컬럼
  → <result column="xxx" property="yyy"> → 물리 컬럼명 ↔ Java 필드명
  → <association column="xxx" javaType="yyy"> → FK 관계 (N:1)
  → <collection column="xxx" ofType="yyy"> → 1:N 관계
  → typeHandler → 커스텀 변환기 확인
  → jdbcType → DB 타입 매핑

SQL 직접 분석 (resultMap이 없는 경우)
  → FROM/JOIN 절 → 테이블명 + 별칭 매핑 (FROM API_CREDENTIAL A → A=api_credential)
  → WHERE/ON 절 → 컬럼명, 조건 — 별칭이 붙은 컬럼(A.ACCESS_KEY)은
    그 별칭의 테이블에만 귀속 (조인 상대 테이블로 새는 환각 방지, A1)
  → INSERT INTO (col1, col2) → 컬럼 목록
  → JOIN ON a.col = b.col → FK 관계 추론
  → *_id 컬럼명 패턴 → FK 추정 (수동 확인 필요)
```

**DDL 우선 규칙 (MyBatis 모드)**: 프로젝트에 실제 DDL(.sql)이 있으면 컬럼 타입/PK는
추정하지 않고 DDL에서 파싱한 값을 사용합니다. DDL은 `--ddl-path` 인자로 지정하거나,
미지정 시 `{project-root}/.bbtg/references/`, `db/`, `docker/init-db/`에서 자동 탐색합니다.
산출물의 각 컬럼에는 근거를 나타내는 `type_source` 필드가 포함됩니다:

- `"ddl"` — 실제 DDL에서 확인된 타입/PK/nullable/AUTO_INCREMENT (신뢰 가능)
- `"inferred"` — DDL 부재/미매칭으로 컬럼명·SQL 컨텍스트에서 추정한 값 (검증 필요)

JPA 모드는 `@Column` 어노테이션이 이미 신뢰 가능한 근거이므로 이 필드를 출력하지 않습니다
(기존 출력 스키마 유지).

## Phase 4: 외부 서비스 호출 식별

### Step 4.1: 동기 호출 (REST API)

코드에서 다음 패턴을 탐색:

- `RestTemplate.getForObject/postForEntity/exchange`
- `WebClient.get()/post()`
- `@FeignClient` 인터페이스 메서드 호출
- 직접 `HttpURLConnection` / `OkHttp` 사용

각 외부 호출에 대해 기록:

```yaml
external_call:
  type: REST
  target_service: "payment-service"
  method: POST
  url: "/api/v1/payments"
  request_mapping: "orderId → paymentRequest.orderId"
  response_usage: "응답의 paymentId를 Order.paymentId에 저장"
```

### Step 4.2: 비동기 호출 (Kafka)

```
KafkaTemplate.send() → 토픽명, 메시지 페이로드 식별
@KafkaListener → 수신 토픽, 처리 로직 추적
```

### Step 4.3: 콜백 패턴 (Socket + REST 콜백)

```
소켓 연결 → 외부 작업 요청 → 외부에서 REST 콜백으로 결과 리턴
→ 콜백 수신 Controller 식별 → 콜백 처리 로직의 DB 연산 추적
```

**출력**: 외부 의존성 목록과 함께, 테스트 시 Mock/Stub 필요 여부를 표시합니다.

## Phase 5: 셋업 SQL 생성

분석 결과를 기반으로 테스트 데이터 삽입 SQL을 생성합니다.
**[Agent Rule] 반드시 파일 읽기 도구(view_file 등)를 사용하여 `${CLAUDE_PLUGIN_ROOT}/skills/derive-test-data/fixture-sql-rules.md` 파일을 읽고 적용하세요.**

### 5.1: 데이터 의존성 그래프 구성

```
분석된 DB 연산들의 의존 관계를 DAG(방향성 비순환 그래프)로 구성:
  - FK 관계 기반 삽입 순서 결정
  - 동일 트랜잭션 내 연산은 그룹화
  - Soft delete 조건(@Where) 고려
```

### 5.2: GET API 셋업

GET API가 정상 응답을 반환하기 위해 필요한 데이터:

```sql
-- === [테이블명] 셋업 ===
-- 목적: [어떤 조회에서 필요한 데이터인지]
-- 조건: [WHERE 절에 해당하는 필터 조건]
-- 연관: [FK로 연결된 다른 테이블]

-- 1. 현재 데이터 백업 (복원용)
CREATE TEMPORARY TABLE _backup_{table}_{timestamp} AS
SELECT * FROM {table} WHERE {조건};

-- 2. 데이터 삽입
INSERT INTO {table} ({columns})
VALUES ({values})
ON DUPLICATE KEY UPDATE {column}={value};
-- 주의: {value}는 실제 Stage DB 값 기준으로 적절히 조정 필요
```

### 5.3: POST/PUT/PATCH API 셋업

데이터 변경 API가 성공하기 위한 사전 조건 데이터:

```sql
-- === 사전 조건 데이터 ===
-- API: PUT /api/v1/orders/{orderId}
-- 필요 조건: orderId에 해당하는 주문이 존재하고 status='PENDING'

-- 1. 참조 무결성을 위한 부모 테이블 데이터
INSERT INTO parent_table (...) VALUES (...);

-- 2. 대상 테이블 데이터
INSERT INTO target_table (...) VALUES (...);

-- 3. 연관 테이블 데이터
INSERT INTO related_table (...) VALUES (...);
```

### 5.4: DELETE API 셋업

삭제 대상과 삭제 후 검증 가능한 데이터:

```sql
-- 삭제 대상 데이터 생성
INSERT INTO {table} (...) VALUES (...);
-- FK cascade 대상 자식 데이터도 생성 (삭제 동작 검증용)
INSERT INTO {child_table} (...) VALUES (...);
```

## Phase 6: 티어다운 SQL 생성

### 6.1: 복원 전략

```
역순으로 복원:
  1. Phase 5에서 삽입한 테스트 데이터 삭제 (FK 역순)
  2. 백업 테이블에서 원본 데이터 복원
  3. 임시 백업 테이블 삭제
```

### 6.2: 복원 SQL 템플릿

```sql
-- === 데이터 복원 ===
-- 실행 순서: 자식 테이블 → 부모 테이블 (FK 역순)

-- 1. 테스트 데이터 삭제
DELETE FROM {child_table} WHERE {test_data_condition};
DELETE FROM {table} WHERE {test_data_condition};

-- 2. 원본 데이터 복원 (백업에서)
INSERT INTO {table} SELECT * FROM _backup_{table}_{timestamp}
ON DUPLICATE KEY UPDATE {each_column}=VALUES({each_column});

-- 3. 백업 테이블 정리
DROP TEMPORARY TABLE IF EXISTS _backup_{table}_{timestamp};
```

### 6.3: 멱등성 보장

- 복원 SQL은 여러 번 실행해도 동일한 결과를 보장해야 합니다
- `IF EXISTS` / `ON DUPLICATE KEY UPDATE` / `IGNORE` 활용
- 각 SQL 블록에 실행 전 상태 확인 쿼리를 포함

## Phase 7: 검증 체크리스트

최종 출력에 다음 체크리스트를 포함합니다:

```markdown
## 분석 결과 검증 체크리스트

### 코드 경로 추적
- [ ] Controller 매핑이 요청 URL/Method와 정확히 일치
- [ ] 모든 Service 메서드 호출이 추적됨
- [ ] 조건 분기(if/switch)의 모든 경로가 분석됨
- [ ] Repository/Mapper 호출이 모두 식별됨

### DB 연산 분석
- [ ] 관련 테이블이 모두 식별됨
- [ ] FK 관계가 정확함
- [ ] WHERE 조건의 컬럼과 값이 정확함
- [ ] Soft delete 조건이 반영됨
- [ ] @Converter, @Enumerated 매핑이 반영됨

### 외부 의존성
- [ ] REST API 호출 대상이 모두 식별됨
- [ ] Kafka 메시지 발행/수신이 식별됨
- [ ] 콜백 패턴이 식별됨
- [ ] Mock/Stub 필요 항목이 표시됨

### SQL 검증
- [ ] FK 순서에 맞게 INSERT 순서가 배치됨
- [ ] 복원 SQL이 역순으로 배치됨
- [ ] 멱등성이 보장됨
- [ ] NOT NULL 컬럼에 값이 모두 포함됨
- [ ] UNIQUE 제약조건 충돌 가능성이 처리됨

### ⚠️ 수동 확인 필요 항목
- [ ] 동적 쿼리(Specification/QueryDSL)의 실제 실행 조건
- [ ] 외부 서비스 응답에 의존하는 분기
- [ ] Stage DB의 현재 데이터 상태와의 정합성

### ⚠️ 병렬 시 사전 시드 필요 (시퀀스/전역 자원)
- [ ] `FUN_NEXT_SEQ_VAL`, `nextval`, `getNext*Seq`, `SEQUENCES` 테이블 접근이 감지된 경우 → 해당 `SEQ_*` 행이 init-db에 사전 시드됨
- [ ] 전역 단일행 자원(TOKEN_ID=1 등 고정 PK)이 감지된 경우 → init-db에 사전 시드됨
```

### 시퀀스/전역 자원 사전 시드 감지

Mapper/DAO/Service 추적 중 아래 패턴이 감지되면 **병렬 실행 시 사전 시드가 필요한 자원 목록**을 산출물에 포함하고 경고를 출력합니다:

| 감지 패턴 | 위험 유형 |
|----------|----------|
| `FUN_NEXT_SEQ_VAL('X')` 호출 | 시퀀스 lazy INSERT 경쟁 |
| `nextval`, `NEXTVAL` 사용 | 시퀀스 lazy INSERT 경쟁 |
| `getNext*Seq`, `getNextSeq*` 메서드 | 시퀀스 lazy INSERT 경쟁 |
| `SEQUENCES` 테이블 직접 접근 | 시퀀스 lazy INSERT 경쟁 |
| 고정 PK 단일행(`WHERE TOKEN_ID=1` 등) | 전역 자원 delete/insert 경쟁 |

경고 출력 예시:

```markdown
## ⚠️ 병렬 시 사전 시드 필요

| 자원 유형 | 식별자 | 감지 위치 |
|----------|--------|----------|
| SEQ 채번 | SEQ_ORDER | OrderService.createOrder() → FUN_NEXT_SEQ_VAL('SEQ_ORDER') |
| 전역 단일행 | TOKEN (TOKEN_ID=1) | TokenService.getToken() → SELECT WHERE TOKEN_ID=1 |

### 권장 init-db 시드 SQL
INSERT IGNORE INTO SEQUENCES (SEQ_ID, SEQ_VAL) VALUES ('SEQ_ORDER', 0);
```

## 출력 형식

최종 출력은 다음 구조를 따릅니다. **[Agent Rule] 반드시 파일 읽기 도구(view_file 등)를 사용하여 `${CLAUDE_PLUGIN_ROOT}/skills/derive-test-data/result-format.md` 파일을 읽고 동일한 양식으로 출력하세요.**

```
1. 분석 요약 (API → DB 경로 다이어그램)
2. 관련 테이블/컬럼 목록
3. 외부 의존성 목록
4. 셋업 SQL (실행 순서 포함)
5. 티어다운 SQL (실행 순서 포함)
6. 검증 체크리스트
7. 수동 확인 필요 항목
```

## 에지 케이스

- **동적 쿼리**: Specification/Criteria/QueryDSL 사용 시 모든 가능한 조건을 나열하고 주석으로 표시
- **상속 매핑**: `@Inheritance` 전략(SINGLE_TABLE/JOINED/TABLE_PER_CLASS)에 따른 테이블 구조 차이
- **복합키**: `@EmbeddedId`, `@IdClass` 사용 시 복합 PK 처리
- **다중 DataSource**: 여러 DB를 사용하는 경우 각 DB별로 분리 출력
- **캐시**: `@Cacheable` 등의 캐시가 DB 조회를 대체하는 경우 표시
- **Lazy Loading**: `FetchType.LAZY` 관계가 실제 접근 시점에 추가 쿼리를 발생시키는 경우
- **N+1 문제**: `@EntityGraph`, `JOIN FETCH` 사용 여부에 따른 실제 쿼리 패턴 차이
- **MyBatis 동적 SQL**: `<if>`, `<choose>`, `<foreach>` 등 동적 SQL의 모든 분기를 나열하고 주석으로 표시
- **MyBatis resultMap 없음**: `resultType`만 사용하는 경우 SQL SELECT 절에서 컬럼 추출
- **MyBatis 다중 SqlSessionFactory**: 여러 DataSource를 사용하는 경우 각 DB별로 분리 출력
- **MyBatis TypeHandler**: 커스텀 TypeHandler 사용 시 DB 저장 형태를 확인하여 셋업 데이터 조정
- **MyBatis `<include>` 조각**: `<sql>` 조각을 치환한 후 완성된 SQL을 분석


---

## CLI 사용법 (cli.py)

파일 타입에 따라 적절한 분석기(entity_inspector / mapper_inspector)로 위임하는 진입점입니다.

```bash
# Mode 1: 단일 파일 분석 (.java → JPA Entity, .xml → MyBatis Mapper 자동 판별)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/derive-test-data/cli.py --file <FILE>

# Mode 2: 디렉토리 스캔
python3 "$CLAUDE_PLUGIN_ROOT"/skills/derive-test-data/cli.py --file <DIRECTORY> --scan

# Mode 3: Controller 기반 자동 탐색 (dependency-map 산출물 필요)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/derive-test-data/cli.py \
  --controller <CONTROLLER.java> --method <METHOD> --project-root <PROJECT_DIR>

# 산출물 파일 저장: {project-root}/.bbtg/artifacts/test-data/ 하위에 저장
python3 "$CLAUDE_PLUGIN_ROOT"/skills/derive-test-data/cli.py \
  --controller <CONTROLLER.java> --method <METHOD> --project-root <PROJECT_DIR> --save-artifact
```

### Arguments (cli.py)

- `--file`: .java/.xml 단일 파일 또는 디렉토리 경로
- `--scan`: 디렉토리 스캔 모드 (경로를 함께 줄 수도 있음)
- `--controller`: Controller .java 경로 — dependency-map 산출물에서 Mapper XML/Entity 자동 탐색
- `--dependency-map <path>`: dependency-map 산출물(.md)을 직접 지정 (배치 Job 등 Controller 파일명으로 유도할 수 없는 경우, 예: `settlementJob.md`). Mapper/Entity로 해석되지 않은 테이블(Reader/Writer의 JdbcTemplate 등)은 DDL만으로 컬럼·타입을 채워 `mapper_analyses`에 `type_source: "ddl"`로 추가한다. 출력 JSON의 `controller` 키 값은 산출물 파일명(stem)이다.
- `--entry <kind> <name>`: 배치/스케줄 진입점 지정 — `"scheduled com.example.settle.schedule.SettleScheduler#settleDaily"`, `"quartz settle.nightly"`, `"listener com.example.order.listener.OrderEventListener#onOrderCreated"`, `"dbjob jobrunr:settle-daily"`(형식 `dbjob <lib>:<id>`, lib 은 소문자), `"batch <jobName>"`, `"runner <ClassName>"`, `"resident <FQN#method>"`(F6a), 4b `"quartz <SCHED_NAME>/<group>.<name>"`(비 Boot Quartz, 예 `quartz settleScheduler/settle.settleJob`)·`"executor <FQN>#<method>@<k>"`(Timer·Executor, 예 `executor com.example.jx.Main#main@5`). 4b 선택자는 파일 이름을 유도하지 않고 `{project-root}/.bbtg/artifacts/batch-map` 의 저장 `file_stem` 을 쓰므로 먼저 `inspect-batch --quartz`/`--executor` 를 실행해 둔다(batch-map 이 없으면 오류 종료). `executor_task` 의 관측 대상 기준 데이터 규칙은 F6a 와 같다(setup 은 대상 조건을 만족하지 않는 상태). 4c `"cron <main FQN>#<method>@<k>"`(F9 순수 Java `main` 크론, 예 `cron com.example.cu.ReportMain#settle@2`, `CRON_SELECTOR_RE = ^[\w.$]+#\w+@\d+$`)도 같은 방식으로 저장 `file_stem` 을 쓰므로 먼저 `inspect-batch --cron-main` 을 실행해 둔다. 상주형 관측 대상은 F6a 규칙, 1회 실행형(`terminating`)은 표식·업무 테이블 기준 데이터를 낸다. dependency-map 산출물이 없으면 그 엔트리 자신의 `parallel_safety.tables`(동거 제외)로 임시 [Table] 노드를 만들어 처리하고 출력에 `dependency_map_fallback` 을 표시한다(직접 JDBC 라 호출 트리 정보가 적다). `--dependency-map` 을 생략하면 `{project-root}/.bbtg/artifacts/dependency-map/<file_stem>.md` 를 찾아 `--dependency-map` 과 같은 흐름(DDL 전용 테이블 보강 포함)으로 처리한다. 형식이 틀리거나 산출물이 없으면 오류 종료
  - **`listener <FQN#method>`**: 출력 JSON 에 `listener_correlation` 블록이 추가된다. batch-map(`{project-root}/.bbtg/artifacts/batch-map/<file_stem>.json`)의 `correlation` 에서
    상관 필드/컬럼을 읽어 값 규칙을 지시한다 — 문자열 필드는 `"${TID}-<n>"`(예: `"${TID}-1"`), 숫자 필드는 `ListenerEnv.numericId(tid, n)`(`numeric_fields`)을 쓰고
    setup SQL·페이로드·teardown(tid 범위 DELETE)에서 같은 `n` 을 쓴다. `correlation.mode == none`(집계형)이면 값 생성 대신 격리 모드 규칙을 따르라고 안내한다.
    batch-map 이 없으면 `warning` 이 붙는다.
  - **`dbjob <lib>:<id>`**: 같은 규칙으로 출력 JSON 에 `dbjob_correlation` 블록이 추가된다(batch-map `<file_stem>` = `dbjob_file_stem`, 예 `dbscheduler-notify-user.json`).
    `correlation.mode == instance_id` 이면 taskInstance id(= tid) 를 상관으로 쓰므로 인스턴스 이름을 `"<tid>-<n>"`(예: `"${TID}-1"`)으로 만들고,
    setup SQL·`insertOneTime` 인스턴스·teardown 의 tid 범위 DELETE 가 같은 값을 쓴다. `payload_field` 는 listener 와 같다.
- `--method`: `--controller` 모드에서 단일 핸들러 메서드로 필터
- `--project-root`: 프로젝트 루트 (기본: 현재 디렉토리)
- `--format`: `json` | `sql` | `markdown` (기본: markdown, `--controller` 모드는 항상 JSON)
- `--ddl-path`: DDL(.sql) 파일 또는 디렉토리 경로 (반복 지정 가능). 미지정 시
  `{project-root}/.bbtg/references/`, `db/`, `docker/init-db/`에서 자동 탐색.
  DDL이 발견되면 MyBatis 추정 타입/PK를 DDL 기준으로 교정하고 각 컬럼에
  `type_source: "ddl" | "inferred"`를 표시 (`--controller` 모드 출력에는 사용된
  DDL 파일 목록이 `ddl_sources`로 포함됨)
- `--save-artifact`: 분석 결과를 `{project-root}/.bbtg/artifacts/test-data/`에 파일로 저장
  - `--controller` 모드: `{Controller}_{method}.json`
  - 단일 파일 모드: `{파일명}.{json|sql|md}` (format에 따름)

## DB Fixture Generation (generate-db-fixtures 통합)

JPA Entity, MyBatis Mapper XML, Service/Controller 파일에서 DB 테스트 픽스처 정보를 자동 추출하는 기능이 통합되었습니다.

### Usage

```bash
# Mode 1: Analyze JPA Entity
python3 "$CLAUDE_PLUGIN_ROOT"/skills/derive-test-data/build_db_fixtures.py --entity <ENTITY_FILE>

# Mode 2: Analyze MyBatis XML Mapper
python3 "$CLAUDE_PLUGIN_ROOT"/skills/derive-test-data/build_db_fixtures.py --mapper <MAPPER_XML_FILE>

# Mode 3: Trace from Service/Controller (auto-detect dependencies)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/derive-test-data/build_db_fixtures.py --file <SERVICE_FILE> --method <METHOD_NAME>

# Format options (default: json)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/derive-test-data/build_db_fixtures.py --entity <ENTITY_FILE> --format [json|sql|spock]

# Database type (default: mysql)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/derive-test-data/build_db_fixtures.py --entity <ENTITY_FILE> --db [mysql|postgresql|oracle|altibase]
```

### Arguments

- `entity`: Path to JPA Entity Java file
- `mapper`: Path to MyBatis Mapper XML file
- `file`: Path to Service/Controller Java file (auto-traces dependencies)
- `method`: Method name (required with `--file`)
- `format`: Output format — `json` (default), `sql`, `spock`
- `db`: Target database — `mysql` (default), `postgresql`, `oracle`, `altibase`
