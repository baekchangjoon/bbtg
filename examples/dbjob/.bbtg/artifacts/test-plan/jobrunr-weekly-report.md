# jobrunr:weekly-report Test Plan (dbjob)

- lib: `jobrunr` / trigger: `jobrunr.recurring` (db) / 격리: `isolated_instance` / generation: `supported`

## 필수 테스트 케이스

| 케이스 | 기대 |
|---|---|
| `success_jobrunrWeeklyReport` | succeeded, db_result |
| `noTarget_jobrunrWeeklyReport` | succeeded, db_unchanged |
| `externalDependencyError_jobrunrWeeklyReport_partner` | failed, db_unchanged, wiremock_count |
