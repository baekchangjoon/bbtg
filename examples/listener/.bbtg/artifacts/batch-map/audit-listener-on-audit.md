# com.example.order.listener.AuditListener#onAudit Batch Map

- kind: message_listener
- broker: kafka
- source_file: ${WORK_DIR}/gen/order-listener/src/main/java/com/example/order/listener/AuditListener.java
- file_stem: audit-listener-on-audit
- start_method: void onAudit(AuditEvent event) (async=False, transactional=False)
- generation: supported
- runtime_verified: True

## 목적지

| 항목 | 값 |
|---|---|
| name | audit |
| externalized | False |
| property | - |
| source | literal |
| extra_topics | - |

- group: audit-svc (source=groupId, auto_offset_reset=latest)

## 격리

- mode: serialized
- forced: -
- pending_choice: False
- reason: 상관 none + 폴백 불가: 목적지 하드코딩 — 폴백 목적지 <원래>.<tid> 주입 불가
- supported_modes: serialized
- run_schema: True (db=mysql, schema_template=orderdb_${TID})
- injection: supported=True isolation_ok=True

## 완료 장벽

- mode: offset_commit
- extra_timeout_ms: 0
- reason: -

## tid 상관

- mode: none
- field: -
- candidates: actor, action
- numeric_fields: -
- reason: 집계형 — 같은 행을 증감(c = c ± …)하므로 단언 범위 한정 불가

## 오류 처리

- handler: DefaultErrorHandler (source=bean:kafkaErrorHandler)
- backoff: {'kind': 'fixed', 'interval_ms': 200, 'max_attempts': 3}
- dlt: audit.DLT

## 동거 작업

| kind | name |
|---|---|
| message_listener | com.example.order.listener.CouponListener#onCoupon |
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

- verdict: shared_scan
- partition_keys: -
- 테이블 AUDIT_COUNTER: read_write

## 경고

- 없음
