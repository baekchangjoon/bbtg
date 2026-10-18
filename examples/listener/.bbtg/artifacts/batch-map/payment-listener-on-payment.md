# com.example.order.listener.PaymentListener#onPayment Batch Map

- kind: message_listener
- broker: kafka
- source_file: ${WORK_DIR}/gen/order-listener/src/main/java/com/example/order/listener/PaymentListener.java
- file_stem: payment-listener-on-payment
- start_method: PaymentResult onPayment(PaymentRequested req) (async=False, transactional=False)
- generation: supported
- runtime_verified: True

## 목적지

| 항목 | 값 |
|---|---|
| name | payments |
| externalized | False |
| property | - |
| source | literal |
| extra_topics | - |

- group: payment-svc (source=groupId, auto_offset_reset=latest)

## 격리

- mode: shared_correlated
- forced: -
- pending_choice: False
- reason: tid 상관 paymentId → PAYMENT.payment_id
- supported_modes: shared_correlated, serialized
- run_schema: True (db=mysql, schema_template=orderdb_${TID})
- injection: supported=True isolation_ok=True

## 완료 장벽

- mode: offset_commit
- extra_timeout_ms: 0
- reason: -

## tid 상관

- mode: payload_field
- field: paymentId
- candidates: paymentId
- numeric_fields: -
- reason: paymentId → PAYMENT.payment_id

## 오류 처리

- handler: DefaultErrorHandler (source=bean:kafkaErrorHandler)
- backoff: {'kind': 'fixed', 'interval_ms': 200, 'max_attempts': 3}
- dlt: payments.DLT

## 동거 작업

| kind | name |
|---|---|
| message_listener | com.example.order.listener.AuditListener#onAudit |
| message_listener | com.example.order.listener.CouponListener#onCoupon |
| message_listener | com.example.order.listener.InventoryListener#onStock |
| message_listener | com.example.order.listener.OrderEventListener#onOrderCreated |
| message_listener | com.example.order.listener.SlowListener#onSlow |
| message_listener | com.example.order.listener.SlowRabbitListener#onSlow |
| message_listener | com.example.order.listener.StatsListener#onPageView |
| message_listener | com.example.order.listener.TallyListener#onTally |
| scheduled_method | com.example.order.schedule.OutboxPublisher#publishPending |

- shared_overrides: --app.outbox.cron=-

## 병렬 격리 판정

- verdict: partitioned
- partition_keys: paymentId
- 테이블 PAYMENT: insert

## 경고

- 없음
