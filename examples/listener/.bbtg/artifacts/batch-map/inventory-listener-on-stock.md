# com.example.order.listener.InventoryListener#onStock Batch Map

- kind: message_listener
- broker: rabbitmq
- source_file: ${WORK_DIR}/gen/order-listener/src/main/java/com/example/order/listener/InventoryListener.java
- file_stem: inventory-listener-on-stock
- start_method: void onStock(StockUpdated stock) (async=False, transactional=False)
- generation: supported
- runtime_verified: True

## 목적지

| 항목 | 값 |
|---|---|
| name | stock.q |
| externalized | True |
| property | app.rabbit.stock-queue |
| source | application |
| extra_topics | - |
- rabbit input: exchange=inventory type=topic key=stock.updated queue=stock.q
- rabbit dlq: exchange=inventory.dlx type=direct key=stock.dead queue=stock.dlq

## 격리

- mode: shared_correlated
- forced: -
- pending_choice: False
- reason: tid 상관 sku → STOCK.sku
- supported_modes: shared_correlated, serialized
- run_schema: True (db=mysql, schema_template=orderdb_${TID})
- injection: supported=True isolation_ok=True

## 완료 장벽

- mode: offset_commit
- extra_timeout_ms: 0
- reason: Rabbit 큐 소진 장벽(§2.3) — confirm 후 ready·unacked 0

## tid 상관

- mode: payload_field
- field: sku
- candidates: sku
- numeric_fields: qty
- reason: sku → STOCK.sku

## 오류 처리

- handler: RetryInterceptor (source=factory:retryingFactory)
- backoff: -
- dlt: -

## 동거 작업

| kind | name |
|---|---|
| message_listener | com.example.order.listener.AuditListener#onAudit |
| message_listener | com.example.order.listener.CouponListener#onCoupon |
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
- partition_keys: sku
- 테이블 STOCK: insert

## 경고

- 없음
