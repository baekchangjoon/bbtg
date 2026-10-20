# dbscheduler:notify-user Test Plan (dbjob)

- lib: `dbscheduler` / trigger: `dbscheduler.onetime` (db) / 격리: `shared_correlated` / generation: `supported`

## 필수 테스트 케이스

| 케이스 | 기대 |
|---|---|
| `success_dbschedulerNotifyUser` | succeeded, db_result |
| `failure_dbschedulerNotifyUser` | failed, db_unchanged |
| `dataVariant_dbschedulerNotifyUser_empty` | defined_result |
| `dataVariant_dbschedulerNotifyUser_maxLength` | defined_result |
