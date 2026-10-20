# jobrunr:heartbeat Batch Map

- kind: db_job
- lib: jobrunr
- adapter: jobrunr_v9 (JobRunr9Adapter)
- version: 9.0.1 (source=probe, confirmed=True)
- source_file: src/main/java/com/example/dbjob/jobs/HeartbeatJobs.java
- file_stem: jobrunr-heartbeat
- start_method: com.example.dbjob.jobs.HeartbeatJobs.ping (lambda=False, async=False, transactional=False)
- generation: unsupported — target_reexec: 하드코딩 스케줄 PT30S(interval) 주기 30s ≤ 관측 창 640s — 대상이 관측 중 재실행

## 트리거

| 항목 | 값 |
|---|---|
| kind | jobrunr.recurring |
| path | unsupported |
| mode | - |
| job_retries | - |
| schedule.raw | PT30S |
| schedule.resolved | PT30S |
| schedule.effective | PT30S |
| externalized | False |
| property | - |
| parsed.kind | interval |
| zone | - |

SUT 오버라이드:

- `--jobrunr.background-job-server.enabled=true`
- `--jobrunr.background-job-server.poll-interval-in-seconds=5`
- `--jobrunr.jobs.default-number-of-retries=0`
- `--jobrunr.jobs.retry-back-off-time-seed=3600`
- `--jobrunr.dashboard.enabled=false`
- `--jobrunr.miscellaneous.allow-anonymous-data-usage=false`
- `--db-scheduler.polling-interval=1s`
- `--db-scheduler.delay-startup-until-context-ready=true`
- `--app.jobs.settle-cron=-`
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

- mode: None
- forced: -
- injection: supported=True launcher_class=org.springframework.boot.loader.launch.PropertiesLauncher

## 경고

- 없음
