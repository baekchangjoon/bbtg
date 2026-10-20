# dbscheduler:send-mail Test Plan (dbjob)

- lib: `dbscheduler` / trigger: `dbscheduler.onetime` (db) / 격리: `shared_correlated` / generation: `supported`

## 필수 테스트 케이스

| 케이스 | 기대 |
|---|---|
| `success_dbschedulerSendMail` | succeeded, db_result |
| `externalDependencyError_dbschedulerSendMail_partner` | failed, db_unchanged, wiremock_count |
| `dataVariant_dbschedulerSendMail_nullField` | defined_result |
| `dataVariant_dbschedulerSendMail_maxLength` | defined_result |
