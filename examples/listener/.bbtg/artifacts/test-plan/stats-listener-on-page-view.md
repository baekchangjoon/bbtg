# com.example.order.listener.StatsListener#onPageView Test Plan (listener)

- broker: `kafka` / generation: `supported`

## 필수 테스트 케이스

| 케이스 | 장벽 | 격리 | 기대 | 관측 | generation |
|---|---|---|---|---|---|
| `isolatedHappyPath_onPageView` | offset_commit | isolated_instance | db_exact | db | supported |
| `poisonMessage_onPageView` | offset_commit | isolated_instance | db_unchanged, dlt_tid | db, dlt | supported |
| `duplicateDelivery_onPageView` | offset_commit | isolated_instance | db_single_row | db | supported |
