# com.example.order.listener.AuditListener#onAudit Test Plan (listener)

- broker: `kafka` / generation: `supported`

## 필수 테스트 케이스

| 케이스 | 장벽 | 격리 | 기대 | 관측 | generation |
|---|---|---|---|---|---|
| `serializedDelta_onAudit` | offset_commit | serialized | db_delta | db | supported |
| `poisonMessage_onAudit` | offset_commit | serialized | db_unchanged, dlt_tid | db, dlt | supported |
