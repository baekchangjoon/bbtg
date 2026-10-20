# jobrunr:settle-daily Test Plan (dbjob)

- lib: `jobrunr` / trigger: `jobrunr.recurring` (db) / 격리: `isolated_instance` / generation: `supported`

## 필수 테스트 케이스

| 케이스 | 기대 |
|---|---|
| `success_jobrunrSettleDaily` | succeeded, db_result |
| `noTarget_jobrunrSettleDaily` | succeeded, db_unchanged |
