# com.example.order.listener.SlowListener#onSlow Test Plan (listener)

- broker: `kafka` / generation: `supported`

## 필수 테스트 케이스

| 케이스 | 장벽 | 격리 | 기대 | 관측 | generation |
|---|---|---|---|---|---|
| `happyPath_onSlow` | offset_commit | shared_correlated | db_row_tid | db | supported |
| `poisonMessage_onSlow` | offset_commit | shared_correlated | db_unchanged, dlt_tid | db, dlt | supported |
