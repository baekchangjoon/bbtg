# 출력 형식 가이드

이 문서는 분석 결과의 최종 출력 형식을 정의합니다.

---

## 1. 분석 요약

### 1.1 API → DB 경로 다이어그램

Mermaid 또는 텍스트 기반으로 출력:

```
API 요청: PUT /api/v1/orders/{orderId}
          Body: { "status": "CONFIRMED" }

[OrderController.updateOrder()]
  │
  ├─ @Valid OrderUpdateRequest 검증
  │
  └─► [OrderService.updateOrderStatus()]
        │
        ├─► [OrderRepository.findById(orderId)]
        │     └─ SELECT * FROM orders WHERE id = ?
        │            └─ 테이블: orders (PK: id)
        │
        ├─► [Order.updateStatus("CONFIRMED")]
        │     └─ 엔티티 필드 변경 (dirty checking)
        │            └─ UPDATE orders SET status=?, updated_at=? WHERE id=?
        │
        ├─► [OrderItemRepository.findByOrderId(orderId)]
        │     └─ SELECT * FROM order_items WHERE order_id = ?
        │            └─ 테이블: order_items (FK: order_id → orders.id)
        │
        ├─► [NotificationService.sendOrderConfirmed(order)]
        │     └─ KafkaTemplate.send("order-confirmed", message)
        │            └─ ⚡ 비동기 Kafka 이벤트 발행
        │
        └─► [PaymentClient.confirmPayment(order.paymentId)]  ← @FeignClient
              └─ POST payment-service/api/v1/payments/{paymentId}/confirm
                     └─ 🌐 외부 MS 호출 (payment-service)
```

### 1.2 텍스트 요약 형식

```
=== 분석 요약 ===
API: PUT /api/v1/orders/{orderId}
마이크로서비스: order-service
분석 일시: {timestamp}

호출 체인:
  OrderController.updateOrder()
  → OrderService.updateOrderStatus()
    → OrderRepository.findById() [READ]
    → OrderItemRepository.findByOrderId() [READ]
    → Order.setStatus() [UPDATE via dirty checking]
    → NotificationService.sendOrderConfirmed() [KAFKA: order-confirmed]
    → PaymentClient.confirmPayment() [REST: payment-service]

DB 연산 요약:
  READ:   orders (1건), order_items (N건)
  UPDATE: orders (1건 - status, updated_at)
  외부:   payment-service REST, Kafka 이벤트

관련 테이블: 2개 (orders, order_items)
외부 의존성: 2개 (payment-service, Kafka)
```

---

## 2. 관련 테이블/컬럼 목록

```
=== 관련 테이블 상세 ===

[1] orders
  - 물리 테이블: orders
  - 엔티티: com.example.order.domain.Order
  - 연산: READ(findById), UPDATE(dirty checking)
  - PK: id (BIGINT, @GeneratedValue IDENTITY)
  - 관련 컬럼:
    | Java 필드    | DB 컬럼      | 타입         | 제약조건          | 연산    |
    |-------------|-------------|-------------|-----------------|--------|
    | id          | id          | BIGINT      | PK, NOT NULL    | READ   |
    | status      | status      | VARCHAR(20) | NOT NULL        | UPDATE |
    | userId      | user_id     | BIGINT      | FK → users.id   | READ   |
    | paymentId   | payment_id  | VARCHAR(36) | NULLABLE        | READ   |
    | updatedAt   | updated_at  | DATETIME    | NOT NULL, @LastModifiedDate | UPDATE |
  - FK 관계:
    - users.id ← orders.user_id (ManyToOne)
    - orders.id → order_items.order_id (OneToMany)
  - 특이사항:
    - @Where(clause = "deleted = false") → Soft Delete
    - @SQLDelete(sql = "UPDATE orders SET deleted = true WHERE id = ?")

[2] order_items
  - 물리 테이블: order_items
  - 엔티티: com.example.order.domain.OrderItem
  - 연산: READ(findByOrderId)
  - PK: id (BIGINT)
  - 관련 컬럼:
    | Java 필드  | DB 컬럼    | 타입       | 제약조건           | 연산  |
    |-----------|-----------|----------|------------------|------|
    | id        | id        | BIGINT   | PK, NOT NULL     | READ |
    | orderId   | order_id  | BIGINT   | FK → orders.id   | READ |
    | productId | product_id| BIGINT   | FK → products.id | READ |
    | quantity  | quantity  | INT      | NOT NULL         | READ |
```

---

## 3. 외부 의존성 목록

```
=== 외부 의존성 ===

[EXT-1] REST API 호출
  대상: payment-service
  메서드: POST
  URL: /api/v1/payments/{paymentId}/confirm
  요청: paymentId (orders.payment_id에서 가져옴)
  응답 사용: confirmResult.transactionId → 로그 기록
  테스트 전략: ⚠️ Mock/Stub 필요
    - WireMock 또는 MockServer로 payment-service 응답 시뮬레이션
    - 또는 payment-service DB에 직접 데이터 셋업 (허용되는 경우)

[EXT-2] Kafka 이벤트
  토픽: order-confirmed
  페이로드: { orderId, userId, status, confirmedAt }
  방향: Producer (발행)
  Consumer: notification-service (추정)
  테스트 전략: ℹ️ API 테스트에서는 발행 자체만 확인
    - Kafka 수신 측은 별도 테스트

[EXT-3] 콜백 (해당 시)
  패턴: Socket → 외부 → REST 콜백
  콜백 URL: POST /api/v1/orders/{orderId}/external-result
  콜백 Controller: OrderCallbackController.receiveExternalResult()
  추가 DB 연산: orders.external_result 컬럼 UPDATE
  테스트 전략: ⚠️ 콜백을 직접 호출하여 시뮬레이션 필요
```

---

## 4. 셋업 SQL

> **batch·scheduled 프로필은 따옴표 없이 쓴다.** 아래 예시의 `'${KEY}'`(문자열 치환)는 http 파이프라인 형식이다. batch·scheduled 테스트(`Db.execute`·`SchemaDb.executeFile`)는 `${KEY}`를 PreparedStatement `?`로 **바인딩**하므로 작은따옴표 안에 두면 `'?'` 리터럴이 되어 값이 들어가지 않는다. 그래서 `VALUES (${ORDER_ID}, ${CUST_ID})`처럼 따옴표 없이 쓰고, 값 일부만 바꿀 때는 `CONCAT('P', ${TID})`처럼 쓴다. `check-test-code`의 `[SQL1]` 규칙이 이 위반을 잡는다(spec 4a §18 E-18).

```sql
-- ================================================================
-- API 테스트 데이터 셋업
-- API: PUT /api/v1/orders/{orderId}
-- 생성일: {timestamp}
-- 실행 대상 DB: order-service DB
-- ================================================================

-- 사전 확인: 테이블 존재 여부
-- SELECT TABLE_NAME FROM information_schema.TABLES
-- WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME IN ('orders', 'order_items', 'users');

START TRANSACTION;

-- ============================================
-- [Step 1] users 테이블 (orders.user_id FK 대상)
-- 목적: 주문의 사용자 참조 무결성 보장
-- 소스: Order.user (@ManyToOne)
-- 의존: 없음 (최상위 부모)
-- 복원: Teardown Step 3
-- ============================================
INSERT INTO users (id, username, email, status, created_at, updated_at)
VALUES ('${USER_ID}', 'TEST_USER', 'test@test.com', 'ACTIVE', NOW(), NOW());

-- ============================================
-- [Step 2] orders 테이블 (대상 테이블)
-- 목적: 변경 대상 주문 데이터 (status='PENDING' → API로 'CONFIRMED'로 변경)
-- 소스: OrderRepository.findById()
-- 의존: users.id = ${USER_ID}
-- 복원: Teardown Step 2
-- ============================================
INSERT INTO orders (id, user_id, status, payment_id, deleted, created_at, updated_at)
VALUES ('${ORDER_ID}', '${USER_ID}', 'PENDING', '${PAYMENT_ID}', false, NOW(), NOW());

-- ============================================
-- [Step 3] order_items 테이블 (orders 자식)
-- 목적: 주문 상세 조회 데이터
-- 소스: OrderItemRepository.findByOrderId()
-- 의존: orders.id = ${ORDER_ID}
-- 복원: Teardown Step 1
-- ============================================
INSERT INTO order_items (id, order_id, product_id, quantity, price, created_at)
VALUES
    ('${ITEM_ID_1}', '${ORDER_ID}', '${PRODUCT_ID_1}', 2, 15000.00, NOW()),
    ('${ITEM_ID_2}', '${ORDER_ID}', '${PRODUCT_ID_2}', 1, 25000.00, NOW());

COMMIT;
```

---

## 5. 티어다운 SQL

```sql
-- ================================================================
-- API 테스트 데이터 복원
-- API: PUT /api/v1/orders/{orderId}
-- 생성일: {timestamp}
-- 실행 대상 DB: order-service DB
-- 주의: 셋업 SQL 실행 후, API 테스트 실행 후에 실행하세요
-- ================================================================

-- ============================================
-- [Step 1] order_items 삭제 (자식 테이블 먼저)
-- 대응 셋업: Step 3
-- ============================================
DELETE FROM order_items WHERE order_id = '${ORDER_ID}';

-- ============================================
-- [Step 2] orders 삭제
-- 대응 셋업: Step 2
-- ============================================
DELETE FROM orders WHERE id = '${ORDER_ID}';

-- ============================================
-- [Step 3] users 삭제
-- 대응 셋업: Step 1
-- ============================================
DELETE FROM users WHERE id = '${USER_ID}';
```

---

## 6. 검증 체크리스트

Phase 7의 체크리스트를 Markdown 형식으로 출력합니다.
SKILL.md의 Phase 7 섹션을 참조하세요.

---

## 7. 수동 확인 필요 항목

```
=== ⚠️ 수동 확인 필요 ===

[MANUAL-1] 동적 쿼리 조건
  위치: OrderSpecification.java:25
  설명: Specification 기반 동적 조건 - 실제 실행 시 어떤 조건이 적용되는지 확인 필요
  영향: 추가 WHERE 조건에 따라 셋업 데이터 조정 필요

[MANUAL-2] 외부 서비스 응답 의존
  위치: OrderService.java:82
  설명: PaymentClient.confirmPayment() 응답값에 따른 분기
  영향: 성공/실패 시나리오별 다른 DB 경로

[MANUAL-3] Stage DB 현재 상태
  설명: 테스트 데이터 PK(9900000001)가 Stage DB에 이미 존재하는지 확인
  조치: 충돌 시 다른 PK 범위 사용

[MANUAL-4] 비동기 처리 타이밍
  위치: Kafka consumer (notification-service)
  설명: order-confirmed 이벤트 수신 후 notification 테이블에 데이터 생성
  영향: 티어다운 시 notification 데이터도 정리 필요할 수 있음
```
