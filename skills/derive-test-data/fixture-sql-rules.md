# SQL 생성 규칙

이 문서는 Phase 5(셋업 SQL)와 Phase 6(티어다운 SQL) 생성 시
적용해야 하는 상세 규칙을 정의합니다.

## 목차

1. [공통 규칙](#1-공통-규칙)
2. [셋업 SQL 생성 규칙](#2-셋업-sql-생성-규칙)
3. [티어다운 SQL 생성 규칙](#3-티어다운-sql-생성-규칙)
4. [테스트 데이터 값 결정](#4-테스트-데이터-값-결정)
5. [MSA 환경 고려사항](#5-msa-환경-고려사항)
6. [트랜잭션 관리](#6-트랜잭션-관리)

---

## 1. 공통 규칙

### 1.1 병렬 안전 플레이스홀더 (CRITICAL)

테스트 메서드가 `@Execution(CONCURRENT)`로 병렬 실행될 수 있으므로, 모든 SQL의 PK/식별자는 **플레이스홀더(`${PLACEHOLDER}`)** 형식으로 생성합니다. Java 테스트 코드에서 `testId(TestInfo)`로 생성된 메서드별 고유 ID로 치환하여 실행합니다.

```sql
-- ✅ 올바른 패턴: 플레이스홀더 사용
INSERT INTO CUSTOMER (CUST_ID, CUST_NM) VALUES ('${CUST_ID}', 'TestUser');
INSERT INTO ORDERS (ORDER_ID, CUST_ID) VALUES ('${ORDER_ID}', '${CUST_ID}');

-- ❌ 금지 패턴: 하드코딩 ID (병렬 실행 시 충돌)
INSERT INTO CUSTOMER (CUST_ID, CUST_NM) VALUES ('TEST_001', 'TestUser');
```

> **batch·scheduled 프로필은 따옴표 없이 쓴다.** 위 예시의 `'${KEY}'`(문자열 치환)는 http 파이프라인 형식이다. batch·scheduled 테스트(`Db.execute`·`SchemaDb.executeFile`)는 `${KEY}`를 PreparedStatement `?`로 **바인딩**하므로 작은따옴표 안에 두면 `'?'` 리터럴이 되어 값이 들어가지 않는다. 그래서 `VALUES (${ORDER_ID}, ${CUST_ID})`처럼 따옴표 없이 쓰고, 값 일부만 바꿀 때는 `CONCAT('P', ${TID})`처럼 쓴다. `check-test-code`의 `[SQL1]` 규칙이 이 위반을 잡는다(spec 4a §18 E-18).

**플레이스홀더 네이밍 규칙**:
- PK 컬럼명을 그대로 사용: `${CUST_ID}`, `${ORDER_ID}`, `${SUB_ID}`
- FK 참조 시 부모의 플레이스홀더를 그대로 사용: `VALUES ('${ORDER_ID}', '${CUST_ID}')`
- 한 SQL 파일 내에서 동일한 플레이스홀더는 동일한 값으로 치환됩니다

**고정값 허용 예외**:
- ENUM/상태값: `'ACTIVE'`, `'PENDING'` 등 비즈니스 상태는 고정값 사용
- 날짜: `NOW()`, `'2099-01-01'` 등 테스트용 고정 날짜
- 금액/수량: `10000`, `1` 등 비즈니스 로직에 영향 없는 수치

### 1.2 식별자 네이밍

테스트 데이터를 기존 데이터와 구분하기 위한 네이밍 규칙:

```sql
-- 테스트 데이터 식별을 위한 접두사/접미사 규칙
-- PK (숫자형): 9900000000 대역 사용 (충돌 가능성 낮은 범위)
-- PK (문자형): 'TEST_' 접두사 사용
-- 백업 테이블: _backup_{table}_{yyyyMMdd_HHmmss}
-- 임시 테이블: _tmp_{table}_{yyyyMMdd_HHmmss}

SET @TEST_TIMESTAMP = DATE_FORMAT(NOW(), '%Y%m%d_%H%i%s');
SET @TEST_PREFIX = 'TEST_';
```

### 1.2 SQL 주석 규칙

모든 SQL 블록에 다음 주석을 포함:

```sql
-- ============================================
-- [단계 번호] [테이블명] [작업 유형]
-- 목적: [이 SQL이 필요한 이유]
-- 소스: [Controller.method -> Service.method -> Repository.method]
-- 의존: [선행 필요한 테이블/레코드]
-- 복원: [대응하는 티어다운 SQL 단계 번호]
-- ============================================
```

### 1.3 안전장치

```sql
-- 모든 스크립트 시작부에 포함
SET @EXECUTION_ID = UUID();
SET @EXECUTION_TIME = NOW();

-- 실행 로그 테이블 (존재하지 않으면 생성)
CREATE TABLE IF NOT EXISTS _test_execution_log (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    execution_id VARCHAR(36) NOT NULL,
    phase ENUM('SETUP', 'TEARDOWN') NOT NULL,
    step_number INT NOT NULL,
    target_table VARCHAR(128) NOT NULL,
    operation ENUM('INSERT', 'UPDATE', 'DELETE', 'BACKUP', 'RESTORE') NOT NULL,
    affected_rows INT,
    executed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    status ENUM('SUCCESS', 'FAILED', 'SKIPPED') DEFAULT 'SUCCESS',
    error_message TEXT
);
```

---

## 2. 셋업 SQL 생성 규칙

### 2.1 실행 순서 결정

```
1. 참조 무결성 분석 (FK 관계 그래프)
2. 위상 정렬 (Topological Sort) → 부모 테이블부터 자식 테이블 순서
3. 같은 레벨의 테이블은 테이블명 알파벳 순서
4. 동일 테이블 내: PK 순서
```

### 2.2 GET API 셋업 패턴

GET API가 데이터를 반환하기 위해 필요한 데이터 셋업:

```sql
-- 패턴: 조회 대상 데이터 존재 보장
-- 전략: INSERT IGNORE 또는 ON DUPLICATE KEY UPDATE

-- Step 1: 백업 (기존 데이터가 있을 수 있음)
INSERT INTO _test_execution_log (execution_id, phase, step_number, target_table, operation)
VALUES (@EXECUTION_ID, 'SETUP', 1, '{table}', 'BACKUP');

CREATE TEMPORARY TABLE IF NOT EXISTS _backup_{table}_{timestamp} AS
SELECT * FROM {table} WHERE {pk_condition};

-- Step 2: 데이터 삽입/업데이트
INSERT INTO {table} ({pk_columns}, {required_columns})
VALUES ({pk_values}, {required_values})
ON DUPLICATE KEY UPDATE
    {col1} = VALUES({col1}),
    {col2} = VALUES({col2});

-- Step 3: 삽입 확인
SELECT COUNT(*) AS verify_count FROM {table} WHERE {pk_condition};
-- 예상: 1 이상
```

### 2.3 POST API 셋업 패턴

POST API가 새 레코드를 생성하기 위한 사전 조건:

```sql
-- 패턴: FK로 참조되는 부모 데이터 존재 보장
-- 대상 테이블 자체의 데이터는 API가 생성하므로 셋업하지 않음

-- Step 1: 부모 테이블 데이터 확인 및 삽입
-- (예: 주문 생성 시 필요한 사용자, 상품 데이터)

-- 부모 테이블 1
INSERT INTO {parent_table_1} ({columns})
SELECT {values} FROM DUAL
WHERE NOT EXISTS (
    SELECT 1 FROM {parent_table_1} WHERE {pk_condition}
);

-- 부모 테이블 2 (부모1에 의존하는 경우)
INSERT INTO {parent_table_2} ({columns})
SELECT {values} FROM DUAL
WHERE NOT EXISTS (
    SELECT 1 FROM {parent_table_2} WHERE {pk_condition}
);
```

### 2.4 PUT/PATCH API 셋업 패턴

변경 대상 레코드가 존재하고 변경 가능한 상태여야 함:

```sql
-- 패턴: 대상 레코드 존재 + 비즈니스 조건 충족
-- (예: 주문 상태 변경 → 주문이 존재하고 status='PENDING')

-- Step 1: 부모 테이블 (GET과 동일)
-- Step 2: 대상 레코드 존재 보장
INSERT INTO {table} ({all_columns})
VALUES ({all_values})
ON DUPLICATE KEY UPDATE
    {status_column} = {required_status_value},
    {other_condition_columns} = {required_values};

-- Step 3: 변경 전 상태 백업 (복원용)
CREATE TEMPORARY TABLE IF NOT EXISTS _backup_{table}_{timestamp} AS
SELECT * FROM {table} WHERE {pk_condition};

-- Step 4: 비즈니스 조건 확인
SELECT {status_column}, {condition_columns}
FROM {table}
WHERE {pk_condition};
-- 예상: status = '{required_status}'
```

### 2.5 DELETE API 셋업 패턴

삭제 대상과 cascade 대상이 존재해야 함:

```sql
-- 패턴: 삭제 대상 + 연관 자식 데이터 존재
-- (삭제 동작과 cascade 검증을 위해)

-- Step 1: 부모 테이블
-- Step 2: 대상 레코드
INSERT INTO {table} ({columns}) VALUES ({values})
ON DUPLICATE KEY UPDATE {pk_col} = {pk_col};  -- no-op if exists

-- Step 3: 자식 레코드 (cascade 검증용)
INSERT INTO {child_table} ({columns}) VALUES ({values});

-- Step 4: 삭제 전 전체 백업
CREATE TEMPORARY TABLE IF NOT EXISTS _backup_{table}_{timestamp} AS
SELECT * FROM {table} WHERE {pk_condition};

CREATE TEMPORARY TABLE IF NOT EXISTS _backup_{child_table}_{timestamp} AS
SELECT * FROM {child_table} WHERE {fk_condition};
```

---

## 3. 티어다운 SQL 생성 규칙

### 3.1 실행 순서

```
셋업의 역순:
1. 자식 테이블부터 삭제 (FK 역순)
2. 부모 테이블 삭제
3. 백업에서 원본 복원 (부모 → 자식 순)
4. 임시 테이블/로그 정리
```

### 3.2 복원 SQL 패턴

```sql
-- ============================================
-- 티어다운 Phase 1: 테스트 데이터 삭제
-- ============================================

-- 자식 테이블부터 (FK 역순)
DELETE FROM {child_table}
WHERE {fk_column} IN (
    SELECT {pk_column} FROM {parent_table} WHERE {test_data_condition}
);

DELETE FROM {table} WHERE {test_data_condition};

-- ============================================
-- 티어다운 Phase 2: 원본 데이터 복원
-- ============================================

-- 부모 테이블부터 (FK 순서)
INSERT INTO {table}
SELECT * FROM _backup_{table}_{timestamp}
ON DUPLICATE KEY UPDATE
    {col1} = VALUES({col1}),
    {col2} = VALUES({col2}),
    -- ... 모든 컬럼
    {colN} = VALUES({colN});

-- ============================================
-- 티어다운 Phase 3: 정리
-- ============================================

DROP TEMPORARY TABLE IF EXISTS _backup_{table}_{timestamp};
DROP TEMPORARY TABLE IF EXISTS _backup_{child_table}_{timestamp};

-- 실행 로그 기록
INSERT INTO _test_execution_log (execution_id, phase, step_number, target_table, operation)
VALUES (@EXECUTION_ID, 'TEARDOWN', 99, '_cleanup_', 'RESTORE');
```

### 3.3 Soft Delete 복원

```sql
-- @SQLDelete 사용 시: DELETE가 실제로는 UPDATE이므로
-- 복원 = deleted 플래그를 원래 값으로 되돌림

UPDATE {table}
SET deleted = (
    SELECT deleted FROM _backup_{table}_{timestamp} b
    WHERE b.id = {table}.id
)
WHERE id IN (SELECT id FROM _backup_{table}_{timestamp});
```

### 3.4 멱등성 보장 패턴

```sql
-- 패턴 1: DELETE 멱등성
DELETE IGNORE FROM {table} WHERE {condition};

-- 패턴 2: INSERT 멱등성
INSERT INTO {table} ({columns})
SELECT {values} FROM DUAL
WHERE NOT EXISTS (SELECT 1 FROM {table} WHERE {pk_condition});

-- 패턴 3: 조건부 실행
SET @backup_exists = (
    SELECT COUNT(*) FROM information_schema.TABLES
    WHERE TABLE_SCHEMA = DATABASE()
    AND TABLE_NAME = '_backup_{table}_{timestamp}'
);

-- MySQL에서 조건부 DDL은 프로시저 필요
DELIMITER //
CREATE PROCEDURE IF NOT EXISTS _restore_{table}()
BEGIN
    IF @backup_exists > 0 THEN
        INSERT INTO {table} SELECT * FROM _backup_{table}_{timestamp}
        ON DUPLICATE KEY UPDATE {columns_update};
        DROP TEMPORARY TABLE _backup_{table}_{timestamp};
    END IF;
END //
DELIMITER ;
CALL _restore_{table}();
DROP PROCEDURE IF EXISTS _restore_{table};
```

---

## 4. 테스트 데이터 값 결정

### 4.1 값 결정 우선순위

```
1. 사용자가 명시적으로 제공한 값 (Request Body/Param 값)
2. 코드에서 확인된 비즈니스 규칙 (Enum 값, Validation 조건)
3. @Column 제약조건 (length, nullable, unique)
4. DB 스키마 기본값 (DEFAULT)
5. 타입별 기본 테스트 값 (아래 표 참조)
```

### 4.2 타입별 기본 테스트 값

| Java 타입 | DB 타입 | 기본 테스트 값 |
|-----------|---------|---------------|
| Long/long | BIGINT | 9900000001 |
| Integer/int | INT | 99001 |
| String | VARCHAR | 'TEST_DATA_{컬럼명}' |
| LocalDateTime | DATETIME | '2099-01-01 00:00:00' |
| LocalDate | DATE | '2099-01-01' |
| BigDecimal | DECIMAL | 99999.99 |
| Boolean/boolean | TINYINT(1) | 1 (true) |
| Enum | VARCHAR/INT | Enum의 첫 번째 값 (코드에서 확인) |
| byte[] | BLOB | NULL (nullable이면) |
| UUID | VARCHAR(36) | 'TEST00000-0000-0000-0000-000000000001' |

### 4.3 Enum 값 결정

```java
// 코드에서 Enum 정의를 찾아 유효한 값을 사용
public enum OrderStatus {
    PENDING, CONFIRMED, SHIPPED, DELIVERED, CANCELLED
}

// @Enumerated(EnumType.STRING) → VARCHAR에 'PENDING' 등 문자열
// @Enumerated(EnumType.ORDINAL) → INT에 0, 1, 2 등 순서값
```

### 4.4 Validation 조건 반영

```java
@NotNull              // → NOT NULL, 반드시 값 제공
@Size(min=2, max=100) // → 길이 2~100 사이의 문자열
@Min(0) @Max(999)     // → 0~999 사이의 숫자
@Email                // → 이메일 형식: 'test@test.com'
@Pattern(regexp="^[A-Z]{3}$") // → 정규식에 맞는 값: 'TST'
@Past                 // → 과거 날짜: '2020-01-01'
@Future               // → 미래 날짜: '2099-12-31'
```

---

## 5. MSA 환경 고려사항

### 5.1 다른 MS의 DB에 데이터 셋업

```sql
-- MS 간 API 호출이 있는 경우:
-- 호출 대상 MS의 DB에도 사전 데이터가 필요할 수 있음

-- 예: order-service → payment-service 호출
-- payment-service DB에 결제 수단 정보가 필요

-- [payment-service DB]
-- 주의: 이 SQL은 payment-service의 DB에서 실행해야 합니다
USE payment_service_db;  -- 또는 해당 DB 연결 정보로 실행

INSERT INTO payment_methods (id, user_id, type, card_number_masked)
VALUES (9900000001, 9900000001, 'CREDIT_CARD', 'XXXX-XXXX-XXXX-9999');
```

### 5.2 Kafka 이벤트 의존성

```
Kafka 이벤트에 의존하는 API의 경우:
- Producer 쪽: 이벤트가 발행될 조건의 데이터 셋업
- Consumer 쪽: 이벤트 수신 후 처리에 필요한 데이터 셋업
- 테스트 시: Kafka를 통한 실제 이벤트 대신 직접 DB 삽입 또는 Mock 필요
```

### 5.3 외부 콜백 의존성

```
Socket 요청 → 외부 처리 → REST 콜백 패턴:
- 콜백 수신 Controller의 DB 연산도 분석 대상
- 콜백이 오지 않는 테스트 시나리오도 고려 (타임아웃 등)
- 셋업: 콜백이 참조하는 데이터도 준비
```

---

## 6. 트랜잭션 관리

### 6.1 셋업 스크립트 트랜잭션

```sql
-- 전체 셋업을 하나의 트랜잭션으로 실행
START TRANSACTION;

-- ... 모든 셋업 SQL ...

-- 검증
SELECT 'SETUP VERIFICATION' AS phase;
SELECT COUNT(*) AS order_count FROM orders WHERE id = 9900000001;
SELECT COUNT(*) AS item_count FROM order_items WHERE order_id = 9900000001;
-- ... 각 테이블별 검증 쿼리

COMMIT;
-- 실패 시: ROLLBACK;
```

### 6.2 티어다운 스크립트 트랜잭션

```sql
-- 전체 티어다운을 하나의 트랜잭션으로 실행
START TRANSACTION;

-- FK 제약조건 일시 비활성화 (필요시)
SET FOREIGN_KEY_CHECKS = 0;

-- ... 모든 티어다운 SQL ...

-- FK 제약조건 재활성화
SET FOREIGN_KEY_CHECKS = 1;

-- 검증
SELECT 'TEARDOWN VERIFICATION' AS phase;
SELECT COUNT(*) AS remaining FROM orders WHERE id = 9900000001;
-- 예상: 0 (테스트 데이터 삭제됨)

COMMIT;
```
