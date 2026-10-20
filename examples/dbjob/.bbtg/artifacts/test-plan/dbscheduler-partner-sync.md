# dbscheduler:partner-sync Test Plan (dbjob)

- lib: `dbscheduler` / trigger: `dbscheduler.recurring` (db) / 격리: `isolated_instance` / generation: `supported`

## 필수 테스트 케이스

| 케이스 | 기대 |
|---|---|
| `success_dbschedulerPartnerSync` | succeeded, db_result |
| `noTarget_dbschedulerPartnerSync` | succeeded, db_unchanged |
| `externalDependencyError_dbschedulerPartnerSync_partner` | failed, db_unchanged, wiremock_count |
