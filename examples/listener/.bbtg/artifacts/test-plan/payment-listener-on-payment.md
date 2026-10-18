# com.example.order.listener.PaymentListener#onPayment Test Plan (listener)

- broker: `kafka` / generation: `supported`

## 필수 테스트 케이스

| 케이스 | 장벽 | 격리 | 기대 | 관측 | generation |
|---|---|---|---|---|---|
| `happyPath_onPayment` | offset_commit | shared_correlated | db_row_tid | db | supported |
| `poisonMessage_onPayment` | offset_commit | shared_correlated | db_unchanged, dlt_tid | db, dlt | supported |
| `retryThenDlt_onPayment_partner` | offset_commit | shared_correlated | dlt_tid, wiremock_count=max_attempts | dlt, wiremock | supported |
| `retryRecovers_onPayment_partner` | offset_commit | shared_correlated | db_row_tid, wiremock_count=2 | db, wiremock | supported |
| `reply_onPayment` | offset_commit | shared_correlated | reply_payload_tid | reply | supported |
