# dbscheduler:purge-expired Test Plan (dbjob)

- lib: `dbscheduler` / trigger: `dbscheduler.recurring` (db) / 격리: `isolated_instance` / generation: `supported`

## 필수 테스트 케이스

| 케이스 | 기대 |
|---|---|
| `success_dbschedulerPurgeExpired` | succeeded, db_result |
| `noTarget_dbschedulerPurgeExpired` | succeeded, db_unchanged |

## 비고

- failure_dbschedulerPurgeExpired 미생성: 시작 메서드 소스를 찾지 못해 throw 분기를 판정할 수 없다 (--src-root 지정 권장)
