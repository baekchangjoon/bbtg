# com.example.order.listener.StatsListener#onPageView Batch Map

- kind: message_listener
- broker: kafka
- source_file: ${WORK_DIR}/gen/order-listener/src/main/java/com/example/order/listener/StatsListener.java
- file_stem: stats-listener-on-page-view
- start_method: void onPageView(PageView view) (async=False, transactional=False)
- generation: supported
- runtime_verified: True

## 목적지

| 항목 | 값 |
|---|---|
| name | page-views |
| externalized | True |
| property | app.kafka.pageview-topic |
| source | application |
| extra_topics | - |

- group: stats-svc (source=groupId, auto_offset_reset=latest)

## 격리

- mode: isolated_instance
- forced: -
- pending_choice: False
- reason: 상관 none + 목적지 외부화 + 주입·격리 확인
- supported_modes: isolated_instance, serialized
- run_schema: True (db=mysql, schema_template=orderdb_${TID})
- injection: supported=True isolation_ok=True

## 완료 장벽

- mode: offset_commit
- extra_timeout_ms: 0
- reason: -

## tid 상관

- mode: none
- field: -
- candidates: day
- numeric_fields: -
- reason: 집계형 — 같은 행을 증감(c = c ± …)하므로 단언 범위 한정 불가

## 오류 처리

- handler: DefaultErrorHandler (source=bean:kafkaErrorHandler)
- backoff: {'kind': 'fixed', 'interval_ms': 200, 'max_attempts': 3}
- dlt: page-views.DLT

## 동거 작업

| kind | name |
|---|---|
| message_listener | com.example.order.listener.AuditListener#onAudit |
| message_listener | com.example.order.listener.CouponListener#onCoupon |
| message_listener | com.example.order.listener.InventoryListener#onStock |
| message_listener | com.example.order.listener.OrderEventListener#onOrderCreated |
| message_listener | com.example.order.listener.PaymentListener#onPayment |
| message_listener | com.example.order.listener.SlowListener#onSlow |
| message_listener | com.example.order.listener.SlowRabbitListener#onSlow |
| message_listener | com.example.order.listener.TallyListener#onTally |
| scheduled_method | com.example.order.schedule.OutboxPublisher#publishPending |

- shared_overrides: --app.outbox.cron=-

## 병렬 격리 판정

- verdict: partitioned
- partition_keys: -
- 테이블 PAGE_STATS: insert

## 경고

- 없음
