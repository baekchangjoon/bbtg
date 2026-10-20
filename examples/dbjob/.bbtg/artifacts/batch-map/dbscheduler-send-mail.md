# dbscheduler:send-mail Batch Map

- kind: db_job
- lib: dbscheduler
- adapter: dbscheduler_v16 (DbScheduler16Adapter)
- version: 16.12.0 (source=probe, confirmed=True)
- source_file: src/main/java/com/example/dbjob/tasks/SendMailTaskConfig.java
- file_stem: dbscheduler-send-mail
- start_method: com.example.dbjob.service.MailService.send (lambda=True, async=False, transactional=False)
- generation: supported

## 트리거

| 항목 | 값 |
|---|---|
| kind | dbscheduler.onetime |
| path | inject |
| mode | inject |
| job_retries | - |
| schedule.raw | - |
| schedule.resolved | - |
| schedule.effective | - |
| externalized | - |
| property | - |
| parsed.kind | - |
| zone | - |

SUT 오버라이드:

- `--db-scheduler.polling-interval=1s`
- `--db-scheduler.delay-startup-until-context-ready=true`
- `--jobrunr.background-job-server.enabled=false`
- `--jobrunr.dashboard.enabled=false`
- `--jobrunr.miscellaneous.allow-anonymous-data-usage=false`
- `--app.jobs.settle-cron=-`
- `--app.dbs.sync-schedule=-`
- `--spring.batch.job.enabled=false`
- `--spring.quartz.auto-startup=false`

## 데이터

| 항목 | 값 |
|---|---|
| encoding | java_custom |
| class | com.example.dbjob.mail.MailRequest |
| type | - |
| serializer | java |

## 저장소 meta

| 항목 | 값 |
|---|---|
| tables | tasks=scheduled_tasks |
| far_future | TIMESTAMP '2099-01-01 00:00:00' |

## 격리

- mode: isolated_instance
- forced: -
- injection: supported=True launcher_class=org.springframework.boot.loader.launch.PropertiesLauncher

## 경고

- 없음
