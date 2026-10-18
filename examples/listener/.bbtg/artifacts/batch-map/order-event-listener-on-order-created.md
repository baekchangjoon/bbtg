# com.example.order.listener.OrderEventListener#onOrderCreated Batch Map

- kind: message_listener
- broker: kafka
- source_file: ${WORK_DIR}/gen/order-listener/src/main/java/com/example/order/listener/OrderEventListener.java
- file_stem: order-event-listener-on-order-created
- start_method: void onOrderCreated(OrderCreated event) (async=False, transactional=True)
- generation: supported
- runtime_verified: True

## 목적지

| 항목 | 값 |
|---|---|
| name | orders |
| externalized | True |
| property | app.kafka.order-topic |
| source | application |
| extra_topics | - |

- group: order-svc (source=groupId, auto_offset_reset=latest)

## 격리

- mode: shared_correlated
- forced: -
- pending_choice: False
- reason: tid 상관 orderId → ORDER_LEDGER.order_id
- supported_modes: shared_correlated, isolated_instance, serialized
- run_schema: True (db=mysql, schema_template=orderdb_${TID})
- injection: supported=True isolation_ok=True

## 완료 장벽

- mode: offset_commit
- extra_timeout_ms: 0
- reason: -

## tid 상관

- mode: payload_field
- field: orderId
- candidates: orderId
- numeric_fields: -
- reason: orderId → ORDER_LEDGER.order_id

## 오류 처리

- handler: DefaultErrorHandler (source=bean:kafkaErrorHandler)
- backoff: {'kind': 'fixed', 'interval_ms': 200, 'max_attempts': 3}
- dlt: orders.DLT

## 동거 작업

| kind | name |
|---|---|
| message_listener | com.example.order.listener.AuditListener#onAudit |
| message_listener | com.example.order.listener.CouponListener#onCoupon |
| message_listener | com.example.order.listener.InventoryListener#onStock |
| message_listener | com.example.order.listener.PaymentListener#onPayment |
| message_listener | com.example.order.listener.SlowListener#onSlow |
| message_listener | com.example.order.listener.SlowRabbitListener#onSlow |
| message_listener | com.example.order.listener.StatsListener#onPageView |
| message_listener | com.example.order.listener.TallyListener#onTally |
| scheduled_method | com.example.order.schedule.OutboxPublisher#publishPending |

- shared_overrides: --app.outbox.cron=-

## 병렬 격리 판정

- verdict: partitioned
- partition_keys: orderId
- 테이블 ORDER_LEDGER: insert

## 경고

- 없음
