# com.example.order.listener.OrderEventListener#onOrderCreated Test Plan (listener)

- broker: `kafka` / generation: `supported`

## 필수 테스트 케이스

| 케이스 | 장벽 | 격리 | 기대 | 관측 | generation |
|---|---|---|---|---|---|
| `happyPath_onOrderCreated` | offset_commit | shared_correlated | db_row_tid | db | supported |
| `invalidPayload_onOrderCreated` | offset_commit | shared_correlated | db_unchanged, dlt_tid | db, dlt | supported |
| `poisonMessage_onOrderCreated` | offset_commit | shared_correlated | db_unchanged, dlt_tid | db, dlt | supported |
| `duplicateDelivery_onOrderCreated` | offset_commit | shared_correlated | db_single_row | db | supported |
