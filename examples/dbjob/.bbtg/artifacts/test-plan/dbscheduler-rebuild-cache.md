# dbscheduler:rebuild-cache Test Plan (dbjob)

- lib: `dbscheduler` / trigger: `dbscheduler.onetime` (db) / 격리: `serialized` / generation: `supported`

## 필수 테스트 케이스

| 케이스 | 기대 |
|---|---|
| `success_dbschedulerRebuildCache` | succeeded, db_result |
| `noTarget_dbschedulerRebuildCache` | succeeded, db_unchanged |
| `serializedDelta_dbschedulerRebuildCache` | db_delta |

## 비고

- failure_dbschedulerRebuildCache 미생성: 시작 메서드 소스를 찾지 못해 throw 분기를 판정할 수 없다 (--src-root 지정 권장)
