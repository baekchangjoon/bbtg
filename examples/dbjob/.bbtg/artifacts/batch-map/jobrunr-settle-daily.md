# jobrunr:settle-daily Batch Map

- kind: db_job
- lib: jobrunr
- adapter: jobrunr_v9 (JobRunr9Adapter)
- version: 9.0.1 (source=probe, confirmed=True)
- source_file: src/main/java/com/example/dbjob/jobs/SettlementJobs.java
- file_stem: jobrunr-settle-daily
- start_method: com.example.dbjob.jobs.SettlementJobs.settleDaily (lambda=False, async=False, transactional=False)
- generation: supported

## 트리거

| 항목 | 값 |
|---|---|
| kind | jobrunr.recurring |
| path | db |
| mode | nudge |
| job_retries | - |
| schedule.raw | ${app.jobs.settle-cron} |
| schedule.resolved | 0 2 * * * |
| schedule.effective | 0 0 1 1 * |
| externalized | True |
| property | app.jobs.settle-cron |
| parsed.kind | cron |
| zone | - |

SUT 오버라이드:

- `--jobrunr.background-job-server.enabled=true`
- `--jobrunr.background-job-server.poll-interval-in-seconds=5`
- `--jobrunr.jobs.default-number-of-retries=0`
- `--jobrunr.jobs.retry-back-off-time-seed=3600`
- `--jobrunr.dashboard.enabled=false`
- `--jobrunr.miscellaneous.allow-anonymous-data-usage=false`
- `--app.jobs.settle-cron=0 0 1 1 *`
- `--db-scheduler.polling-interval=1s`
- `--db-scheduler.delay-startup-until-context-ready=true`
- `--app.dbs.sync-schedule=-`
- `--spring.batch.job.enabled=false`
- `--spring.quartz.auto-startup=false`

## 데이터

| 항목 | 값 |
|---|---|
| encoding | n/a |
| class | - |
| type | - |
| serializer | - |

## 저장소 meta

| 항목 | 값 |
|---|---|
| tables | jobs=jobrunr_jobs, recurring=jobrunr_recurring_jobs, servers=jobrunr_backgroundjobservers, migrations=jobrunr_migrations, metadata=jobrunr_metadata |
| far_future | TIMESTAMP '2099-01-01 00:00:00' |

## 격리

- mode: isolated_instance
- forced: -
- injection: supported=True launcher_class=org.springframework.boot.loader.launch.PropertiesLauncher

## 경고

- 동거 하드코딩 잡 jobrunr:heartbeat 이 관측 창(640s) 안에 발화할 수 있음(window_risk) — 대상 테이블과 겹치지 않아 진행
