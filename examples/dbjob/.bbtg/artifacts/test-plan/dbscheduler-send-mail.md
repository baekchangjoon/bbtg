# dbscheduler:send-mail Test Plan (dbjob)

- lib: `dbscheduler` / trigger: `dbscheduler.onetime` (inject) / 격리: `isolated_instance` / generation: `supported`

## 필수 테스트 케이스

| 케이스 | 기대 |
|---|---|
| `success_dbschedulerSendMail` | succeeded, db_result |
| `externalDependencyError_dbschedulerSendMail_partner` | failed, db_unchanged, wiremock_count |
| `injectSuccess_dbschedulerSendMail` | invoke_ok, db_result |
| `injectFailure_dbschedulerSendMail` | invoke_error, exception_fqn, db_unchanged |
