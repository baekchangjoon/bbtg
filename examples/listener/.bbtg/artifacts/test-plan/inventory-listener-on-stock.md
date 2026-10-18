# com.example.order.listener.InventoryListener#onStock Test Plan (listener)

- broker: `rabbitmq` / generation: `supported`

## 필수 테스트 케이스

| 케이스 | 장벽 | 격리 | 기대 | 관측 | generation |
|---|---|---|---|---|---|
| `happyPath_onStock` | offset_commit | shared_correlated | db_row_tid | db | supported |
| `invalidPayload_onStock` | offset_commit | shared_correlated | db_unchanged, dlt_tid | db, dlt | supported |
| `duplicateDelivery_onStock` | offset_commit | shared_correlated | db_single_row | db | supported |
