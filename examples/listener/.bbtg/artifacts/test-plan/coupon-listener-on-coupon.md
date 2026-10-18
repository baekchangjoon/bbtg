# com.example.order.listener.CouponListener#onCoupon Test Plan (listener)

- broker: `kafka` / generation: `supported`

## 필수 테스트 케이스

| 케이스 | 장벽 | 격리 | 기대 | 관측 | generation |
|---|---|---|---|---|---|
| `happyPath_onCoupon` | terminal_topic | shared_correlated | db_row_tid | db | supported |
| `invalidPayload_onCoupon` | terminal_topic | shared_correlated | db_unchanged, dlt_tid | db, dlt | supported |
| `poisonMessage_onCoupon` | terminal_topic | shared_correlated | db_unchanged, dlt_tid | db, dlt | supported |
