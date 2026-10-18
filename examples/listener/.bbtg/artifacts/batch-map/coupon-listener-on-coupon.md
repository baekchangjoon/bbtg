# com.example.order.listener.CouponListener#onCoupon Batch Map

- kind: message_listener
- broker: kafka
- source_file: ${WORK_DIR}/gen/order-listener/src/main/java/com/example/order/listener/CouponListener.java
- file_stem: coupon-listener-on-coupon
- start_method: void onCoupon(CouponUse coupon) (async=False, transactional=False)
- generation: supported
- runtime_verified: True

## 목적지

| 항목 | 값 |
|---|---|
| name | coupons |
| externalized | False |
| property | - |
| source | literal |
| extra_topics | - |

- group: coupon-svc (source=groupId, auto_offset_reset=latest)

## 격리

- mode: shared_correlated
- forced: -
- pending_choice: False
- reason: tid 상관 code → COUPON_USE.code
- supported_modes: shared_correlated, serialized
- run_schema: True (db=mysql, schema_template=orderdb_${TID})
- injection: supported=True isolation_ok=True

## 완료 장벽

- mode: terminal_topic
- extra_timeout_ms: 0
- reason: @RetryableTopic — 원본 오프셋은 즉시 커밋, DLT(coupons-dlt) 또는 DB 성공 상태로 판정

## tid 상관

- mode: payload_field
- field: code
- candidates: code
- numeric_fields: -
- reason: code → COUPON_USE.code

## 오류 처리

- handler: RetryableTopic (source=annotation)
- backoff: {'kind': 'fixed', 'interval_ms': 200, 'max_attempts': 2}
- dlt: coupons-dlt

## 동거 작업

| kind | name |
|---|---|
| message_listener | com.example.order.listener.AuditListener#onAudit |
| message_listener | com.example.order.listener.InventoryListener#onStock |
| message_listener | com.example.order.listener.OrderEventListener#onOrderCreated |
| message_listener | com.example.order.listener.PaymentListener#onPayment |
| message_listener | com.example.order.listener.SlowListener#onSlow |
| message_listener | com.example.order.listener.SlowRabbitListener#onSlow |
| message_listener | com.example.order.listener.StatsListener#onPageView |
| message_listener | com.example.order.listener.TallyListener#onTally |
| scheduled_method | com.example.order.schedule.OutboxPublisher#publishPending |

- shared_overrides: --app.outbox.cron=-

## 병렬 격리 판정

- verdict: partitioned
- partition_keys: code
- 테이블 COUPON_USE: insert

## 경고

- 없음
