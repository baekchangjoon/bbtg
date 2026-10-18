# com.example.order.listener.TallyListener#onTally Test Plan (listener)

- broker: `rabbitmq` / generation: `supported`

## 필수 테스트 케이스

| 케이스 | 장벽 | 격리 | 기대 | 관측 | generation |
|---|---|---|---|---|---|
| `isolatedHappyPath_onTally` | offset_commit | isolated_instance | db_exact | db | supported |
| `duplicateDelivery_onTally` | offset_commit | isolated_instance | db_single_row | db | supported |
