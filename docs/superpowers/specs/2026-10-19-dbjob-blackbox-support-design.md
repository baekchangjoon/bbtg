# DB 기반 분산 스케줄러(JobRunr · db-scheduler) 블랙박스 테스트 지원 설계 (3b차)

> 작성일 2026-10-19. 1차 spec `docs/superpowers/specs/2026-10-16-batch-blackbox-support-design.md`(이하 "1차 spec") §1.1 표 ⑤ 행(DB 기반 분산 스케줄러)을 구현한다. 2차 spec `docs/superpowers/specs/2026-10-17-scheduled-blackbox-support-design.md`(이하 "2차 spec")의 테스트별 스키마·오버라이드 jar·기동 프로브·동거 가드, 3a spec `docs/superpowers/specs/2026-10-18-listener-blackbox-support-design.md`(이하 "3a spec")의 하이브리드 격리·공유 SUT 수명주기를 재사용한다. 3a 브랜치 HEAD `9401c69` 위의 `worktree-batch-dbjob-support`에 쌓는다.
> 범위: **3b차 — JobRunr recurring 잡, db-scheduler RecurringTask·OneTimeTask**. 런타임 기준 조합은 Spring Boot 3 + JobRunr 9.x + db-scheduler 16.x + MySQL 8이다. 다른 버전은 **버전 어댑터**를 추가해 지원할 수 있게 구조화한다(§4).
> 요구사항명세: `docs/superpowers/requirements/2026-10-19-dbjob-blackbox-support-requirements.md`(이 문서 승인 후 작성한다. REQ-301부터 번호를 매긴다).
> 기준 버전: JobRunr 9.0.1(`org.jobrunr:jobrunr`, Boot 3 starter `org.jobrunr:jobrunr-spring-boot-3-starter` — Spring Boot 3.5.16을 provided로 빌드), db-scheduler 16.12.0(`com.github.kagkarlsson:db-scheduler`, starter `db-scheduler-spring-boot-starter`). 라이브러리 내부 동작에 대한 서술은 두 버전의 소스 jar로 확인했다. 런타임에서만 확인할 수 있는 서술은 **"프로브/E2E 실측 대상"**으로 표시한다.

## 1. 배경과 목표

### 1.1 1·2·3a차와 무엇이 다른가

- **스케줄이 DB에 있다.** `@Scheduled`(2차)는 JVM 메모리 안 타이머다. JobRunr·db-scheduler는 다음 실행 시각을 **DB 테이블의 행**으로 관리하고, 여러 노드가 그 행을 폴링해 가져간다. 그래서 테스트가 **행을 조작해서** 트리거할 수 있다. SUT 코드·설정을 건드리지 않는 참 블랙박스 경로다.
- **완료 신호도 DB에 있다.** JobRunr는 잡 행의 `state`(SUCCEEDED/FAILED)를, db-scheduler는 `last_success`/`last_failure`/`consecutive_failures`와 행 삭제(one-time 성공)를 남긴다. 3a의 오프셋·큐 소진 같은 간접 신호가 필요 없다. 이 신호가 완료 장벽이다.
- **라이브러리가 스스로 다시 스케줄한다.** 대상 잡이 끝나면 라이브러리가 다음 실행을 잡는다. 비대상 recurring 잡도 같은 SUT에서 계속 돈다. 그래서 **주차(parking)**, 즉 비대상 실행 시각을 먼 미래로 미는 조작과 동거 가드가 필요하다.
- **버전 의존이 크다.** 메타 테이블 이름·컬럼·상태 값·설정 키·스케줄 문법이 라이브러리 메이저 버전마다 다르다. 판정·생성·실행 코드에 이런 값을 박아 두면 다음 버전에서 전부 고쳐야 한다. 그래서 사용자는 **버전별 값을 어댑터에 격리하라**고 명시적으로 요구했다(§1.2 결정 5).

### 1.2 사용자 결정 (2026-10-19 브레인스토밍)

| # | 결정 | 선택 | 의미 |
|---|---|---|---|
| 1 | 범위 | **recurring 잡 + db-scheduler OneTimeTask** | 진입점: JobRunr `@Recurring`/`scheduleRecurrently`, db-scheduler `RecurringTask`, db-scheduler `OneTimeTask`. JobRunr를 코드에서 `enqueue`/`schedule`하는 잡은 진입점이 아니다. 그 호출자(HTTP 등)의 테스트가 쓸 **"잡 완료 대기" 헬퍼**만 제공한다 |
| 2 | 트리거 | **DB 행 조작 기본 + 주입 폴백** | 기본은 메타 행 조작이다(참 블랙박스). 주입은 DB 경로가 불가능할 때만 쓴다. 주로 one-time task 데이터가 SUT 고유 클래스의 Java 직렬화여서 테스트가 바이트를 만들 수 없는 경우다. 2차 오버라이드 jar를 재사용한다(`DbJobInvokeRunner`) |
| 3 | 격리 | **하이브리드(3a 방식) 3모드** | `shared_correlated`(공유 SUT + run 스키마 + tid 상관), `isolated_instance`(테스트별 스키마 + 테스트별 SUT), `serialized`(공유 SUT + WRITE 락 + 기준선 차분) |
| 4 | 접근 | **A: 패턴 확장 + 공유 SUT 골격 추출** | `inspect-batch --dbjob`(`detect_dbjob.py` + `dbjob_judge.py`), `generate-dbjob-tests`, `run-dbjob-tests` 신설. `run-listener-tests`의 브로커 무관 공유 SUT 수명주기를 `skills/common_lib/shared_sut.py`로 추출한다(수용 조건: 3a selftest·하네스·E2E 동작 불변) |
| 5 | **버전 지침 (사용자 명시 요구)** | **가정 버전으로 구현하되 버전별 값은 어댑터에만** | 판정·생성·실행 로직에 버전별 값을 하드코딩하지 않는다. Python 어댑터(`skills/common_lib/dbjob_adapters/`)와 Java 어댑터(`DbJobAdapter` + 구현 2개)에 격리한다. 새 버전 지원은 "어댑터 파일 2개 + 계약 selftest 케이스 + (선택) 버전 변형 fixture"로 끝나야 하고, 판정기·지시서·실행기는 고치지 않는 것이 목표다. 계약만 구현한 **가짜 어댑터**로 판정기·실행기 selftest가 통과해야 한다(§4.5). Boot 4 starter는 같은 어댑터로 정적 탐지만 하고 런타임은 `unsupported_version`이다. DB 방언 축(MySQL/MariaDB 지원, PostgreSQL은 lock 계열)은 2차 그대로이고 어댑터와 직교한다 |
| 6 | 진행 위임 | "이후 추천·권장으로 진행하고 E2E까지 완료 후 보고" | PR 생성·머지는 사용자에게 묻는다 |
| 7 | 가정(정정 없음) | fixture는 두 라이브러리를 함께 쓰는 Boot 3 앱 하나(`tests/springboot-dbjob`), MySQL 8, 릴리스 1.5.0 | — |

**설계 결정(Ruling, 브리프가 정하지 않은 세부를 이 문서에서 확정):**

- R1. **JobRunr recurring은 `serialized`로 내리지 않는다.** JobRunr 마스터는 recurring마다 "다음 실행분을 미리 만들었다"는 사실을 **메모리 맵**(`ProcessRecurringJobsTask.recurringJobRuns`)에 기억한다. 미리 만든 실행이 끝나도, 원래 예정 시각이 지나기 전에는 새 SCHEDULED 행을 만들지 않는다(`createJobsToSchedule`: `lastRun.isAfter(runStartTime)` → 빈 목록). 그래서 같은 SUT 안에서 같은 recurring을 두 번 트리거할 수 없다. 테스트별 SUT(`isolated_instance`)가 불가능하면 `generation: unsupported`로 둔다(§3.1).
- R2. **시계 독립 트리거.** 당기기(nudge)는 고정 과거 리터럴 `TIMESTAMP '2000-01-01 00:00:00'`, 주차는 고정 미래 리터럴 `meta.far_future`(기본 `TIMESTAMP '2099-01-01 00:00:00'`, `TIMESTAMP` 컬럼이면 2037-12-31 — §2.5)로 쓴다. 완료 판정은 "트리거 시각 이후"가 아니라 **트리거 직전 기준선 대비 변화**로 한다. 그래서 JVM·드라이버·DB 세션 TZ 차이가 판정에 끼어들지 않는다. 2차 시계 규칙(컨테이너 `TZ=UTC`, DB `--default-time-zone=+00:00`, JDBC `connectionTimeZone=UTC`)은 그대로 유지한다.
- R3. **db-scheduler `FixedDelay`는 기동 즉시 1회 실행된다.** `FixedDelay.getInitialExecutionTime(now)`가 `now`를 돌려주기 때문이다(16.12.0 소스). 그래서 db-scheduler recurring에는 `trigger.mode` 두 가지를 둔다. `startup`은 "SUT 기동이 곧 트리거"인 경우이고, `nudge`는 미래 시각 행을 과거로 당기는 경우다(§2.2).
- R4. **락 키 통일.** 브리프의 `dbjob:<task>`(공유)와 `dbjob:<lib>:<name>`(직렬)을 `dbjob:<lib>:<name>` 하나로 통일한다. 키가 다르면 READ와 READ_WRITE가 서로를 기다리지 않는다. 공유 모드도 접근 테이블에 `table:<T>` READ를 건다(1차 대칭 락 규칙). 그래야 `serialized` recurring이 같은 테이블을 바꾸는 동안 상관 테스트가 멈춘다(§5.2).
- R5. **run 스키마 접미사는 `dbj`**(`<base>_T<runId>dbj`). 접두 `<base>_T<runId>`는 3a `shr`과 같아서 2차 누수 패턴 `LIKE '<base>\_T<runId>%'`가 그대로 잡는다. 접미사가 다르므로 두 실행기를 같은 `--run-id`로 돌려도 이름이 충돌하지 않는다.
- R6. **JobRunr 재시도 백오프를 관측 창 밖으로 민다.** `@Job(retries=N)` 하드코딩은 프로퍼티로 0으로 만들 수 없다. 그래서 `jobrunr.jobs.retry-back-off-time-seed=3600`으로 첫 재시도를 1시간 뒤로 밀고(백오프 = seed^실패횟수 초), 판정은 "첫 실패 관측"으로 한다(§2.4). 프로브/E2E 실측 대상.

### 1.3 목표

- JobRunr recurring, db-scheduler recurring/one-time을 **진입점 kind `db_job`**으로 탐지해 `inspect-batch --list`에 올린다. 진입점별로 라이브러리, 어댑터, 트리거 종류·경로, 데이터 인코딩, 상관, 격리 모드, 동거 잡, 생성 가능 여부를 batch-map에 기록한다.
- 세 격리 모드와 DB 행 트리거, 메타 테이블 완료 판정, 비대상 주차, 동거 가드를 제공한다.
- 주입 폴백(`DbJobInvokeRunner`)으로 SUT 고유 클래스 데이터를 쓰는 one-time task를 테스트한다.
- 버전별 값을 어댑터에만 두고, 가짜 어댑터 수용 테스트와 어댑터 격리 lint로 이 구조를 강제한다.
- 1·2·3a차와 같은 품질 게이트를 통과한다: `check-test-code --profile dbjob`, 커버리지 70%, 뮤테이션, Docker E2E, 요구사항 매트릭스 100%.

### 1.4 비목표

- JobRunr `enqueue`/`schedule`(코드 호출) 잡을 진입점으로 다루는 것. 완료 대기 헬퍼만 제공한다(§6.4).
- JobRunr Pro 기능(배치 잡, 대기열 우선순위, 대시보드 API), JobRunr 대시보드 트리거(`POST /api/recurring-jobs/:id/trigger` — 대시보드가 기본 꺼져 있고 잡 id를 돌려주지 않는다).
- db-scheduler `RecurringTaskWithPersistentSchedule`(인스턴스별 영속 스케줄)를 진입점으로 다루는 것. 탐지해서 `unsupported`로 등재하고, 동거 잡으로 기록한다(주차 불가 표시).
- 멀티 노드(클러스터) 경쟁, 데드 실행 회수(heartbeat), 우선순위(`priority`) 순서 검증.
- JobRunr 비-SQL 스토리지(MongoDB·DocumentDB·InMemory). 탐지되면 `unsupported`다.
- PostgreSQL의 run 스키마·테스트별 스키마(2차·3a와 같은 한계).

## 2. 트리거·관측 모델

### 2.1 `trigger.kind`와 경로

`dbjob_judge`가 진입점마다 `trigger.kind`, `trigger.path`(`db|inject|unsupported`), `trigger.mode`(`nudge|startup|insert|inject`)를 정한다. 아래 SQL은 **어댑터가 만드는 템플릿**이다. 테이블·컬럼·상태 값은 어댑터의 `meta`(§4.1)에서 오고, `<jobs>`·`<tasks>`는 테이블 접두·이름 프로퍼티를 해석한 실제 이름이다. `?`는 JDBC 바인딩이다. 판정기·실행기·`DbJobEnv`는 이 문자열을 만들지 않고 어댑터에게 받는다.
- **상태·시각 리터럴도 어댑터 값이다(L-I8).** 아래 SQL의 `'SCHEDULED'`·`'recurring'` 같은 리터럴과 `TIMESTAMP '…'` 상수는 템플릿 안에서 어댑터 `meta.states`·`meta.instance_recurring`·`meta.far_past`·`meta.far_future`로 렌더링된 결과다. 예: `jobrunr_v9` 템플릿 원문은 `… AND state = '{states.scheduled}'`이고 `meta.states = {"scheduled": "SCHEDULED", "succeeded": "SUCCEEDED", "failed": "FAILED", "deleted": "DELETED"}`로 채운다. 판정기·실행기·`DbJobEnv` 소스에는 이 리터럴이 없다(§4.5 lint).

| `trigger.kind` | 식별 근거 | 경로 | 트리거 | 완료 |
|---|---|---|---|---|
| `jobrunr.recurring` | `@Recurring(id, cron\|interval, zoneId)`, `JobScheduler`/`BackgroundJob`/`JobRequestScheduler`의 `scheduleRecurrently(id, …)` | `db` | 미리 만들어진 SCHEDULED 행의 `scheduledAt`을 과거로 당김 | 그 행 `state` |
| `dbscheduler.recurring` | `Tasks.recurring(name, schedule)…execute(…)` 빈, `RecurringTask` 하위 클래스 | `db` | `trigger.mode=nudge`: `task_instance='recurring'` 행의 `execution_time`을 과거로 당김. `trigger.mode=startup`: SUT 기동 시 즉시 실행(§2.2) | `last_success`/`last_failure`/`consecutive_failures` 기준선 대비 변화 |
| `dbscheduler.onetime` | `Tasks.oneTime(name[, DataClass])…execute(…)` 빈, `OneTimeTask` 하위 클래스 | `db`(인코딩 `void\|json\|java_builtin`) 또는 `inject`(`java_custom`) | `task_instance=<tid>` 행 INSERT, 또는 주입 `SchedulerClient.scheduleIfNotExists` | 행 삭제 = 성공, `consecutive_failures ≥ 1` = 실패 |

#### `jobrunr.recurring` (어댑터 `jobrunr_v9`)

JobRunr 마스터의 `ProcessRecurringJobsTask`는 recurring마다 다음 실행분을 **미리(ahead of time)** SCHEDULED 잡 행으로 만든다(`RecurringJob.toScheduledJobs` — 구간 안에 실행분이 없으면 다음 실행 시각으로 1건). `ProcessScheduledJobsTask`는 `state=:state and scheduledAt<=:scheduledAt`(현재 + poll 간격)로 그 행을 골라 enqueue한다. 행을 INSERT하는 방법은 쓰지 않는다. `jobAsJson`이 직렬화된 잡 그래프(람다·인자·상태 이력)라서 테스트가 만들 수 없기 때문이다.

```sql
-- targetRow: 대상 recurring 의 미리 만든 SCHEDULED 행 (생성될 때까지 폴링)
SELECT id, scheduledAt FROM <jobs> WHERE recurringJobId = ? AND state = 'SCHEDULED'
-- nudge: version 은 바꾸지 않는다(jobAsJson 의 version 과 어긋나면 낙관적 잠금 실패)
UPDATE <jobs> SET scheduledAt = TIMESTAMP '2000-01-01 00:00:00' WHERE id = ? AND state = 'SCHEDULED'
-- completionProbe
SELECT state, CASE WHEN jobAsJson LIKE '%FailedState%' THEN 1 ELSE 0 END AS failed_once FROM <jobs> WHERE id = ?
```

1. 대기: `targetRow`가 1행을 돌려줄 때까지 500ms 간격으로 폴링한다. 시한은 `max(allowance, test.dbjob.startup-allowance) + 2 × meta.poll_seconds + 10초`다(`jobrunr_v9`는 `meta.poll_seconds = 5`, 오버라이드 값과 같다). 넘기면 `AssertionError("JobRunr SCHEDULED 행 미생성: recurringJobId=… — 서버 미기동(jobrunr.background-job-server.enabled) 또는 마스터 미선출, backgroundjobservers=<행 수>")`이다.
2. 당기기: 갱신 행 수가 1이면 그 `id`를 트리거 핸들에 기록한다. 0이면(이미 ENQUEUED 등으로 바뀜) 1초 간격으로 최대 5회 `targetRow`부터 다시 한다. 끝내 0이면 `AssertionError("nudge 0행 …")`이다.
3. 완료: `completionProbe`를 500ms 간격으로 폴링하고 어댑터 `interpret`로 해석한다. `SUCCEEDED` → 성공. `FAILED` → 실패. `SCHEDULED`이면서 `failed_once=1` → 실패(재시도 대기, §2.4). `DELETED`·행 없음 → `GONE`(오류). 그 밖(`SCHEDULED`·`ENQUEUED`·`PROCESSING`) → 대기.
4. 근거: JobRunr SQL 스토리지는 `scheduledAt`·`state` 컬럼으로 대상을 고르고, 상태 전이는 `jobAsJson`에서 역직렬화한 잡 객체로 한다. 컬럼만 바꾸면 "이른 시각의 SCHEDULED 잡"으로 보인다. 이 의미와, `FailedState` 문자열이 `jobAsJson` 히스토리에 그 형태로 남는지는 **프로브/E2E 실측 대상**이다(`--probe-startup` ④, E2E-D3).

#### `dbscheduler.recurring` (어댑터 `dbscheduler_v16`)

`RecurringTask`는 스케줄러 시작 시 `task_instance='recurring'` 행이 없으면 넣는다. 성공하면 `execution_time`을 다음 시각으로, `last_success`를 지금으로, `consecutive_failures`를 0으로 갱신한다. 실패하면(`OnFailureReschedule`) `last_failure`와 `consecutive_failures + 1`을 쓰고 다음 시각으로 미룬다.

```sql
-- targetRow (completionProbe 는 아래 one-time 절의 문 — task_instance 바인딩, execution_time 열 추가, Task 17)
SELECT picked, last_success, last_failure, consecutive_failures FROM <tasks> WHERE task_name = ? AND task_instance = 'recurring'
-- nudge
UPDATE <tasks> SET execution_time = TIMESTAMP '2000-01-01 00:00:00' WHERE task_name = ? AND task_instance = 'recurring' AND picked = FALSE
```

1. 기준선: 트리거 직전 `targetRow` 결과(`last_success`, `last_failure`, `consecutive_failures`)를 핸들에 저장한다.
2. 당기기: 갱신 0행(`picked=1`, 실행 중)이면 1초 간격으로 최대 5회 재시도한다.
3. 완료(`interpret("dbscheduler.recurring", row, baseline)`): 행이 없으면 `GONE`. `picked=0`이고 `last_success`가 기준선과 다르면(NULL → 값 포함) 성공, `last_failure`가 기준선과 다르면 실패다. 비교는 값 동일성으로만 하고 시각 대소는 보지 않는다(R2).

#### `dbscheduler.onetime`

```sql
-- insertOneTime (priority 컬럼은 생략 → NULL, consecutive_failures 는 라이브러리 INSERT 와 같게 0 명시;
-- picked 는 FALSE 리터럴 — PostgreSQL BOOLEAN 컬럼과 MySQL tinyint(1) 모두에서 동작, version·consecutive_failures 는 정수)
INSERT INTO <tasks> (task_name, task_instance, task_data, execution_time, picked, version, consecutive_failures) VALUES (?, ?, ?, TIMESTAMP '2000-01-01 00:00:00', FALSE, 1, 0)
-- completionProbe (recurring 과 같은 문 — 어댑터 키 하나, 종류별 해석은 interpret(kind, …))
SELECT picked, last_success, last_failure, consecutive_failures, execution_time FROM <tasks> WHERE task_name = ? AND task_instance = ?
-- execution_time 은 판정에 쓰지 않는다 — 테스트가 완료 결과 행(Completion.row())으로 재주차·다음 실행 시각을 양성 단언한다(REQ-373c·d, Task 17)
-- cleanupOneTime (teardown — 실패한 one-time 은 OnFailureRetryLater 로 행이 남는다)
DELETE FROM <tasks> WHERE task_name = ? AND task_instance = ? AND picked = FALSE
```

- `task_instance`는 tid 기반이다(`<tid>-<n>`). one-time의 기본 완료 처리(`OnCompleteRemove`)는 성공 시 행을 지운다. 그래서 "행 없음"이 성공이다. `consecutive_failures ≥ 1`이면 실패다(기본 `OnFailureRetryLater(5분)`이라 행이 남는다). `picked=1`은 대기다. 해석은 `interpret("dbscheduler.onetime", row, baseline)`이며 baseline 은 쓰지 않는다. `picked` 는 `0/1/t/f/true/false`·Boolean·Number 를 모두 받는다(MySQL `0/1`, PostgreSQL `t/f`).
- `task_data` 인코딩(`data.encoding`):

  | 값 | 조건 | 테스트가 넣는 바이트 |
  |---|---|---|
  | `void` | `Tasks.oneTime(name)`(데이터 클래스 없음) 또는 `Void.class` | `NULL` |
  | `json` | `DbSchedulerCustomizer.serializer()`가 `JacksonSerializer`/`GsonSerializer`를 돌려줌(활성 `@Profile`·조건 평가 포함 — `--spring-profile`, §6.1) | 리터럴 JSON 텍스트의 UTF-8(`DbJobEnv.json("""…""")`) |
  | `java_builtin` | 기본 Java 직렬화 + 데이터 클래스가 `java.*` 직렬화 가능 타입(`String`, 박싱 숫자, `UUID`, `java.time.*`, `HashMap`/`ArrayList`처럼 JDK 원소만 담는 컬렉션) | `JavaSerial.of(<JDK 객체>)` — 테스트 JVM의 `ObjectOutputStream` |
  | `java_custom` | 기본 Java 직렬화 + SUT 고유 클래스 | 만들 수 없음 → `trigger.path = inject`(§2.3) |

  JSON 직렬화기의 `ObjectMapper` 설정(필드 명명 전략 등)은 해석하지 않는다. 지시서는 데이터 클래스 필드 이름을 그대로 쓰고, 맞지 않으면 실패 메시지에 `task_data` 원문을 남긴다(한계 §12).

### 2.2 db-scheduler recurring의 `trigger.mode`

| 스케줄 | 초기 실행 시각(16.12.0) | 대상일 때 `trigger.mode` | SUT 인자(대상) |
|---|---|---|---|
| `FixedDelay` 하드코딩(`Schedules.fixedDelay(…)`) | 기동 즉시(`now`) | `startup` | 없음. 지연 ≤ 관측 창이면 재실행 위험 → `generation: unsupported`(§2.5) |
| 외부화 `Schedules.parseSchedule("${…}")` | 문법에 따름 | `startup` | `--<키>=FIXED_DELAY\|86400s` — 기동 즉시 1회 실행 후 24시간 뒤까지 재실행 없음 |
| `DAILY\|hh:mm`·`Schedules.daily(…)`·`Schedules.cron(…)` 하드코딩 | 다음 일치 시각 | `nudge` | 없음 |

- `startup` 모드는 setup이 SUT 기동보다 먼저 끝나야 한다(DB4). 완료 판정은 `nudge`와 같되 `interpret("dbscheduler.recurring", row, baseline)`의 baseline 이 NULL이다(새 스키마 — `last_success`·`last_failure` 가 NULL이던 것으로 본다). 그래서 `last_success` 가 값으로 바뀌면 `DONE_OK`, 행이 사라지면 `GONE`이다. 종류는 baseline 유무가 아니라 넘겨받은 `kind`로 가른다.
- `serialized`(공유 SUT)에서는 항상 `nudge`다. 기동 즉시 실행분은 준비 게이트가 끝나기를 기다린다(§3.2 ⑤).
- `-`(비활성) 스케줄은 행을 만들지 않으므로 대상이 될 수 없다. `generation: unsupported`(사유 접두 `schedule_disabled:`)다.

### 2.3 주입 폴백 (`trigger.path = inject`)

`java_custom` 데이터의 one-time task 전용이다. 2차 오버라이드 jar 메커니즘(`spring.main.sources` + `PropertiesLauncher loader.path=/bbtg,…`)을 재사용한다.

- 실행: compose `dbjob-isolated` 서비스(§6.7)를 테스트별 스키마로 1회 실행한다. 인자: `--spring.main.sources=io.bbtg.override.BbtgOverrideConfig,io.bbtg.override.DbJobInvokeRunner --bbtg.invoke.mode=block-only --bbtg.dbjob.task=<task_name> --bbtg.dbjob.instance=<tid>-1 --bbtg.dbjob.data-b64=<JSON의 Base64> --bbtg.dbjob.timeout-ms=<n>` + 공통 SUT 오버라이드(§2.6).
- **완료·종료의 소유자는 `DbJobInvokeRunner` 하나다(리뷰 C-I1/G-I1).** 2차 `BbtgOverrideConfig`의 ready 리스너는 항상 `BBTG_INVOKE` 줄을 찍는다 — `target=none`이면 `result=OK`(90~92행), dbjob 주입 argv처럼 `--bbtg.invoke.target`이 **없으면** `result=ERROR exception=InvalidTarget`을 찍고 종료한다(사전 점검 #26). `InvokeLauncher.parseInvoke`는 **첫** `BBTG_INVOKE` 줄을 읽으므로, 이 줄이 남으면 주입 결과와 무관한 거짓 OK가 된다. 그래서 `BbtgOverrideConfig`에 프로퍼티 `bbtg.invoke.mode`(기본 `invoke` = 2차 동작 그대로)를 추가한다. `block-only`이면 `@Scheduled` no-op 차단만 하고 ready 리스너는 아무것도 찍지 않고 반환한다. 2차 selftest·E2E는 기본값이라 불변이다. 추가로 `DbJobEnv.invoke`의 파서(`InvokeLauncher.parseInvoke(stdout, targetPrefix)` 오버로드)는 `target=dbscheduler:`로 시작하는 줄만 받는다. `generate-dbjob-tests` selftest는 `target=none … OK` 줄과 `target=dbscheduler:send-mail … ERROR` 줄이 함께 있는 stdout에서 ERROR가 선택되는지 확인한다.
- `DbJobInvokeRunner`(`ApplicationListener<ApplicationReadyEvent>`, db-scheduler API는 **리플렉션으로만**):
  1. `com.github.kagkarlsson.scheduler.Scheduler` 빈을 얻고, `getSchedulerState().isStarted()`가 될 때까지 100ms 간격으로 최대 30초 기다린다(실패 시 `exception=SchedulerNotStarted`).
  2. 비대상 recurring 주차: `getScheduledExecutions()` 중 `task_instance == "recurring"`이고 `task_name ≠ 대상`인 것을 `reschedule(…, <far_future>)`한다(`--bbtg.dbjob.far-future`로 `meta.far_future`를 받는다 — ISO-8601 Instant 또는 SQL 리터럴 `TIMESTAMP '2099-01-01 00:00:00'`(세션 TZ=UTC 가정), 오프셋·존이 붙은 리터럴은 `InvalidFarFuture`). 주입 SUT에서는 테스트가 기동과 호출 사이에 끼어들 수 없으므로 러너가 직접 주차한다. `reschedule`은 행이 picked 이거나 동시에 지워지면 던지므로(기동 직후 실행되는 비대상 FixedDelay) 행마다 예외를 잡고 패스를 반복해 모두 주차되거나 행이 사라질 때까지 수렴시킨다(`bbtg.dbjob.park-timeout-ms`, 기본 5000ms, §2.5 수렴 취지). 시한 후에도 남으면 ERROR `exception=ParkFailed`(남은 이름·마지막 원인 FQN을 message에 담는다).
  3. `Task` 빈 중 `getName()`이 대상인 것을 찾는다(없으면 `exception=TaskNotFound`, message 에 `candidates: [<이름 목록>]` — 줄 파서 안전을 위해 message 에서 `=` 는 제거된다).
  4. 데이터: 컨텍스트의 `ObjectMapper` 빈(없으면 `com.fasterxml.jackson.databind.ObjectMapper` 리플렉션 생성)으로 Base64 디코드한 JSON을 `task.getDataClass()`로 읽는다. 실패하면 Jackson 예외 FQN이다. JSON 바인딩 가능 여부는 프로브 ⑤가 미리 실측하므로(§2.7, G-I3) `injection.supported=true`인 진입점에서 `exception=JacksonMissing`은 방어 코드일 뿐 정상 경로에서는 나오지 않는다.
  5. `task.instance(<instance>, data)` → `SchedulerClient.scheduleIfNotExists(instance, Instant.now())`. 이미 같은 `task_instance`가 있어 `false`를 돌려주면 ERROR `exception=InstanceExists`다(남은 행을 완료로 오인하지 않는다).
  6. `getScheduledExecution(TaskInstanceId.of(name, instance))`을 200ms 간격으로 폴링한다. 비어 있으면 OK, `getConsecutiveFailures() ≥ 1`이면 ERROR `exception=TaskFailed`, 시한(`bbtg.dbjob.timeout-ms`)을 넘기면 ERROR `exception=InvokeTimeout`이다. 시한은 스케줄 직후부터 세며, 1.의 기동 대기(`min(30초, timeout-ms)`)와 2.의 주차 수렴 시한은 이와 **별도 예산**이다(`DbJobEnv`가 `timeout-ms`를 전체 시한에서 최소 30초 빼서 넘기는 이유).
  7. stdout에 2차 형식 1줄 `BBTG_INVOKE target=dbscheduler:<name> result=OK|ERROR durationMs=<n> [exception=<FQN|코드> message=<1줄>]`을 찍고 `System.exit(SpringApplication.exit(ctx, () -> 0|1))`로 끝낸다.
- 어댑터 연결: `dbscheduler_v16.inject_runner = "DbJobInvokeRunner"`(Java `DbScheduler16Adapter.hints().inject_runner` 같은 값 — `DbJobEnv`가 `io.bbtg.override.<값>`으로 sources 를 조립하고, 없으면 `AssertionError("주입 러너 미지정 …")`). 리플렉션 대상 메서드 이름은 이 러너 안에 있다. 다른 버전이 다른 API를 쓰면 어댑터가 다른 러너 클래스를 지정한다(§4.1 `inject_runner`). 실행기도 같은 값만 쓴다(최종 리뷰 #1): `--build-override` 소스 목록은 `registry.ADAPTERS`의 `inject_runner`에서 모으고, 기동 프로브 ⑤의 sources와 결과 줄 접두(`target=<lib>:`)는 프로브 대상 어댑터에서 얻는다. 격리 lint는 `inject_runner` 값을 금지 토큰으로 본다.
- SUT 컨텍스트에 들어가는 bbtg 빈은 2차 3개 + `DbJobInvokeRunner` 1개, 총 **4개**다. 주입 테스트에서만 들어간다(그레이박스, README 한계 문단). 빈 4개의 **빈 이름**은 `bbtgOverrideConfig`, `bbtgLastSchedulingConfigurerRegistrar`, `bbtgLastSchedulingConfigurer`, `dbJobInvokeRunner`(예상값 — plan Task 10 Step 0이 2차 최소 컨텍스트로 구현 전에 실측해 고정하고, 다르면 이 목록을 고친다, 사전 점검 #23)다. 이와 별개로 `override.jar`의 **클래스** 목록(`jar tf`)은 2차 `BbtgOverrideConfig`·`NoopTaskScheduler`·`InvokeRunner`(+ Quartz가 classpath에 있으면 `QuartzTriggerRunner`) + `DbJobInvokeRunner`(+ 3a 소스가 있으면 `ListenerIsolationConfig`)다. 두 수는 서로 다른 단언이다(C-I3).
- **주입 경로의 동거 가드(C-I11)**: `DbJobEnv.invoke`도 `startInstance`와 같은 기동 전 cron 가드(§2.5 런타임 열)를 거친다. 대상 테이블을 쓰는 비대상 하드코딩 `FixedDelay`(기동 즉시 실행)는 주입 경로에서도 `coexisting_conflict`로 대상을 `unsupported`로 만든다. 대상 테이블과 겹치지 않는 비대상의 기동 직후 실행은 러너의 주차(2.) 전에 일어날 수 있다. 업무 단언에 영향이 없으므로 잔여 경쟁으로 문서화한다(§12).

### 2.4 실패 케이스와 재시도 설정의 상호작용

| 상황 | SUT 인자 | 판정 |
|---|---|---|
| JobRunr, `@Job(retries)` 없음 | `jobrunr.jobs.default-number-of-retries=0` | 첫 실패에 `FAILED`(종단) |
| JobRunr, `@Job(retries=N)` 하드코딩(N ≥ 1) | 위 + `jobrunr.jobs.retry-back-off-time-seed=3600`(R6) | `FAILED → SCHEDULED` 전이 직후 `state=SCHEDULED` + `jobAsJson`에 `FailedState` → "첫 실패". 다음 재시도는 3600초 뒤라 관측 창 밖. 격리 SUT는 테스트가 끝나면 내려간다 |
| db-scheduler one-time, 기본 `OnFailureRetryLater(5분)` | 없음 | `consecutive_failures = 1` → 실패. teardown이 `cleanupOneTime`(`picked = FALSE`)으로 행을 지워 공유 SUT에서 재시도가 일어나지 않게 한다 |
| db-scheduler one-time, 하드코딩 짧은 재시도(`onFailureRetryLater(Duration.ofSeconds(n))`, n < 관측 창) | 없음(코드 값) | 첫 실패 관측은 같다. 관측 전에 재시도가 이미 돌았을 수 있다 → `inspect-batch` 경고. 지시서는 실패 케이스의 WireMock 요청 수를 `≥ 1`로 단언한다 |
| db-scheduler recurring, `OnFailureReschedule`(기본) | 없음 | `last_failure` 변화 → 실패. 다음 시각은 스케줄을 따른다(대상 외부화 `FIXED_DELAY\|86400s`, 하드코딩 FixedDelay는 §2.5 규칙) |

- `failure_*` 케이스의 단언: 업무 DB 불변(완료 장벽 뒤, DB3) + 완료 결과 `failed()`. WireMock 요청 수는 재시도 없음이 보장될 때만 정확히 1로 단언한다.

### 2.5 주차와 동거 가드

**주차(실 스케줄 차단).** 같은 SUT의 비대상 recurring이 테스트 중에 돌면 업무 DB를 바꾼다. 차단은 세 단계다.

1. **외부화 스케줄은 프로퍼티로 막는다**(기동 인자). JobRunr: 비대상 `@Recurring(cron|interval="${k}")`에 `--k=-`(JobRunr에서 `-`는 그 recurring을 **삭제**한다 → 비대상에만 쓴다). db-scheduler: 비대상 `parseSchedule("${k}")`에 `--k=-`(비활성, 기존 행 cancel). JobRunr가 대상 없는 SUT에서는 서버 자체를 끈다(`jobrunr.background-job-server.enabled=false`, 어댑터 `disable_server_args`).
2. **하드코딩 스케줄은 행으로 막는다**(기동 후). 어댑터 `park` 템플릿:
   ```sql
   -- jobrunr_v9 (대상 외 recurring 의 미리 만든 행)
   UPDATE <jobs> SET scheduledAt = <far_future> WHERE state = 'SCHEDULED' AND recurringJobId IS NOT NULL [AND recurringJobId NOT IN (?…)]
   -- dbscheduler_v16
   UPDATE <tasks> SET execution_time = <far_future> WHERE task_instance = 'recurring' [AND task_name NOT IN (?…)] AND picked = FALSE
   -- unparkedCount (이미 주차된 행은 세지 않는다; picked 조건 없음)
   SELECT COUNT(*) FROM <tasks> WHERE task_instance = 'recurring' [AND task_name NOT IN (?…)] AND execution_time <> <far_future>
   ```
   - `[…]`는 keep 목록이 비어 있으면 어댑터가 **생략**한다(`NOT IN ()`은 문법 오류, C-I7). 공유 SUT처럼 recurring 대상이 없는 경우다. parity selftest가 빈 keep 목록 케이스도 비교한다.
   - `unparkedCount`가 **연속 2회 폴링에서 0**이 될 때까지 1초 간격으로 park를 다시 한다(시한 = 준비 시한). 1회 0은 picked 행이 막 풀리기 직전일 수 있다. 루프 의사코드(C-I4):
     ```
     streak = 0
     while streak < 2:
         if now > deadline: fail("park:<마지막 count>")
         execute(park)                       # 매 회 park 를 다시 실행
         try: n = query(unparkedCount)
         except SQLError: n = -1             # SQL 오류는 "0 아님"으로 센다
         streak = streak + 1 if n == 0 else 0
         if streak < 2: sleep(1s)
     ```
     예: count 응답이 `[1, 0, 1, 0, 0]`이면 park는 5회 실행된다.
   - `<far_future>`는 `meta.far_future`다. 기본 `TIMESTAMP '2099-01-01 00:00:00'`이다. 프로브 ②가 시각 컬럼의 `information_schema.COLUMNS.DATA_TYPE`을 읽는다. `datetime`과 PostgreSQL `timestamp with time zone`/`timestamp without time zone`은 기본값을 쓰고, MySQL `timestamp`이면(MySQL `TIMESTAMP`는 2038-01-19까지) `TIMESTAMP '2037-12-31 00:00:00'`으로 바꿔 기록한다(C-I8). `datetime`/`timestamp`가 아닌 형이면 그 lib의 DB 경로를 `unsupported`(사유 접두 `unsupported_time_type:`)로 둔다. `<far_past>`(`2000-01-01`)는 두 형 모두의 범위 안이다. JobRunr는 주차된 행이 SCHEDULED 상태로 남아 있으므로, 메모리상 예정 시각이 지나도 "이미 SCHEDULED 잡이 있음"으로 보고 새 행을 만들지 않는다(`hasJobInQueueOrProcessing`). db-scheduler는 2099가 될 때까지 due가 아니다.
3. **주차할 수 없는 것은 기록한다.** `RecurringTaskWithPersistentSchedule` 인스턴스, 런타임에 `scheduleRecurrently`로 동적 등록되는 id(정적 해석 불가)는 `coexisting[].parkable=false`로 둔다.
4. **사후 검사(G-I3 — 주차 경쟁 검출).** 주차 쿼리와 라이브러리의 행 선점 사이에는 경쟁이 남는다(주차 UPDATE 직전에 이미 picked/ENQUEUED된 실행). 그래서 `unparkedCount`는 picked·진행 중 행도 센다(picked 조건 없음). 또 주차 완료 시각을 `park_epoch`로 기록하고, 테스트 종료 직전(`awaitCompletion` 뒤, `close()` 전)에 어댑터 `nonTargetActivity(keep, park_epoch)`를 실행한다. 두 어댑터 모두 **행 목록**을 돌려주고 `DbJobEnv`가 주차 시 스냅샷과 비교한다(첫 컬럼 = 행 식별자, Task 9 리뷰 판정 I-1). `jobrunr_v9`: `recurringJobId NOT IN (keep)`인 잡 행의 `(id, recurringJobId, state)` — 스냅샷에 없던 행(주차 뒤 생성)이나 상태가 바뀐 행(예: 주차 전 `ENQUEUED` → `SUCCEEDED`)이 위반이고, 주차 전에 이미 끝나 변화가 없는 행(예: 주차 전에 한 번 돈 `heartbeat`의 `SUCCEEDED` 행)은 위반이 아니다. `dbscheduler_v16`: keep 외 recurring 행의 `(task_name, last_success, last_failure)` — 값이 달라진 행이 위반. 보고 이름은 어댑터 `hints().activity_name_column`(없으면 첫 컬럼). 0이 아니면 `AssertionError("비대상 recurring <id> 이 테스트 중 실행됨 — 주차 경쟁; 대상 테이블 단언 신뢰 불가")`로 실패한다. 스냅샷 비교라서 시계와 무관하다. 어댑터가 이 검사를 제공할 수 없으면(`capabilities.non_target_probe == false`) 대상 테이블과 겹치는 하드코딩 동거 잡은 `coexisting_conflict`로 `unsupported`다.

**동거 가드.** 주차 전에 발화하거나, 대상 실행 뒤 관측 창 안에 다시 발화하는 잡을 다룬다. 관측 창 W는 2차 `OBS_WINDOW_SECONDS`(= 10 + 600 + 30 = 640초)를 그대로 쓴다.

| 대상 | 경우 | 정적(`inspect-batch`) | 런타임(`DbJobEnv`) |
|---|---|---|---|
| 비대상 | 하드코딩 고정 주기(JobRunr `interval`, db-scheduler `FixedDelay`)이고 주기 ≤ W, 또는 db-scheduler `FixedDelay`(기동 즉시 실행) | `coexisting[].window_risk=true` + 경고. 그 잡이 쓰는 테이블이 대상 `parallel_safety.tables`와 겹치면 대상을 `generation: unsupported`("동거 하드코딩 잡 <id> 이 주차 전 관측 창 안에 대상 테이블을 씀")로 둔다 | — |
| 비대상 | 하드코딩 cron/`DAILY\|hh:mm` | `coexisting[].cron6`(어댑터가 6필드 Spring cron으로 변환), `zone` 기록 | 인스턴스 기동 전에 2차 `CronEval`로 다음 발화 시각을 계산한다. **기동~주차 완료 구간**(= allowance + 2 × poll + 10초) 안이면 컨테이너를 띄우지 않고 `AssertionError("동거 하드코딩 스케줄 <id> 이 주차 전에 발화 (<시각>) — 이 시각을 피해 실행")` |
| 대상 | db-scheduler 하드코딩 `FixedDelay`이고 지연 ≤ W | 대상 `generation: unsupported`(`target_reexec`: "하드코딩 FixedDelay <n>s ≤ 관측 창 — 대상이 관측 중 재실행") | — |
| 대상 | db-scheduler 하드코딩 `DAILY`/cron(`nudge` 모드, C-I3) | 최소 발화 간격(어댑터 `parse_schedule().min_gap_s`)이 W 이하면 `target_reexec` → `unsupported` | 트리거 직전 `CronEval`로 다음 발화 시각을 계산해 관측 창 안이면 즉시 실패(환경적 우연 — 재시도 가능, 메시지에 "다른 시각에 재실행" 명시). 완료 뒤 대상 행을 `<far_future>`로 **다시 주차**한다(어댑터 `parkTarget`). 그래서 `serialized` 공유 SUT에서 라이브러리가 잡은 다음 시각이 이후 테스트 중에 발화하지 않는다. 다음 테스트는 주차된 행을 그대로 당긴다 |
| 대상 | JobRunr cron/interval(하드코딩·외부화 공통) | 메모이즈(R1) 때문에 원래 예정 시각 전에는 재실행 없음. 하드코딩 interval ≤ W, 또는 하드코딩 cron 최소 간격 ≤ W면 `target_reexec` → `unsupported`(C-I4 — 정적·런타임 일관) | 당기기 직전에 대상 행의 **원래 `scheduledAt`**(어댑터 `originalScheduledAt(row)`)을 읽어, 그 시각이 관측 창 안이면 당기지 않고 즉시 실패한다. 정적 판정을 통과한 대상에서만 남는 **우연한 근접 발화**용이므로 메시지는 "환경적 — 다른 시각에 재실행"이다. 이 가드만은 시각 비교다(UTC 컬럼 대 테스트 JVM UTC, 2차 시계 규칙 전제) |
| 대상 | 외부화 스케줄 | 대상 오버라이드(어댑터 `target_schedule_override`): JobRunr cron `0 0 1 1 *`, interval `P365D`. db-scheduler `FIXED_DELAY\|86400s`(§2.2) | JobRunr는 위 행의 원래 `scheduledAt` 가드를 그대로 거친다 |

- JobRunr `interval` recurring의 첫 실행 시각(생성 시각 + 간격으로 정렬되는지, 기동 직후인지)은 **프로브/E2E 실측 대상**이다(E2E-D3이 `heartbeat`(PT30S) 비대상 테이블 0행으로 확인). 기동 직후로 드러나면 어댑터 `parse_schedule`의 `immediate_initial`만 바꾼다.
- cron 문법 변환은 어댑터 `parse_schedule`이 한다. JobRunr 5필드 cron은 `0 ` 접두로 6필드로 만든다. `L`·`W`·`#` 같은 미지원 토큰은 2차 규칙대로 "발화 가능"으로 보수 처리한다. db-scheduler `DAILY|hh:mm[,hh:mm…]`는 시각별 6필드 cron 목록으로 바꾼다. Python `cron_eval`과 Java `CronEval`, 공유 교차 표는 2차 그대로 쓴다.
- 가드 계산의 "지금"은 테스트 JVM 시계(UTC)다. SUT도 `TZ=UTC`라 같은 기준이다. 잡에 `zoneId`(JobRunr)·cron zone(db-scheduler)이 있으면 그 zone으로 계산한다.

### 2.6 SUT 프로퍼티 오버라이드

어댑터가 역할(대상·공유·주입)별로 만들고, `inspect-batch`가 batch-map `trigger.overrides[]`(테스트별 SUT)와 `shared_overrides[]`(공유 SUT)에 기록한다. 실행기와 `DbJobEnv`는 이 목록을 그대로 붙인다.
- **공유 SUT의 외부화 dbjob 스케줄은 평탄 인자가 아니라 구조화 기록이다(Task 7 리뷰 판정).** 한 진입점은 다른 진입점이 공유 대상인지 모르므로, `shared_overrides[]`에는 외부화 dbjob 스케줄 인자를 넣지 않고 batch-map `shared_schedule_overrides[]`에 앱의 외부화 recurring마다 `{property, entry, disable_value, target_value}`를 1건씩 기록한다. `target_value`는 그 진입점 **자신**이 공유 SUT에서 트리거되는 recurring 대상(`serialized`)일 때만 채우고(`target_schedule_override`), 그 밖은 `null`이다.
- **합성 규칙**(`common_lib/shared_sut.compose_schedule_overrides(maps)`, 실행기 Task 14가 공유 SUT 인자에 붙인다): property별로 ① `target_value`가 있고 `entry`가 이번 run의 공유 진입점이면 `--<property>=<target_value>`(공유 대상의 자기 값이 다른 진입점의 비활성 값을 이긴다 — 서로 다른 값이 둘 이상이면 먼저 나온 값 + 경고), ② 그 밖은 `disable_value`가 있으면 `--<property>=<disable_value>`, ③ 없으면 인자 없음. 나머지 공유 인자는 `shared_overrides[]` 합집합(`merge_sut_args`)이다.

| 어댑터 | 역할 | 인자 |
|---|---|---|
| `jobrunr_v9` | 대상 SUT | `--jobrunr.background-job-server.enabled=true`(기본 `false`), `--jobrunr.background-job-server.poll-interval-in-seconds=5`(SQL 스토리지 최소값), `--jobrunr.jobs.default-number-of-retries=0`, `--jobrunr.jobs.retry-back-off-time-seed=3600`, `--jobrunr.dashboard.enabled=false`, `--jobrunr.miscellaneous.allow-anonymous-data-usage=false` |
| `jobrunr_v9` | 대상 없는 SUT | `--jobrunr.background-job-server.enabled=false`, 위 마지막 두 개 |
| `dbscheduler_v16` | 모든 SUT | `--db-scheduler.polling-interval=1s`, `--db-scheduler.delay-startup-until-context-ready=true` |
| 공통(2차) | 모든 SUT | `--spring.batch.job.enabled=false`, `--spring.quartz.auto-startup=false`, 외부화 `@Scheduled` cron `-` |
| 각 어댑터 | 동거·대상 스케줄 | §2.5 표의 값 |

- `delay-startup-until-context-ready=true`는 스케줄러가 컨텍스트 준비 뒤에 시작하게 한다. 준비 게이트의 "`Started … in N seconds` 로그" 신호(§3.2)와 스케줄러 시작 순서를 맞춘다.
- db-scheduler는 끌 수 있는 안전한 프로퍼티가 없다. `db-scheduler.enabled=false`는 자동 구성을 꺼서 `SchedulerClient`를 주입받는 앱 빈이 기동에 실패한다. 그래서 db-scheduler 대상이 없는 SUT에서도 행 주차로 막는다.
- 사용자가 `inspect-batch --prop`으로 준 값은 실행기에도 같은 `--key=value`로 넘긴다(3a 규칙).

### 2.7 `--probe-startup`의 발화 실측

`run-dbjob-tests --probe-startup`이 별도 compose 프로젝트에서 1회 실측한다(2차 ShedLock 실측과 같은 패턴). 결과는 `.bbtg/artifacts/test-env/dbjob-startup.json`에 남긴다.

| # | 실측 | 기록 필드 |
|---|---|---|
| ① | `dbjob`(원래 entrypoint)를 빈 프로브 스키마 `<base>_probe`로 띄워 `Started … in N seconds`까지 걸린 시간과 `docker stop -t 10` 정상 종료 | `startup_seconds`, `recommended_allowance_seconds`(2차 산식) |
| ② | 앱 사용자 GRANT, DDL 전략 적용 후 어댑터 `required_tables` 존재. 시각 컬럼 `DATA_TYPE`(C-I8), db-scheduler `priority`·`consecutive_failures` nullability(C-I9) | `grant_ok`, `tables_ok`, `libs.<lib>.time_type`, `libs.<lib>.far_future`, `libs.<lib>.column_flags` |
| ③ | 빌드 jar `BOOT-INF/lib/`에서 어댑터 `jar_pattern`으로 라이브러리 버전 확정 | `libs.<lib>.version`, `libs.<lib>.adapter` |
| ④ | 라이브러리별 프로브 대상 1개(잠정 batch-map 중 외부 호출이 가장 적은 진입점)로 트리거 → 완료 판정까지. 결과가 SUCCEEDED든 FAILED든 "발화했다"로 본다 | `libs.<lib>.nudge_ok`, `libs.<lib>.fire_seconds` |
| ⑤ | 주입 대상이 있으면 `dbjob-isolated`를 `--bbtg.invoke.mode=block-only --bbtg.dbjob.probe=json`으로 띄운다. `DbJobInvokeRunner`가 호출 없이 JSON 바인딩 능력(ObjectMapper 빈 또는 classpath 클래스)을 확인해 `BBTG_INVOKE target=dbscheduler:probe result=OK json=bean\|class`를 찍고 exit 0 | `injection_ok`(= `injection_loader_ok` ∧ `injection_override_ok`), `injection_loader_ok`(MANIFEST), `injection_override_ok`(⑤ exit 0), `injection_json_ok`, `loader_path`, `launcher_class` (사전 점검 #18) |

- **④ 대상·판정(Task 15 리뷰 I3).** 프로브 대상은 `trigger.mode`가 `nudge`(one-time은 `insert`)인 진입점만 쓴다. `startup` 모드는 기동 즉시 실행돼 발화를 가를 수 없어 제외하며, lib에 그런 대상뿐이면 `nudge_ok: null`(미측정, 사유 `nudge_skipped`)이고 실패가 아니다. recurring는 nudge UPDATE의 영향 행이 0이면 `targetRow`를 다시 읽고 최대 5번 재시도한다(§2.1 2단계). 발화 성공은 어댑터 완료 해석(`completion_state`)이 종단(`DONE_OK`·`DONE_ERR`·`GONE`)에 이른 것이고 `fire_seconds`는 트리거부터 종단까지다(JobRunr `SUCCEEDED`/`FAILED`/`FailedState` 마커, db-scheduler `picked=false` ∧ `last_success`/`last_failure` 변화, one-time은 행 소실 또는 `consecutive_failures ≥ 1`).
- **실측하지 않은 값은 `null`(I1).** ⑤를 실행하지 않았으면(비-Boot jar, 또는 주입 대상이 없고 `dbjob-isolated`·override.jar도 없음) `injection_override_ok`·`injection_json_ok`는 `null`이고 사유는 `injection_skipped`에 쓴다(`error`가 아니다). `false`는 실측 실패만이다. 판정기는 `loader_ok == false` → `loader`, `override_ok`·`json_ok`가 `null` → `unprobed`로 내린다.
- **`JacksonMissing`(⑤ exit 1)은 실패가 아니라 실측 결과다.** override가 기동했으므로 `injection_override_ok=true`, `injection_json_ok=false`, exit 0이다(판정 `injection_unavailable: json`). 그 밖의 ⑤ 실패는 `injection_override_ok=false` + exit 3이다.
- **`failed_step`·`probe_fatal`(I2).** 결과 파일은 첫 실패 단계 `failed_step`(null | `startup` | `grant` | `jar` | `inject` | `tables` | `nudge`)과 `probe_fatal`(`startup`·`grant`·`jar`·`inject` 실패에만 true)을 가진다. 실행기 precheck는 `probe_fatal` 파일만 거부("--probe-startup 재실행")하고, `inspect-batch`는 fatal 파일을 프로브 없음 + 경고로 다룬다. `tables`·`nudge` 실패는 양쪽이 정상 소비한다(그 lib만 `nudge_failed:`/`unsupported_time_type:`). 정상 종료 확인은 `docker stop -t 10` 뒤 종료 코드 137(SIGKILL)이면 `warning`을 남긴다.
- ④가 실패하면 그 라이브러리의 DB 경로를 `unsupported`로 기록(`nudge_ok=false`, `error`)하고 **exit 3**이다. `inspect-batch`는 이 파일을 읽어 해당 진입점을 `generation: unsupported`("DB 트리거 발화 실측 실패")로 내린다.
- 비-Boot jar이면 ⑤를 건너뛰고 `injection_ok=false`, exit 0이다(2차 규칙). 이때 주입 대상은 `unsupported`다.
- ①②③⑤(Boot 레이아웃인 경우) 중 하나라도 실패하면 결과 파일의 해당 필드를 `false`(①은 `startup_seconds: null`)와 `error`로 기록하고, 프로브 compose 프로젝트·컨테이너·`<base>_probe` 스키마를 정리한 뒤 **exit 3**이다(F-I6). 프로브 중 SIGINT/SIGTERM이면 같은 정리 후 exit 130이다.
- 결과 파일이 JSON으로 읽히지 않거나 필수 필드가 없으면(손상·구버전) `inspect-batch`는 프로브 없음과 같이 다루고 경고하며, 실행기 precheck는 exit 3("--probe-startup 재실행")이다.
- **`injection.supported`의 정의(G-I3)** = Boot 로더 레이아웃 ∧ override.jar 기동(⑤ exit 0) ∧ JSON 바인딩 가능(`injection_json_ok`). 하나라도 거짓이면 `java_custom` 진입점은 `unsupported`(`injection_unavailable: <사유>`)다. 프로브 전 잠정 판정에서는 `injection.supported == "unknown"`이므로 `java_custom` 진입점을 `unsupported`(`injection_unavailable: unprobed`)로 두고, 프로브 뒤 재판정에서 다시 정한다(C-I6).
- **프로브는 잠정 batch-map이 필요하다(C-I6).** 순서: `inspect-batch --list` → 진입점마다 `inspect-batch --dbjob`(이때는 `version.confirmed=false` 잠정 판정) → `--probe-startup`(잠정 batch-map에서 대상 선택) → `inspect-batch --dbjob` 재실행으로 확정(`version.confirmed=true`, `nudge_failed`, `injection_*` 반영). batch-map(kind `db_job`)이 하나도 없이 `--probe-startup`을 부르면 **exit 3**("batch-map 없음 — inspect-batch --dbjob 을 먼저 실행")이다.

## 3. 격리 모드

### 3.1 모드 선택 (`dbjob_judge`)

위에서부터 첫 일치 규칙을 쓴다. `iso_ok`(스키마 격리 가능)는 2차 `_isolation`과 같은 조건이다: MySQL/MariaDB이고, DDL 전략을 판정할 수 있고(§6.7), 업무 코드·스케줄러가 primary `DataSource`를 쓴다(`jobrunr.database.datasource`가 지정되거나 `DbSchedulerCustomizer.dataSource()`가 별도 DataSource를 돌려주면 `false`).

| # | 조건 | `isolation.mode` | `trigger.path` | 비고 |
|---|---|---|---|---|
| 1 | 어댑터 선택 실패(§4.3), `dbjob-startup.json`의 `nudge_ok=false`, 미해석 프로퍼티, 또는 §2.5 정적 판정(`coexisting_conflict`·`target_reexec`) | — | `unsupported` | `generation_reasons`에 해당 접두(§6.2) |
| 2 | `cap.schedule == recurring` + `iso_ok` | `isolated_instance` | `db` | `trigger.mode`는 `cap.trigger_steps`·`immediate_initial`에서 |
| 3 | `cap.schedule == recurring` + `!iso_ok` + `!cap.retriggerable_in_same_instance` | — | `unsupported` | R1(`jobrunr_v9`) |
| 4 | `cap.schedule == recurring` + `!iso_ok` + `cap.retriggerable_in_same_instance` | `serialized` | `db` | `nudge`(`dbscheduler_v16`) |
| 5 | `cap.schedule == onetime` + `cap.data_writable(data.encoding) == false` + `cap.supports_inject` + `injection.supported` + `iso_ok` | `isolated_instance` | `inject` | `java_custom` |
| 6 | 5의 인코딩 조건 + 그 밖 | — | `unsupported` | "테스트가 만들 수 없는 데이터 + 주입 불가" |
| 7 | `cap.schedule == onetime` + `correlation.mode ∈ {payload_field, numeric_range, instance_id}` + 주차 불가 동거 잡(`parkable=false`)과 테이블 비중첩 | `shared_correlated` | `db` | |
| 8 | `cap.schedule == onetime` + `correlation.mode = uncertain` | `serialized` + `pending_choice=true` | `db` | 3a와 같은 보수 기본값. 지시서 확인 질문으로 변경 |
| 9 | `cap.schedule == onetime` + `iso_ok` | `isolated_instance` | `db` | 상관 불가 |
| 10 | 그 밖 | `serialized` | `db` | PostgreSQL·권한 없음·DDL 판정 불가 |

- **판정은 kind 문자열이 아니라 어댑터 능력(`cap`)으로 한다(C-I5).** `cap = adapter.capabilities(trigger.kind)`(§4.1)이다. 표 비고의 어댑터 이름은 현재 두 어댑터의 능력값을 보인 설명일 뿐이다. `dbjob_judge.py`에는 kind 리터럴 분기가 없다(§4.5 lint).

- 강제 플래그 `inspect-batch --dbjob-isolation shared_correlated|isolated_instance|serialized`(3a처럼 별도 플래그, `--dbjob` 없이 주면 exit 2):
  - `shared_correlated`를 recurring에 강제하면 거부(exit 2, "recurring 은 tid 상관 불가")다.
  - `serialized`를 `cap.retriggerable_in_same_instance == false`인 진입점(현재 `jobrunr.recurring`)에 강제하면 거부(exit 2, R1)다.
  - `shared_correlated`·`serialized`를 쓰기 불가 데이터(`cap.data_writable(data.encoding) == false`, 현재 `java_custom`) one-time에 강제하면 거부(exit 2, "주입 경로는 isolated_instance 만 가능")다. DB 경로로 행을 만들 수 없다(Task 7 리뷰 판정, REQ-319f).
  - `isolated_instance`를 `!iso_ok`에 강제하면 경고와 함께 유지한다.
  - `shared_correlated`를 상관 `none`에 강제하면 "거짓 실패 가능" 경고와 함께 유지한다.
- 런타임 스키마 권한은 실행기 precheck가 확인한다. 권한이 없으면 `isolated_instance` 테스트가 있는 run은 exit 3이다. 이때 `inspect-batch --dbjob-isolation serialized`로 다시 판정하라고 안내한다(`jobrunr.recurring`은 대안 없음).
- `parallel_safety.verdict`: `shared_correlated`·`isolated_instance` → `partitioned`, `serialized` → `shared_scan`(3a와 같은 매핑).

**상관(`correlation`)**: 3a `listener_judge`의 데이터 흐름 추적(`_walk`, `correlation`)을 재사용한다. 페이로드 자리에 one-time의 **데이터 클래스 필드**(`inst.getData().getX()` 또는 데이터 파라미터의 getter)를 넣는다. 추가 모드 `instance_id`는 핸들러가 `taskInstance.getId()`를 DB 쓰기(INSERT 값, UPDATE/DELETE 키)에 쓰는 경우다. tid가 곧 인스턴스 id이므로 데이터가 `void`여도 상관이 걸린다. 집계형(`x = x + 1`), upsert 증감, SELECT 전용 사용은 3a 규칙 그대로 `none`/`uncertain`이다.

### 3.2 공유 SUT (`shared_correlated`, `serialized`)

`run-dbjob-tests`가 테스트 JVM보다 먼저 1개를 띄우고 마지막에 내린다. 수명주기 코드는 `common_lib/shared_sut.py`(§6.10)를 쓴다.

1. run 스키마 `<base>_T<runId>dbj`를 만든다(R5). 레지스트리 `+`를 CREATE보다 먼저 쓰고, GRANT를 한 뒤 DDL을 적용한다(§6.7 DDL 전략).
2. `docker compose run -d --name bbtg-<RUN>-dbjob --label bbtg.run=<RUN> -e JAVA_TOOL_OPTIONS=<jacoco> dbjob --spring.datasource.url=<run 스키마> <shared_overrides 합집합> <compose_schedule_overrides 결과(§2.6 합성 규칙)> <--prop>`으로 띄운다.
3. **준비 게이트**(필수, 시한 `--ready-timeout` 기본 120초, 폴링 1초). 전부 성립해야 테스트를 시작한다.
   - ① 컨테이너 `running`(매 루프 확인 — 죽으면 즉시 exit 3 + 로그 tail)
   - ② 로그에 `Started … in N seconds`(2차 `parse_started_seconds`)
   - ③ 공유 모드 대상이 있는 라이브러리의 어댑터 `required_tables`가 run 스키마에 존재(`information_schema.TABLES`). 서버를 끈 라이브러리의 자동 생성 여부는 보지 않는다
   - ④ batch-map `coexisting[]`과 대상 중 **활성 recurring 행**이 모두 존재. 프로퍼티로 비활성화한 것과, 서버를 끈 JobRunr의 것은 제외한다
   - ⑤ 주차: 공유 SUT에서 대상이 아닌 recurring 행(공유 모드에는 recurring 대상이 `serialized` db-scheduler뿐이다)을 모두 `<far_future>`로 미루고, `unparkedCount`가 연속 2회 0인지 확인. `serialized` db-scheduler recurring 대상은 `picked=0`(기동 즉시 실행분이 끝남). 연속 0 횟수는 ①~④가 모두 충족된 폴링에서만 센다 — 앞 항목이 하나라도 미준비면 0으로 되돌린다(행이 나중에 생기면 그 뒤 연속 2회 0이 다시 필요, Task 14 리뷰 I2). `picked` 확인은 어댑터 `stuck_column`(§4.1)이 있을 때만 하고 그 이름의 컬럼을 `targetRow`에서 읽는다(I1)
   - 시한을 넘기면 `"준비 게이트 시한 초과"`(3a 정본 문구) + 미준비 항목(예: `tables:scheduled_tasks`, `recurring:purge-expired`, `park:2`) + 로그 tail, exit 3이다.
   - 3a 게이트와 달리 **메시지 유실 문제는 없다.** 행은 DB에 남아 있으므로, 스케줄러가 늦게 시작해도 one-time INSERT는 처리를 기다릴 뿐이다. 게이트의 목적은 주차 완료와 시간 예산이다.
4. 테스트 sys prop: `test.dbjob.shared.db-url`(호스트 기준 run 스키마), `test.dbjob.shared.container`, `test.db.url`(= run 스키마, 3a Ruling 20과 같은 이유).
5. 종료: `docker stop -t 10` → `docker rm`(JaCoCo `dumponexit`) → run 스키마 DROP → 레지스트리 `-`.

**DB 방언 매트릭스(G-I2)** — 공유 SUT 단계별 동작:

| 단계 | MySQL/MariaDB | PostgreSQL |
|---|---|---|
| run 스키마 | `<base>_T<runId>dbj` 생성(`run_schema=true`) | 만들지 않음(`run_schema=false`, 3a `run-listener-tests`와 같은 규칙). 공유 SUT는 compose `dbjob`의 기본 `SPRING_DATASOURCE_URL`(기본 DB)에 붙는다 |
| JDBC URL·TZ | `connectionTimeZone=UTC`(MariaDB `timezone=UTC`) | `prepare-test-env`가 `jdbc:postgresql://db:5432/<db>?options=-c%20TimeZone=UTC`로 쓰고, 호스트 `--db-url`에 이 파라미터가 없으면 실행기가 경고 후 부착한다 |
| DDL | run 스키마에 `ddl_files` 적용 | `init-db/04-dbscheduler-postgresql.sql`이 볼륨 최초 초기화로 적용된다. 런타임 precheck가 `docker compose exec -T db psql -U <admin> -d <db> -tA -c "SELECT 1 FROM information_schema.tables WHERE table_name = '<meta.tables.tasks>'"`(`-tA`·`-c`는 별도 인자, SQL은 마지막 인자 하나)로 존재를 확인하고, 없으면 exit 3("볼륨 재생성(`down -v`) 또는 DDL 수동 적용") |
| 게이트·주차 SQL 실행 | `mysql_command`(2차) | `shared_sut.db_exec_command(dialect)`가 `psql -tA` 명령을 만든다 |
| 스키마 권한 precheck | 실행 | 생략. `isolated_instance` 테스트가 있으면 exit 3(§3.1 — PostgreSQL은 `iso_ok=false`) |
| 정리·누수 | run 스키마 DROP + 스키마 누수 검사 | tid 범위 teardown(테스트 책임). 누수 검사는 컨테이너만(기본 DB는 실행기 소유가 아니므로 지우지 않는다) |

**데이터 규칙**: `shared_correlated` 테스트는 tid 범위로 setup·teardown하고 `DbJobEnv.sharedDb()`로만 접근한다(1차 정적 `Db` 금지, DB5). one-time 행은 `finally`에서 `cleanup`(picked=0 삭제)한다. `serialized`는 기준선 → 트리거 → 완료 → 차분 순서로 단언한다(3a §3.5와 같음).

### 3.3 테스트별 인스턴스 (`isolated_instance`)

스키마가 테스트마다 다르므로 3a의 목적지·group 가로채기 같은 장치가 필요 없다. DB 경로 인스턴스는 **원래 entrypoint**(`dbjob` 서비스)로 띄운다(참 블랙박스). 주입 대상만 `dbjob-isolated`(오버라이드 jar)를 쓴다.

`DbJobEnv.startInstance(tid, stem, schema, extraArgs, allowance)`(AutoCloseable `Instance`):

1. 테스트가 `TestSchema.create(tid)`를 먼저 연다(2차 템플릿). DDL 전략에 따라 db-scheduler 테이블 DDL을 적용한다. JobRunr 테이블은 앱이 기동 시 자동 마이그레이션한다.
2. setup SQL·WireMock 스텁을 등록한다(DB4).
3. 동거 가드(§2.5 런타임 열)를 계산하고, 걸리면 기동하지 않고 실패한다.
4. `docker compose run -d --name bbtg-<RUN>-<tid> --label bbtg.run=<RUN> -e TZ=UTC -e JAVA_TOOL_OPTIONS=<jacoco> dbjob --spring.datasource.url=<schema.containerJdbcUrl()> <trigger.overrides[]> <extraArgs>`로 띄운다. run record `state=STARTED`.
5. 준비: 컨테이너 running + 어댑터 `required_tables` + 활성 recurring 행 전부(§3.2 ④와 같은 목록) → 비대상 주차 → `unparkedCount = 0`. 시한은 `max(allowance, test.dbjob.startup-allowance) + 2 × poll + 10초`이고, 넘기면 `AssertionError("인스턴스 미준비: 미충족=<항목> allowance=…s")`다.
6. 테스트가 `instance.trigger()`(nudge 또는 startup 대기 핸들)와 `instance.awaitCompletion(handle, Duration)`을 부른다.
7. `close()`: `docker stop -t 10` → `docker rm` → run record. 스키마 DROP은 바깥 `TestSchema.close()`가 맡는다.

주입 대상은 `DbJobEnv.invoke(tid, stem, schema, dataJson, timeout)`으로 실행한다. 2차 `InvokeLauncher`의 실행·tail drain·타임아웃·run record 코드를 공유한다. 현재 `InvokeLauncher.buildCommand(tid, target, extraArgs)`는 서비스(`test.scheduled.inject-service`), `--spring.main.sources=…BbtgOverrideConfig`, `--bbtg.invoke.target=`/`--bbtg.quartz.trigger=`, `--bbtg.invoke.exit=true`를 직접 넣는다(C-I2). 그래서 다음처럼 매개변수화한다.

- `record Spec(String service, String sources, List<String> targetArgs, List<String> commonArgs, String parsePrefix)`와 package-private `buildCommand(tid, Spec, extraArgs)`, `launch(tid, Spec, extraArgs, timeout)`를 추가한다.
- 기존 `buildCommand(tid, target, extraArgs)`·`launch(tid, target, extraArgs, timeout)`는 현재 값으로 만든 `Spec`(서비스 `test.scheduled.inject-service`, sources `BbtgOverrideConfig`, target 인자, `--bbtg.invoke.exit=true`, `--spring.batch.job.enabled=false`·Quartz 인자·`test.scheduled.extra-args`, prefix 없음)으로 위임한다.
- `DbJobEnv.invoke`는 서비스 `test.dbjob.inject-service`, sources `BbtgOverrideConfig,DbJobInvokeRunner`, targetArgs `--bbtg.invoke.mode=block-only --bbtg.dbjob.*`, commonArgs = batch-map `trigger.overrides[]`, parsePrefix `dbscheduler:`를 쓴다.
- selftest: `InvokeLauncher --dry-run`의 2차 argv가 변경 전 기대값과 **바이트 단위로 같음**(2차 selftest 기대값 재사용)과, dbjob 주입 argv의 기대값을 함께 확인한다.

### 3.4 `serialized`

- 공유 SUT에서 돈다. 락은 `@ResourceLock("dbjob:<lib>:<name>", READ_WRITE)` + 접근 테이블마다 `table:<T>` READ_WRITE + `batch:global` READ다.
- `dbscheduler.recurring`은 nudge하고, `dbscheduler.onetime`(상관 없음)은 `task_instance=<tid>-<n>`으로 INSERT한다. 인스턴스 이름은 상관용이 아니라 행 식별용이다.
- 단언은 기준선 차분이다. 같은 테이블을 쓰는 `shared_correlated` 테스트는 `table:<T>` READ를 잡고 있으므로 이 동안 멈춘다(R4).

## 4. 버전 어댑터 구조

### 4.1 Python 계약 (`skills/common_lib/dbjob_adapters/base.py`)

`DbJobAdapter`는 추상 기반 클래스다. 버전별 사실은 전부 이 클래스의 필드와 메서드에만 있다.

| 필드/메서드 | 의미 | `jobrunr_v9` | `dbscheduler_v16` |
|---|---|---|---|
| `id`, `lib` | 어댑터 id, 라이브러리 키 | `jobrunr_v9`, `jobrunr` | `dbscheduler_v16`, `dbscheduler` |
| `java_class` | 생성기가 복사할 Java 어댑터 | `JobRunr9Adapter` | `DbScheduler16Adapter` |
| `artifacts` | 버전 판정용 Maven 좌표 | `org.jobrunr:jobrunr`, `org.jobrunr:jobrunr-spring-boot-3-starter`, `…-boot-4-starter`(정적만) | `com.github.kagkarlsson:db-scheduler`, `…:db-scheduler-spring-boot-starter` |
| `jar_pattern` | `BOOT-INF/lib` 이름 → 버전 | `^jobrunr-(\d+\.\d+\.\d+)\.jar$` | `^db-scheduler-(\d+\.\d+\.\d+)\.jar$` |
| `supported`, `verified` | 지원 범위, 실측 버전 | `>=9.0,<10.0`, `("9.0.1",)` | `>=16.0,<17.0`, `("16.12.0",)` |
| `runtime_boot_majors` | 런타임 지원 Boot 메이저 | `(3,)` | `(3,)` |
| `trigger_kinds` | 지원 트리거 | `("jobrunr.recurring",)` | `("dbscheduler.recurring", "dbscheduler.onetime")` |
| `signals` | 정적 탐지 신호(어노테이션, 호출 패턴, import 접두) | `@Recurring`, `scheduleRecurrently(`, `org.jobrunr.` | `Tasks.recurring(`, `Tasks.oneTime(`, `Tasks.recurringWithPersistentSchedule(`(unsupported), `RecurringTask`, `OneTimeTask`, `com.github.kagkarlsson.` |
| `prop_keys` | 논리 이름 → Spring 키 | `server_enabled`, `poll_interval`, `default_retries`, `retry_seed`, `table_prefix`=`jobrunr.database.table-prefix`, `skip_create`, `datasource`, `dashboard`, `usage_data` | `polling_interval`, `delay_startup`, `table_name`=`db-scheduler.table-name`, `enabled` |
| `detect(classes, props, sched)` | 진입점 원본(id, 스케줄 원문·외부화 키, 시작 메서드, 데이터 클래스, kind) 목록 | | |
| `parse_schedule(raw)` | `{kind: cron\|interval\|fixed_delay\|daily\|disabled, period_s, cron6[], zone, immediate_initial}` | `interval`은 ISO-8601 Duration, cron 5/6필드 | `FIXED_DELAY\|Ns`, `DAILY\|hh:mm`, `-`, `Schedules.*(…)` 리터럴 |
| `overrides(entry, role)` | 역할별 SUT 인자(§2.6) | | |
| `disable_server_args()` | 대상 없는 SUT에서 라이브러리 끄기 | `--jobrunr.background-job-server.enabled=false` | `()` |
| `disable_schedule_value(sch)` / `target_schedule_override(sch)` | 비대상·대상 외부화 스케줄 값 | `-` / `0 0 1 1 *`·`P365D` | `-` / `FIXED_DELAY\|86400s` |
| `meta(props)` | 실제 테이블 이름(접두·이름 프로퍼티 해석), 컬럼, 상태 값 | `{"tables": {"jobs": "<prefix>jobrunr_jobs", "recurring": "<prefix>jobrunr_recurring_jobs", "servers": "<prefix>jobrunr_backgroundjobservers", "migrations": …, "metadata": …}, "states": {...}}` | `{"tables": {"tasks": "<table-name 또는 scheduled_tasks>"}, …}` |
| `required_tables(meta)` | 준비 판정용 | `jobs`, `recurring`, `servers` | `tasks` |
| `ddl(dialect, props, migrations)` | `{"strategy": "library_auto"\|"files"\|"app_migration"\|"unknown", "rendered": DDL 문자열}` — 리소스 템플릿의 테이블 이름을 `meta(props)`로 치환해 **렌더링**한다(G-I4). 식별자는 `^[A-Za-z0-9_$.]+$`만 허용하고 아니면 `unknown`(fail-closed). `--write-ddl`·`ddl_files`·프로브가 모두 이 렌더 결과를 쓴다 | `library_auto`(시작 시 자동 마이그레이션). `skip-create=true`면 앱 마이그레이션에 `jobrunr_jobs`가 있을 때 `app_migration`, 없으면 `unknown` | 앱 마이그레이션에 `scheduled_tasks`가 있으면 `app_migration`, 아니면 `files` + `dbjob_adapters/ddl/dbscheduler_v16-<mysql\|postgresql>.sql`(MariaDB는 mysql 파일) |
| `encoding(entry, beans, profiles)` | `void\|json\|java_builtin\|java_custom\|n/a` | `n/a` | §2.1 표 |
| `sql_templates(meta, keep)` | §2.1·§2.5 SQL 문자열 맵 — 키 → `{"sql", "params": [{"type","value"}…]}`(키: `targetRow`, `nudge`, `insertOneTime`, `park`, `unparkedCount`, `completionProbe`, `cleanupOneTime`, `recurringRows`, `drainProbe`, `parkTarget`, `nonTargetActivity`; 해당 없는 키는 없음, 사전 점검 #12) | | |
| `inject_runner: str \| None` | 주입 러너 클래스 이름. 주입을 지원하지 않으면 `None`(계약에서 nullable인 필수 멤버는 이것 하나다 — G-I1) | `None` | `DbJobInvokeRunner` |
| `stuck_column: str \| None` (선택, Task 14 리뷰 I1) | `targetRow` SELECT 목록의 "실행 중" 불리언 컬럼 이름(Java `hints().stuck_column`과 같은 값). 실행기 준비 게이트 ⑤의 `picked:<id>` 확인은 이 값이 있을 때만 하고, 컬럼 위치는 `targetRow` SELECT 목록에서 이름으로 찾는다(없으면 fail-closed `ValueError`) | `None` | `picked` |
| `capabilities(kind)` (C-I5) | 판정기·실행기·`DbJobEnv`가 소비하는 능력 데이터: `schedule`(`recurring\|onetime`), `retriggerable_in_same_instance`, `supports_inject`, `data_writable(encoding)`, `trigger_steps`, `completion_baseline`(`row\|none`), `first_failure_marker` | recurring: `retriggerable=false`, steps `await_row → guard_original → nudge`, marker `FailedState` | recurring: `retriggerable=true`, steps `startup_wait` 또는 `nudge`, 이어서 `repark_after`; onetime: steps `insert`, `supports_inject=true`, `data_writable`: `void/json/java_builtin=true`, `java_custom=false` |
| `startup_fires_immediately(schedule)`, `trigger_steps(kind, schedule)` (plan 리뷰 G4) | 스케줄에 따라 달라지는 연산(능력 데이터가 아니라 메서드). 판정기의 `trigger.mode`와 `DbJobEnv` 단계 해석이 쓴다 | 항상 False, steps는 `capabilities` 값 | `fixed_delay`면 True → `startup_wait → repark_after`, 아니면 `nudge → repark_after` |

- 상태 해석(`interpret`)은 Java 어댑터에만 있다(테스트 시점 판정). Python 쪽은 실행기의 게이트에 필요한 SQL만 쓴다.
- `meta`에는 `far_past`, `far_future`(프로브 ② 결과로 덮어씀, C-I8), `states`, `instance_recurring`(db-scheduler `recurring`)도 들어간다. 템플릿의 모든 리터럴은 여기서 온다.
- `sql_templates`는 Java 어댑터의 같은 키와 **문자열 단위로 같아야 한다.** 두 구현은 테스트 JVM(Java)과 실행기 게이트(Python)가 각각 쓰기 때문에 둘 다 필요하다. `dbjob_sql_parity` selftest가 Java 어댑터의 `main --dump-sql <meta.json>` 출력과 Python 템플릿을 키별로 비교한다(2차 cron parity와 같은 방식).
- **parity 전송 형식(G-I2, C-I7)**: `--dump-sql`과 Python 덤프는 같은 정규 형식을 쓴다. UTF-8 JSON Lines, 한 줄에 한 키, 객체 `{"key", "variant", "sql", "params": [{"type", "value"}…]}`, 키 이름 정렬, 구분자 `(",", ":")`, `params`는 바인딩 순서. `capabilities`는 `{"key": "capabilities:<kind>", "value": {…}}` 한 줄이다. 비교는 문자열이 아니라 **파싱한 정규 객체**로 한다. 키 집합은 어댑터마다 다를 수 있다(예: `jobrunr_v9`에는 `insertOneTime`이 없다 — 해당 없음 = 키 없음). 다만 같은 어댑터의 Python·Java 키 집합은 같아야 한다. 형식이 깨진 줄·알 수 없는 필드는 parity 실패다(음성 selftest).

### 4.2 Java 계약 (`templates/DbJobAdapter.java`)

```java
interface DbJobAdapter {
    record Meta(Map<String, String> tables, Map<String, String> states, String instanceRecurring,
                String farPast, String farFuture, int pollSeconds, Map<String, Object> columnFlags) {}
    record Entry(String lib, String id, String kind, String mode) {}
    record Param(String type, Object value) {}
    record Sql(String text, List<Param> params) {}
    enum Completion { PENDING, DONE_OK, DONE_ERR, GONE }        // 중립 이름 — 어댑터 상태 값과 겹치지 않음
    String id();                                                // batch-map adapter 와 같아야 함
    List<String> triggerKinds();
    List<String> requiredTables(Meta m);
    Map<String, Sql> sqlTemplates(Meta m, List<String> keep);   // Python sql_templates(meta, keep) 와 같은 키·값(parity) — §4.1 키 목록
    Completion interpret(String kind, Map<String, Object> row, Map<String, Object> baseline);   // kind = batch-map trigger.kind(DbJobEnv 가 전달). 종류별 해석은 capabilities(kind) 데이터로 가른다. baseline 은 startup 모드 recurring 에서 null(= 모든 컬럼 NULL)
    Optional<Instant> originalScheduledAt(Map<String, Object> row);   // guard_original 단계 (없으면 empty)
    Capabilities capabilities(String kind);                     // Python capabilities 와 같은 값 (parity)
    boolean startupFiresImmediately(String rawSchedule);        // 스케줄별 연산
    List<String> triggerSteps(String kind, String rawSchedule);
    Map<String, String> hints();                                // 진단 문구용 어댑터 고유 값(parity 대상 아님)
    static List<String> canonicalLines(DbJobAdapter a, Meta m, List<List<String>> keeps, List<String> schedules);
}
```

이름별 SQL(`targetRow`, `nudge`, `park`, …)은 `sqlTemplates(m, keep).get("<키>")`로 얻는다. 한 맵으로 통일한 것은 parity를 키별로 한 곳에서 비교하기 위해서다(사전 점검 #12).

- `Meta`·`Entry`는 batch-map(`meta`, `trigger`, 이름)에서 만든다. 어댑터는 테이블 이름을 상수로 갖지 않고 `Meta`에서 읽는다(접두·이름 프로퍼티).
- `DbJobEnv`는 batch-map의 `adapter_java_class`로 `Class.forName("<같은 패키지>." + 이름)`을 호출해 어댑터를 얻는다. `DbJobEnv`에는 어댑터 이름도 라이브러리 이름도 없다.
- 각 어댑터 클래스는 selftest용 `main --dump-sql <meta.json>`을 가진다. 출력에는 빈 keep 목록·비지 않은 keep 목록의 `park`/`unparkedCount` 두 변형과 `capabilities`가 포함된다.
- `DbJobEnv`는 `capabilities().trigger_steps`를 순서대로 실행하는 작은 해석기다. kind 문자열로 분기하지 않는다.

### 4.3 버전 결정과 `registry.select`

1. **정적(빌드 파일)**: `pom.xml`의 의존 버전(직접 값, `${프로퍼티}`, `<dependencyManagement>`의 BOM import), `build.gradle(.kts)`의 좌표 문자열·`version catalog`(`gradle/libs.versions.toml`)에서 어댑터 `artifacts` 좌표의 버전을 찾는다. 결과는 `version: {value, source: "build"}`이다. 두 라이브러리 모두 Boot BOM이 관리하지 않으므로 대개 명시돼 있다.
2. **실측(프로브 ③)**: `dbjob-startup.json`의 `libs.<lib>.version`이 있으면 그것이 정본이다(`source: "probe"`). 빌드 값과 다르면 경고 "빌드 파일 버전 X 와 jar 실측 Y 불일치 — 실측 우선"을 낸다.
3. **`registry.select(lib, version, boot_major, forced=None)`**:

   | 조건 | 결과 |
   |---|---|
   | 버전이 어댑터 `supported` 안 + `verified`에 있음 | 그 어댑터 |
   | 같은 메이저, 미검증 마이너(예: 9.1.0) | 그 어댑터 + 경고 `adapter_unverified_minor` |
   | 범위 밖(예: JobRunr 8.x, 10.x) | `generation: unsupported`, `generation_reasons: ["unsupported_version: jobrunr 10.0.0 (지원 >=9.0,<10.0)"]` |
   | 범위 밖 + `inspect-batch --adapter <lib>=<id>` 강제 | `dbjob-startup.json`에 **같은 어댑터 id로 실측한** `nudge_ok=true`가 있을 때만 허용(+경고). 없으면 `unsupported`("강제 어댑터는 `run-dbjob-tests --probe-startup --adapter <lib>=<id>` 실측 통과가 필요") |
   | Boot 메이저가 `runtime_boot_majors` 밖(Boot 4 starter 등) | 정적 탐지·`--list` 등재는 같은 어댑터로 한다. `generation: unsupported`, 사유 `unsupported_version: spring-boot 4 런타임 미지원` |
   | 버전 미상(빌드에서 못 찾고 프로브 전) | 그 lib의 최신 어댑터를 잠정 선택. `version.confirmed=false` + 경고. 실행기 precheck가 `dbjob-startup.json` 없이는 exit 3 |

4. batch-map에 `adapter`(id), `adapter_java_class`, `version{value, source, confirmed}`을 기록한다. 생성기는 진입점들의 `adapter_java_class`에 해당하는 Java 어댑터만 복사한다.

### 4.4 어댑터 추가 가이드 (SKILL.md·개발 문서에 그대로 싣는다)

새 버전(예: JobRunr 10)을 지원하는 절차:

1. `skills/common_lib/dbjob_adapters/jobrunr_v10.py`를 만든다. `base.DbJobAdapter`의 모든 필드·메서드를 채운다. 이전 어댑터를 상속해 바뀐 것만 덮어써도 된다. `registry.py`의 `ADAPTERS` 목록에 한 줄을 추가한다.
2. `skills/generate-dbjob-tests/templates/JobRunr10Adapter.java`를 만든다. `DbJobAdapter`를 구현하고 `main --dump-sql`을 둔다.
3. 계약 selftest(`common_lib/selftest.py`의 `dbjob_adapter_contract`, 등록된 모든 어댑터에 파라미터화)에 새 어댑터의 기대값 케이스를 추가한다: `parse_schedule` 표, `meta` 이름 해석, `overrides`, `sql_templates` parity.
4. (선택) 버전 변형 fixture(`tests/validate-fixtures/dbjob-static/<lib>-<ver>/pom.xml`)로 `registry.select` 정적 판정 케이스를 추가한다.
5. 런타임을 주장하려면 실제 그 버전을 쓰는 앱으로 `run-dbjob-tests --probe-startup`(④ 발화 실측)을 통과시키고, `verified`에 버전을 넣는다.
6. 고치지 않아야 하는 것: `dbjob_judge.py`, `detect_dbjob.py`의 판정 흐름, `run-dbjob-tests/cli.py`, `DbJobEnv.java`, SKILL.md 지시 단계.

**약속의 범위(C-I5로 좁힘)**: "어댑터 파일만 추가하면 된다"는 약속은 **같은 모양의 버전 변화**(테이블·컬럼·상태 이름, 프로퍼티 키, 스케줄 문법, 기본값)에만 해당한다. **새 트리거 의미론**(예: 새 완료 신호, 새 트리거 단계, 행 INSERT가 가능해지는 변화)은 계약 확장이다. 이때는 `capabilities`/`trigger_steps`에 값을 추가하고, 해석기(`DbJobEnv`·실행기 게이트)에 그 단계를 한 번 구현한 뒤 모든 어댑터를 함께 갱신한다. 판정기는 능력값만 보므로 대개 고치지 않는다.

### 4.5 수용 테스트: 가짜 어댑터와 격리 lint

- **가짜 어댑터**(`skills/common_lib/selftest_support/fake_dbjob/fake_v1.py`): 가상 라이브러리 `fakesched`. 어노테이션 `@FakeRecurring("id")`, 테이블 `fake_runs`, 프로퍼티 접두 `fake.`, 상태 `DONE/ERR`. 정적 소스 `selftest_support/fake_dbjob/src/…/FakeJobs.java`가 짝이다. selftest는 레지스트리에 가짜 어댑터를 **런타임 주입**(`registry.register`)한 뒤 다음을 확인한다.
  1. `inspect-batch --dbjob fakesched:<id>`(판정기)가 `adapter=fake_v1`, `isolation.mode`, `trigger.overrides`를 가짜 어댑터 값으로 채운 batch-map을 만든다.
  2. `run-dbjob-tests --dry-run`(실행기)이 게이트·주차 SQL을 가짜 템플릿(`fake_runs`)으로 조립한다.
  3. 1·2의 출력에 `jobrunr`, `scheduled_tasks`, `db-scheduler.`가 **한 번도** 나오지 않는다.
- **두 번째 가짜 어댑터 `fake_v2`**(C-I5): 의미론이 다르다 — recurring이 `retriggerable_in_same_instance=true`(메모이즈 없음), `startup_fires_immediately=false`, `supports_inject=false`. selftest는 `fake_v1`(재트리거 불가)에서 `!iso_ok` → `unsupported`, `fake_v2`에서 `!iso_ok` → `serialized`가 나오는지 확인한다. 판정 차이가 kind 이름이 아니라 능력값에서 온다는 증거다. 두 가짜 어댑터의 위치는 `skills/common_lib/selftest_support/fake_dbjob/`(`fake_v1.py`, `fake_v2.py`, 정적 소스 `src/main/java/com/example/fake/FakeJobs.java`)다.

  | 능력 | `fake_v1` | `fake_v2` |
  |---|---|---|
  | `trigger_kinds` | `fakesched.recurring`, `fakesched.onetime` | 같음 |
  | recurring `retriggerable_in_same_instance` | false | true |
  | recurring `startup_fires_immediately` | false | false |
  | onetime `supports_inject` | true | false |
  | onetime `data_writable` | `void/json=true`, `custom=false` | 같음 |
  | `trigger_steps`(recurring) | `await_row → guard_original → nudge` | `nudge → repark_after` |
  | `non_target_probe` | true | true |
- Java 쪽: `generate-dbjob-tests` selftest가 `FakeAdapter implements DbJobAdapter`를 `DbJobEnv`와 함께 컴파일하고, `DbJobEnv --dry-run <batch-map>`이 가짜 어댑터의 SQL로 트리거·대기·주차 계획을 출력하는지 확인한다(DB 없이).
- **어댑터 격리 lint**(`common_lib` selftest): `dbjob_judge.py`, `detect_dbjob.py`, `run-dbjob-tests/cli.py`, `DbJobEnv.java`, `generate-dbjob-tests/SKILL.md`의 지시 단계 본문에서 각 어댑터의 테이블 이름, `prop_keys` 값, 상태 값, **어댑터 `trigger_kinds` 값(kind 리터럴)**이 문자열로 나오면 실패한다(C-I5 — kind 분기 금지). 예외는 주석 안 예시뿐이다(마스킹 후 검사).
- **강제 수준(L-I7)**: lint·가짜 어댑터 케이스는 `run_selftests.py`가 도는 `common_lib`/`inspect-batch`/`run-dbjob-tests` selftest의 일반 케이스다. 실패하면 그 스위트가 red이고, 경고로 강등하지 않는다.

## 5. 아키텍처

### 5.1 EntryPoint 확장과 소비자 변경

`common_lib/entry_point.py`:

- `kind`에 `db_job`을 추가한다. `load_batch_map()`은 `start_method` 객체에서 `StartMethod(role="dbjob")` 1개를 만든다(scheduled·listener와 같은 형태).
- `dbjob_file_stem(lib, name)` = `kebab("<lib>-<name>")`이다. 예: `jobrunr-settle-daily`, `dbscheduler-send-mail`.
- 진입점 이름은 `<lib>:<id>`다(`jobrunr:settle-daily`, `dbscheduler:send-mail`). JobRunr id는 `@Recurring(id)` 또는 `scheduleRecurrently` 첫 인자, db-scheduler는 task name이다.
- **시작 메서드**: JobRunr `@Recurring`은 그 메서드다. `scheduleRecurrently(id, sch, () -> svc.m(…))`와 db-scheduler `.execute((inst, ctx) -> svc.m(…))`는 람다 본문의 첫 빈 메서드 호출(또는 메서드 참조 `svc::m`)이다. 해석할 수 없으면 람다를 감싼 `@Bean` 메서드로 두고 경고한다.

| 소비자 | 변경 |
|---|---|
| `plan-tests` | `--entry-kind` choices에 `dbjob`, §6.3 케이스 |
| `dependency-map` | `--entry-kind dbjob`(시작 메서드 1개, Runner 경로 재사용) |
| `derive-test-data`, `scan-test-assets` | `--entry` 값 `<lib>:<id>` 매칭 |
| `check-test-code` | `--profile dbjob`(DB1~DB7) |
| `inspect-batch --list` | `db_job` 행 추가(3a Ruling 10 한 줄 JSON). `index.json kinds.db_job`은 1개 이상일 때만(3a Ruling 9) |
| `prepare-test-env` | `dbjob` 섹션 + compose 서비스 2개 + DDL(§6.7) |
| `commands/create.md`·`run.md` | 라우팅(§6.8) |
| `run-listener-tests` | 공유 SUT 골격을 `shared_sut.py`로 옮기고 import로 바꾼다(외부 동작 불변, §6.10) |

### 5.2 신설 컴포넌트

| 컴포넌트 | 책임 |
|---|---|
| `skills/common_lib/dbjob_adapters/` | `base.py`, `jobrunr_v9.py`, `dbscheduler_v16.py`, `registry.py`, `ddl/dbscheduler_v16-{mysql,postgresql}.sql` |
| `skills/common_lib/shared_sut.py` | 브로커 무관 공유 SUT 수명주기(§6.10) |
| `skills/inspect-batch/detect_dbjob.py` | 어댑터 `detect`를 돌려 원본을 모으고, 설정 해석(`spring_props`, fail-closed)·동거 잡·데이터 인코딩·시작 메서드를 정리한다 |
| `skills/inspect-batch/dbjob_judge.py` | 상관·격리·경로·생성 여부 판정(§3.1), 어댑터 선택(§4.3), overrides 조립 |
| `skills/generate-dbjob-tests/` | 지시서 SKILL.md + 템플릿(§6.3) |
| `skills/run-dbjob-tests/` | 실행기(§6.5)와 selftest |

## 6. 컴포넌트 계약

### 6.1 `inspect-batch --dbjob <lib>:<id>`

- 인자: 상호배타 그룹에 `--dbjob`을 추가한다. 별도 플래그 `--dbjob-isolation`, `--adapter <lib>=<id>`(반복 가능)를 둔다. `--spring-profile`·`--prop`은 기존 것을 쓴다(@Profile 평가에도 사용).
- 설정 해석은 `common_lib/spring_props.py`(fail-closed)를 쓴다. 대상 스케줄의 외부화 키, 테이블 접두·이름 키, `jobrunr.database.datasource`가 미해석이면 `generation: unsupported`("미해석 프로퍼티 <key> — `--prop` 또는 `--spring-profile`로 지정")다.
- `--list` 행 열: `kind=db_job, name, lib, adapter, trigger.kind, trigger.path, isolation.mode, generation`.
- 탐지 대상이지만 미지원으로 등재하는 것: `recurringWithPersistentSchedule`, JobRunr 비-SQL 스토리지(`StorageProvider` 빈이 Mongo/InMemory), Boot 4 런타임, `-` 스케줄 대상.

batch-map 예시(공유 상관 one-time):

```json
{
  "kind": "db_job",
  "name": "dbscheduler:notify-user",
  "source_file": "src/main/java/com/example/dbjob/tasks/NotifyTaskConfig.java",
  "file_stem": "dbscheduler-notify-user",
  "pascal_name": "DbschedulerNotifyUser",
  "lib": "dbscheduler",
  "adapter": "dbscheduler_v16",
  "adapter_java_class": "DbScheduler16Adapter",
  "version": {"value": "16.12.0", "source": "probe", "confirmed": true},
  "trigger": {"kind": "dbscheduler.onetime", "path": "db", "mode": "insert",
              "schedule": null, "overrides": ["--db-scheduler.polling-interval=1s", "--db-scheduler.delay-startup-until-context-ready=true",
              "--jobrunr.background-job-server.enabled=false", "--jobrunr.dashboard.enabled=false", "--jobrunr.miscellaneous.allow-anonymous-data-usage=false",
              "--spring.batch.job.enabled=false", "--spring.quartz.auto-startup=false", "--app.dbs.sync-schedule=-", "--app.jobs.settle-cron=-"]},
  "shared_overrides": ["…(trigger.overrides 와 같은 규칙, 공유 SUT 용 — 외부화 dbjob 스케줄 인자 제외)"],
  "shared_schedule_overrides": [{"property": "app.dbs.sync-schedule", "entry": "dbscheduler:partner-sync", "disable_value": "-", "target_value": null},
                                {"property": "app.jobs.settle-cron", "entry": "jobrunr:settle-daily", "disable_value": "-", "target_value": null}],
  "external_isolation": {"mode": "pending", "url_properties": [], "source": null},
  "start_method": {"class": "com.example.dbjob.service.NotifyService", "method": "notify", "signature": "void notify(String)", "lambda": true, "async": false, "transactional": true},
  "data": {"encoding": "java_builtin", "class": "java.lang.String", "fields": [], "serializer": "java"},
  "failure_handler": {"kind": "retry_later", "delay_seconds": 300, "source": "default"},
  "meta": {"tables": {"tasks": "scheduled_tasks"}},
  "correlation": {"mode": "payload_field", "field": "$data", "candidates": ["$data"], "numeric_fields": [], "reason": "data(String) → NotificationMapper.insert(user_id)"},
  "isolation": {"mode": "shared_correlated", "forced": null, "pending_choice": false, "supported_modes": ["shared_correlated", "isolated_instance", "serialized"],
                "run_schema": true, "db": "mysql", "schema_template": "dbjobdb_${TID}", "ddl_strategy": "files", "ddl": ["docker/init-db/00-init-schema.sql", "docker/init-db/04-dbscheduler-mysql.sql"]},
  "injection": {"supported": true, "launcher_class": "org.springframework.boot.loader.launch.PropertiesLauncher", "loader_path": "/bbtg,BOOT-INF/classes,BOOT-INF/lib"},
  "coexisting": [
    {"lib": "dbscheduler", "id": "purge-expired", "kind": "recurring", "schedule": "DAILY|04:00", "externalized": false, "property": null,
     "disabled_by_override": false, "parkable": true, "cron6": ["0 0 4 * * *"], "zone": "UTC", "period_s": null, "immediate_initial": false, "window_risk": false, "tables": ["EXPIRING_ITEM"]},
    {"lib": "jobrunr", "id": "heartbeat", "kind": "recurring", "schedule": "PT30S", "externalized": false, "parkable": true, "server_disabled": true, "window_risk": true, "tables": ["HEARTBEAT"]},
    "…"
  ],
  "parallel_safety": {"verdict": "partitioned", "partition_keys": ["user_id"], "tables": [{"name": "NOTIFICATION", "access": "insert"}], "reasons": ["tid 상관 data → user_id"]},
  "generation": "supported",
  "generation_reasons": [],
  "warnings": []
}
```

`jobrunr.recurring` 진입점은 `trigger: {"kind": "jobrunr.recurring", "path": "db", "mode": "nudge", "schedule": {"raw": "${app.jobs.settle-cron}", "effective": "0 0 1 1 *", "externalized": true, "property": "app.jobs.settle-cron", "parsed": {"kind": "cron", "cron6": ["0 0 2 * * *"]}, "zone": null}, "job_retries": null, …}`, `meta: {"tables": {"jobs": "jobrunr_jobs", "recurring": "jobrunr_recurring_jobs", "servers": "jobrunr_backgroundjobservers", …}}`, `data: {"encoding": "n/a"}`을 가진다. `job_retries`는 `@Job(retries=N)` 리터럴이다(§2.4). `schedule.effective`는 대상 오버라이드(`target_schedule_override`)를 적용한 뒤의 원문이다(하드코딩이면 `raw`와 같다). 판정기의 `trigger.mode`와 `DbJobEnv`의 단계 해석은 모두 이 값을 쓴다(사전 점검 #14).

### 6.2 `dbjob_judge` 판정 결과 필드

`dbjob_judge.judge(entry, ctx)`는 §3.1 표를 적용해 `isolation`, `trigger.path`, `trigger.mode`, `correlation`, `parallel_safety`, `generation`, `generation_reasons`, `warnings`를 채운다. `generation_reasons`는 기계 판독용 접두를 가진 문자열 목록이다: `unsupported_version:`, `nudge_failed:`, `unresolved_property:`, `no_isolation:`, `injection_unavailable:`, `coexisting_conflict:`, `target_reexec:`, `persistent_schedule:`, `non_sql_storage:`, `schedule_disabled:`, `unsupported_time_type:`. 이 집합이 닫힌 목록이다(새 사유는 이 문단과 요구사항명세 REQ-324a를 함께 고친다). `injection_unavailable:`의 하위 사유는 `unprobed`(프로브 전), `json`(바인딩 불가), `loader`(비-Boot), `override`(override.jar 기동 실패)다.
- 존재하지 않는 `--dbjob <lib>:<id>`는 exit 1(`JobNotFound`, 1·2·3a와 같음), 등록되지 않은 `--adapter <lib>=<id>`는 exit 2(argparse 오류와 같은 등급)다.

### 6.3 `generate-dbjob-tests`

**지시서 단계(D0~D6)** — §7 데이터 흐름.

**템플릿**(`${PACKAGE}`로 같은 패키지에 복사):

| 파일 | 출처 | 역할 |
|---|---|---|
| `DbJobEnv.java` | 신설 | batch-map 읽기, `sharedDb()`, `startInstance`/`Instance`, `insertOneTime`, `nudge`, `awaitCompletion`, `cleanup`, `invoke`, `awaitJobsDone`, 동거 가드, `json(String)`. 어댑터 위임만 하고 SQL 문자열을 갖지 않는다 |
| `DbJobAdapter.java` + `JobRunr9Adapter.java`/`DbScheduler16Adapter.java` | 신설 | §4.2. batch-map의 `adapter_java_class`에 해당하는 것만 복사 |
| `JavaSerial.java` | 신설 | `static byte[] of(Serializable o)`(ObjectOutputStream). JDK 타입만 허용한다(인자 클래스가 `java.`로 시작하지 않으면 `IllegalArgumentException`) |
| `TestSchema`, `SchemaDb`, `WireMockStubs`, `MiniJson`, `CronEval`, `InvokeLauncher`, `BatchLauncher` | 2차·1차 복사 | 스키마·스텁·JSON·cron·주입·tid. `InvokeLauncher`는 §3.3의 오버로드가 들어간 버전 |
| `override/io/bbtg/override/DbJobInvokeRunner.java` | 신설 | §2.3. `run-dbjob-tests --build-override`가 2차 4종과 함께 컴파일(리플렉션 전용이라 db-scheduler jar 없이도 컴파일된다) |

`DbJobEnv` 주요 API:

| 메서드 | 의미 |
|---|---|
| `static SchemaDb sharedDb()` | `test.dbjob.shared.db-url` |
| `static Instance startInstance(String tid, String stem, TestSchema s, List<String> extraArgs, Duration allowance)` | §3.3 |
| `Handle Instance.trigger()` | `nudge` 또는 `startup` 핸들(기준선 포함) |
| `Completion Instance.awaitCompletion(Handle h, Duration timeout)` | 폴링 + 어댑터 `interpret`. 시한 초과 → `AssertionError("잡 미완료: <lib>:<id> state=<마지막 행> — …")` + 컨테이너 상태 |
| `static Handle insertOneTime(SchemaDb db, String stem, String instance, byte[] data)` | 공유·직렬 one-time |
| `static Handle nudge(SchemaDb db, String stem)` | 직렬 recurring |
| `static Completion awaitCompletion(SchemaDb db, Handle h, Duration timeout)` | 공유 SUT용 |
| `static void cleanup(SchemaDb db, Handle h)` | one-time 행 정리(picked=0), recurring은 no-op |
| `static InvokeLauncher.Result invoke(String tid, String stem, TestSchema s, String dataJson, Duration timeout)` | §2.3 |
| `static void awaitJobsDone(SchemaDb db, String stem, String signatureContains, Duration timeout)` | §6.4 헬퍼 |
| `static byte[] json(String literal)` | UTF-8 |
| `static byte[] data(String stem, String jsonLiteral, Serializable jdkValue)` | batch-map `data.encoding`에 따라 `json` → JSON 리터럴 UTF-8, `java_builtin` → `JavaSerial.of`, `void` → `null`. 직렬화기가 프로필에 묶인 진입점의 고정 테스트가 기본·json 프로필 모두에서 돌게 한다(E2E-D5·D6, Task 17) |
| `Completion`: `succeeded()`, `failed()`, `state()`, `row()` | |
| `Handle`: `stem`, `kind`, `rowKey`, `baseline`, `parkEpoch`, `nonTargetSnapshot`, `instance`, `tid`, `started` | 트리거 결과. `baseline`은 완료 판정 기준선, `nonTargetSnapshot`은 비대상 활동 비교용이다. `tid`·`started`는 공유 SUT 경로(`insertOneTime`·`nudge`)의 run record 기록용이다 — 트리거 때 `STARTED`, `awaitCompletion` 종료 때 같은 tid·시작 시각으로 `STOPPED`/`TIMEOUT`을 쓴다(G2) |

**케이스 목록**(`plan-tests --entry-kind dbjob`):

| 케이스 | 전제(batch-map) | 기대 |
|---|---|---|
| `success_<x>` | 항상 | 트리거 → 완료 `succeeded()` + 업무 DB 결과 |
| `failure_<x>` | 본문에 throw 분기 또는 검증 실패 경로 | 트리거 → `failed()` + 업무 DB 불변(§2.4 규칙) |
| `noTarget_<x>` | 입력 테이블을 읽음(`parallel_safety.tables`에 read/read_write) | 대상 0행 → `succeeded()` + 변경 0(완료 장벽 뒤 불변, DB3) |
| `externalDependencyError_<x>_<ext>` | 외부 호출(find-external-calls) | WireMock 5xx(`/t/<tid>/…`) → `failed()` + DB 불변 + 요청 수(§2.4) |
| `dataVariant_<x>_<variant>` | one-time + 데이터 필드 있음(`json`/`java_builtin`) | 경계값 데이터(빈 문자열·null 필드·최대 길이 중 `derive-test-data`가 고른 최대 2개) → 정의된 결과 |
| `injectSuccess_<x>` / `injectFailure_<x>` | `trigger.path = inject` | `invoke().ok()`/`error()` + `exceptionFqn` + 업무 DB |
| `serializedDelta_<x>` | `isolation.mode = serialized` | 기준선 차분 |

### 6.4 잡 완료 대기 헬퍼 (비진입점 JobRunr 잡)

JobRunr `enqueue`/`schedule`을 코드에서 부르는 잡(예: recurring이 후속 잡을 enqueue, HTTP 핸들러가 enqueue)은 진입점이 아니다. 그 호출자 테스트가 쓰는 대기 헬퍼만 둔다.

- `DbJobEnv.awaitJobsDone(db, stem, signatureContains, timeout)`: 어댑터 `drainProbe`(`jobrunr_v9`: `SELECT state, COUNT(*) FROM <jobs> WHERE jobSignature LIKE ? AND recurringJobId IS NULL GROUP BY state`)로, 서명이 일치하는 잡이 1건 이상 있고 모두 SUCCEEDED/FAILED가 될 때까지 기다린다. `ENQUEUED`에 머물면 메시지에 "서버 미기동 가능성(jobrunr.background-job-server.enabled)"을 붙인다.
- `generate-tests`(HTTP) 지시서에 한 줄을 넣는다: find-external-calls가 `JobScheduler.enqueue`/`BackgroundJob.enqueue`를 찾으면 이 헬퍼를 복사해 쓰도록 안내한다. 서버 활성화는 사용자 compose 설정 몫이다(자동 변경 안 함).

### 6.5 `run-dbjob-tests`

```
python3 $CLAUDE_PLUGIN_ROOT/skills/run-dbjob-tests/cli.py \
  --project-dir . --docker-compose docker/docker-compose.yml --project-name <p> \
  --test-classes <A,B> --base-package com.example \
  --db-url jdbc:mysql://localhost:13307/dbjobdb --db-admin-user root --db-admin-password … \
  [--db-user … --db-password …] [--wiremock-url …] [--batch-parallelism N] [--run-id X] [--no-coverage] [--include-tags diagnostic] \
  [--build-override] [--probe-startup [--adapter <lib>=<id>]] [--ready-timeout SEC] [--ready-poll-seconds S] [--skip-package] [--test-timeout SEC] \
  [--no-shared] [--keep-infra] [--prop k=v]… [--extra-sys-prop K=V]… [--server-dir D] [--test-task T | --test-cmd C] [--batch-map-dir D] [--dry-run]
```

흐름(3a와 같은 골격, `shared_sut.py` 사용):

1. **정적 precheck**: batch-map(kind `db_job`)과 테스트 클래스 대응, compose 서비스(`dbjob` 필수, 주입 테스트가 있으면 `dbjob-isolated` + `/bbtg` 볼륨 + PropertiesLauncher + `override.jar`), `dbjob-startup.json` 존재(없으면 exit 3 — 버전 확정·allowance 근거), 모든 대상 진입점의 `generation == supported`, `--db-url` 방언, 앱 DB 사용자, 테스트 호출 해석.
2. 기반 서비스(`db`, `wiremock`)를 `up -d --wait`로 띄운다. 이미 떠 있으면 손대지 않는다.
3. **런타임 precheck**: 스키마 생성 권한(공유 run 스키마 또는 `isolated_instance` 테스트가 있을 때. 실패 시 exit 3 + `--dbjob-isolation serialized` 안내), `dbjob-startup.json`의 버전과 batch-map `version.value` 일치(다르면 exit 3 "inspect-batch 재실행").
4. 패키징 → 이미지 빌드(`dbjob` + 필요 시 `dbjob-isolated`).
5. 공유 SUT(공유 모드 테스트가 있을 때) + 준비 게이트(§3.2). Python 쪽 게이트·주차 SQL은 Python 어댑터 `sql_templates`에서 온다.
6. 테스트 JVM. sys prop: 1차 `test.batch.*`, 2차 `test.schema.*`·`test.db.admin.*`, `test.db.url`, 신규 `test.dbjob.batch-map-dir`, `test.dbjob.shared.db-url`, `test.dbjob.shared.container`, `test.dbjob.service=dbjob`, `test.dbjob.inject-service=dbjob-isolated`, `test.dbjob.startup-allowance`, `test.dbjob.launcher-class`.
7. 공유 SUT 종료 보고(테스트 중 사망이면 exit 1로 올림) → 정지 → JaCoCo exec 머지(`--server-dir` 공유, 공유 SUT exec tid `T<runId>DBJS0000`).
8. 누수 검사: 라벨 컨테이너, 이 run의 스키마(레지스트리 ∪ `SHOW DATABASES` 결과 중 tid 형식 이름 ∪ **정확히 `<base>_T<runId>dbj`**, §6.10). 남으면 exit 4(삭제 안 함). PostgreSQL은 컨테이너만(§3.2 매트릭스).
9. SIGINT/SIGTERM/타임아웃/예기치 않은 예외: 프로세스 그룹 kill → 컨테이너 정리 → 레지스트리 스키마 DROP.

- `--build-override`: 2차 4종 + `DbJobInvokeRunner`를 SUT classpath로 `javac --release <N>` → `docker/bbtg-override/override.jar`. 2차·3a 실행기와 함께 쓸 때는 **마지막으로 빌드한 실행기의 jar가 남는다.** `run-dbjob-tests --build-override`는 3a `ListenerIsolationConfig`가 있으면 그것도 함께 넣는다(`run_resources.build_override(extra_sources=…)` 재사용). 그래서 3b 빌드를 마지막에 하면 세 실행기 모두 동작한다(`commands/run.md`에 기재).
- `--probe-startup`: §2.7. `--adapter`는 강제 어댑터로 실측한다(§4.3). batch-map(kind `db_job`)이 없으면 exit 3(C-I6).
- 종료 코드: 3a와 같다 — 0 green, 1 테스트 실패(타임아웃·0건·공유 SUT 사망 포함), 3 precheck·준비·프로브 실패·예기치 않은 예외(정리 후), 4 누수, 130 중단.
- **종료 코드 우선순위(F-I5, `run-listener-tests` `main`과 같음)**: 130(SIGINT·SIGTERM 모두) > 3·1(먼저 정해진 값) > 4. 누수 4는 다른 결과가 0일 때만 쓴다. 공유 SUT 사망은 0을 1로 올린다(1·3은 그대로).
- `--build-override`에서 `javac`가 실패하면 컴파일 로그 마지막 40줄을 출력하고 exit 3이다.
- **JDK 17 전제(C-I11)**: 완료 판정 실행(PR 전 게이트)은 JDK 17에서 한다. JDK 17이 없어 SKIP된 parity·override 컴파일 selftest는 green으로 세지 않는다.

### 6.6 `check-test-code --profile dbjob` (DB1~DB7)

대상 메서드: `@Test`/`@ParameterizedTest`/`@RepeatedTest`/`@TestFactory`. 대상 호출: `DbJobEnv.startInstance(`, `.trigger(`, `DbJobEnv.insertOneTime(`, `DbJobEnv.nudge(`, `.awaitCompletion(`, `DbJobEnv.invoke(`, `DbJobEnv.awaitJobsDone(`. 헬퍼 메서드 안의 호출은 추적하지 않는다(1·2·3a와 같은 한계). 메시지 접두는 `[DBn]`이다.

| 규칙 | 내용 |
|---|---|
| DB1 | 인프로세스·SUT 결합 금지: `@SpringBootTest`, `SpringApplication.run`, `@EnableScheduling`, `--base-package`(지원 클래스 패키지 제외)의 클래스 import, `org.jobrunr.`/`com.github.kagkarlsson.` import. 데이터는 리터럴 JSON(`DbJobEnv.json(`)·`JavaSerial.of(`(JDK 타입)·`null`만 쓴다. `JavaSerial.of(new X(…))`에서 `X`가 `java.`로 시작하지 않으면 위반(단, `java.*` import로 들어왔거나 `java.lang` 단순 이름인 `X`는 JDK 타입으로 본다) |
| DB2 | 관측 단언: 각 테스트는 ① 업무 DB 단언(`assert*` 인자에 `sharedDb()`/`db().`/`TestSchema`·`SchemaDb` 별칭 조회)과 ② 완료 결과 단언(`awaitCompletion`이 돌려준 값의 `succeeded()`/`failed()`, 주입은 `invoke().ok()`/`error()`)을 모두 가진다. 로그 단언(`stdout()`, `docker logs`)은 위반 |
| DB3 | 완료 장벽 선행: 부정 단언(3a LB5와 같은 판별 — `assertEquals(0, x)`, `isZero()`, `isEmpty()`, `assertFalse`, `assertNull` 등) 앞에 같은 메서드에서 `awaitCompletion(`, `invoke(` 또는 `awaitJobsDone(`가 먼저 나와야 한다(`awaitJobsDone`은 일치하는 잡이 1건 이상이어야 반환하므로 "아무것도 안 돌았다"를 가리지 못하는 완료 장벽이다) |
| DB4 | setup 선행·수명: setup 호출(`executeFile`/`execute`/`update`/`WireMockStubs.register`)은 모두 `startInstance(`·`insertOneTime(`·`nudge(`·`invoke(`보다 앞에 온다(`finally` 블록 안의 teardown 호출은 제외). `TestSchema`·`Instance`는 try-with-resources 또는 `finally`의 `close()` 안에서만 쓴다. `insertOneTime` 핸들은 `finally`에서 `cleanup(`한다 |
| DB5 | 모드별 락·스코프: 모든 클래스에 `batch:global` READ. `shared_correlated`: `dbjob:<lib>:<name>` READ + `table:<T>` READ(`parallel_safety.tables` 각각), `insertOneTime` 인스턴스 인자와 DB 단언 SQL·바인딩에 `tid` 포함. `serialized`: `dbjob:<lib>:<name>` READ_WRITE + `table:<T>` READ_WRITE, 기준선 변수 사용. 공유 모드는 1차 정적 `Db.` 금지. `isolated_instance`: `TestSchema.create(` 사용 |
| DB6 | 메타 SQL은 어댑터 경유만: 테스트 소스의 문자열 리터럴(텍스트 블록 포함)에 batch-map `meta.tables`의 값(접두 포함, 대소문자 무시, 단어 경계)이 나오면 위반. 금지 목록은 batch-map에서 읽는다(검사기에 라이브러리 이름이 없다 — 버전 지침 강제). 같은 진입점의 `sql/{file_stem}-*.sql`에도 같은 규칙을 적용한다. `--sql-dir`의 teardown SQL 요구는 `isolated_instance`에서 면제한다(테스트별 스키마째 폐기되므로 — 스케줄 `db_per_test`와 같은 취급). 공유 모드는 그대로 요구한다 |
| DB7 | 대기 시한: 대상 호출의 `Duration.ofX(N)`은 리터럴이고 각각 ≤ 10분. 상수·계산식은 위반 |

판정 한 줄 알고리즘(F-I10):
- DB2: 테스트 메서드마다 `assert*`/AssertJ 인자 집합에서 (업무 DB 조회 수신자 ∃) ∧ (완료 결과 메서드 호출 ∃)이면 통과, 아니면 위반. 로그 인자가 하나라도 있으면 위반.
- DB5: 클래스 어노테이션에서 `@ResourceLock` (키, 모드) 집합을 만들고, batch-map `isolation.mode`로 정한 필요 집합 ⊆ 선언 집합이면 통과. 공유 모드는 추가로 메서드 본문의 `Db.` 정적 호출 0건.
- DB7: 대상 메서드는 `startInstance`, `trigger`, `awaitCompletion`(정적·인스턴스), `insertOneTime`, `nudge`, `invoke`, `awaitJobsDone`이다. 그 인자 중 `Duration`형 자리가 `Duration.of(Seconds|Minutes|Millis)(<정수 리터럴>)`이고 값 ≤ 600초면 통과.
- `--profile dbjob`인데 `--batch-map`이 없거나 읽을 수 없으면 exit 2와 "dbjob 프로필은 --batch-map 필요(DB5·DB6 판정 근거)"를 출력한다(DB6 금지 목록의 출처이기 때문).
- selftest는 DB1~DB7 각각에 위반 1건과 통과(음성) 1건을 둔다.

### 6.7 `prepare-test-env` 확장

- 탐지: 어댑터 레지스트리의 `signals`로 `dbjob.present`, `libs[]`(lib, 버전 후보, 어댑터), `ddl`(어댑터 `ddl()`), `datasource_separate`를 산출물에 넣는다.
- DDL: 어댑터 `ddl().strategy == files`이면 `--write-ddl DIR`이 어댑터 리소스를 `04-dbscheduler-<db>.sql`로 쓴다. 앱 마이그레이션(`src/main/resources/db/migration/**/*.sql`, Liquibase changelog)에 `scheduled_tasks`(실제 이름은 `meta`)가 있으면 `app_migration`이라 쓰지 않는다. JobRunr는 `library_auto`이므로 DDL 파일이 없다. `isolation.db_per_test.ddl_files`에 업무 DDL과 `04-…`를 넣는다. `TestSchema`의 인프라 DDL 판정 접두(`INFRA_DDL_MARKERS`)에 `dbscheduler`를 추가해 `app_migration` 전략에서도 이 파일은 적용되게 한다(Java·Python 같은 규칙).
- compose 서비스(MySQL/MariaDB/PostgreSQL에서 생성. PostgreSQL이면 `dbjob-isolated` 생략 + 경고):

```yaml
  dbjob:                 # 공유 SUT + 테스트별 DB 경로 인스턴스 — 원래 entrypoint (참 블랙박스)
    build: { context: .., dockerfile: docker/Dockerfile }
    profiles: [dbjob]
    depends_on: { db: { condition: service_healthy } }
    environment: { TZ: UTC, SPRING_DATASOURCE_URL: "jdbc:mysql://db:3306/dbjobdb?connectionTimeZone=UTC", SPRING_DATASOURCE_USERNAME: dbjob_user, SPRING_DATASOURCE_PASSWORD: dbjob_pass, JAVA_TOOL_OPTIONS: "${JAVA_TOOL_OPTIONS:-}" }
    volumes: [ "./jacoco-agent:/jacoco", "./jacoco-output:/jacoco-output" ]
    entrypoint: ["java", "-jar", "/app/app.jar"]

  dbjob-isolated:        # 주입 대상 전용 — PropertiesLauncher + /bbtg 오버라이드 (그레이박스)
    # dbjob 과 동일 + volumes 에 ./bbtg-override:/bbtg:ro, restart: "no",
    # entrypoint 는 2차 scheduled-inject 와 같은 PropertiesLauncher 형식 (launcher_class 는 Boot 버전으로)
```

- PostgreSQL이면 `SPRING_DATASOURCE_URL`을 `jdbc:postgresql://db:5432/<db>?options=-c%20TimeZone=UTC`로 쓰고 `init-db/04-dbscheduler-postgresql.sql`(어댑터 렌더 결과)을 함께 산출한다(§3.2 매트릭스).
- 기존 `db` 서비스의 `--default-time-zone=+00:00`(2차)을 그대로 쓴다. 호스트 포트는 1·2차와 같다(13307·9091). 그래서 E2E는 다른 단계 E2E와 동시에 돌리면 안 된다.

### 6.8 라우팅

- `commands/create.md`: 판정표에 "등재 kind가 `db_job`만 → `generate-dbjob-tests`" 행을 추가한다. 혼합이면 **배치 → 스케줄 → 리스너 → db_job** 순서로 지시서를 수행하고, pre-step(compose·DDL·override.jar·probe)은 1회만 한다. `override.jar`는 마지막 단계 실행기로 빌드한다(§6.5).
- `commands/run.md`: `*DbJobBlackBoxTest` → `run-dbjob-tests`. 혼합이면 `run-batch-job` → `run-scheduled-job` → `run-listener-tests` → `run-dbjob-tests` 순서로 돌리고 `--server-dir`을 공유한다.

### 6.9 `plan-tests`·`derive-test-data`

- `plan-tests --entry-kind dbjob`은 §6.3 케이스 표를 쓴다. `dataVariant`는 `derive-test-data`가 데이터 클래스 필드(또는 JDK 타입)에서 고른 경계값 최대 2개다.
- `derive-test-data --dependency-map`은 상관 필드 값을 `${TID}` 기반으로 만든다(3a와 같음). `instance_id` 상관이면 인스턴스 이름 `<tid>-<n>`을 setup 값에 쓴다.

### 6.10 `common_lib/shared_sut.py` 추출 경계

`run-listener-tests/cli.py`에서 옮기는 것(이름은 run-listener-tests에서 **같은 이름으로 다시 import**해 3a selftest가 `rlt.<이름>`으로 접근하는 지점과 가짜 docker(PATH) 방식이 그대로 동작하게 한다):

| 옮기는 것 | 원래 위치 | 비고 |
|---|---|---|
| `EXIT_INTERRUPTED`, `LOG_TAIL`, `READY_GATE_MSG` | 상수 | 정본 문구 유지 |
| `option_key`, `merge_sut_args(base_args, maps, props)` | `shared_sut_args`의 일반형 | 3a는 `shared_sut_args(maps, props) = merge_sut_args(DISABLE_ARGS, shared_maps_of(maps), props)`로 남긴다 |
| `rewrite_db`, `parse_db_url`, `compose_config`, `service_env`, `literal`, `published_ports`, `host_port`, `port_open` | 입력 해석 | |
| `load_json_artifact(project_dir, rel)` | `load_startup` 일반화 | 3a `load_startup`은 래퍼 |
| `SharedState` | `State`의 브로커 무관 필드(base, cwd, run_id, registry, resources, mysql_cmd, dialect, schema_base, services, owned, keep_infra, shared, infra_ready, interrupted, timed_out, aborted, label_leaks, leaks, active) | 3a `State(SharedState)`가 precreated·mgmt·shared_maps를 더한다 |
| `fail`(`_fail`), `interrupt_once`(`_interrupt_once`), `run_cmd`(`_run`), `container_state`, `logs_tail`, `diagnostic_lines`, `run_tests_interruptible`, `step`(`_step`) | 실행 상태·출력 | 3a에는 밑줄 이름 별칭을 둔다 |
| `up_base_services(st, present, label)` | `run_main`의 기반 서비스 블록 | |
| `create_run_schema(st, schema, db_user, ddl_files)` | `run_main`의 run 스키마 블록 | |
| `start_shared(st, cmd)`, `report_shared_exit`, `stop_shared` | 공유 SUT | |
| `merge_coverage(st, out_dir, server_dir, cli_jar, base_package, include_previous)` | `run_main`의 머지 블록 | |
| `schema_sys_props`, `ddl_files_for` | sys prop·DDL | |
| `leak_scan_base(st, shared_suffixes)` | `leak_scan`의 컨테이너·스키마 부분 | 스키마 = 레지스트리 ∪ `filter_run_schemas`(tid 형식, 변경 없음 — 다른 run-id 배제 유지) ∪ `SHOW DATABASES` 중 `schema_prefix(base, run_id) + sfx`와 **정확히 일치**하는 이름(`sfx ∈ shared_suffixes`). 3a는 `("shr",)`, 3b는 `("dbj",)`. 3a `leak_scan` = base + 브로커 이름. 중단 경로 DROP은 레지스트리 기반이라 두 접미사 모두 `+` 기록으로 회수된다. selftest: 두 접미사 각각의 발견, 다른 run-id의 `…shr`/`…dbj` 무시, 레지스트리 잔존 DROP(크래시 회수) |
| `teardown(st, hooks)` | `teardown` | 훅: `before_stop`(3a: LAG 경고), `interrupt_cleanup`(3a: 브로커 자원), `normal_cleanup`(3a: 사전 생성 토픽), `extra_leaks`(3a: 브로커 이름), `ok_message` |
| `run_entry(main_fn, st, hooks)` | `main`의 try/except/finally·종료 코드 매핑 | |

3a에 남는 것: `Mgmt`, `ctl_consumers`, `Gate`, Kafka·Rabbit 헬퍼, 토픽 사전 생성, LAG 경고, 브로커 정리·목록, `run_probe`, `run_build_override`, `listener_sys_props`, `load_listener_maps`/`select_maps`/모드 필터.

**수용 조건**: 추출 커밋 전후로 `run-listener-tests` selftest가 같은 결과(케이스 수·통과)를 내고, 하네스 리스너 10케이스와 3a E2E 회귀 부분집합(§10.3 E2E-D17)이 green이다. 추출은 3b 기능 커밋보다 **먼저** 별도 커밋으로 한다. 검증: ① `run-listener-tests` selftest에 `rlt.<이름> is shared_sut.<이름>` 동일성 검사(옮긴 이름 전부) ② `git log --diff-filter=A --format=%H -- skills/run-dbjob-tests/cli.py`의 커밋보다 `skills/common_lib/shared_sut.py`를 처음 만든 커밋이 먼저인지 보는 스크립트 검사(C-I12).

## 7. 데이터 흐름 (지시서 D0~D6)

1. **Pre-Step**(C-I6 순서): `prepare-test-env --write-ddl docker/init-db`(`dbjob`/`dbjob-isolated`, `04-dbscheduler-<db>.sql`) → `inspect-batch --list` + 진입점마다 잠정 `inspect-batch --dbjob <lib>:<id>`(`version.confirmed=false`) → 패키징 → `run-dbjob-tests --build-override`(주입 대상이 있거나 혼합 실행이면) → `run-dbjob-tests --probe-startup`(잠정 batch-map에서 프로브 대상 선택).
2. **D0** 진입점마다 `inspect-batch --dbjob <lib>:<id>`를 **다시** 실행해 확정한다(프로브의 버전·`nudge_ok`·`injection_*`·`far_future` 반영, `version.confirmed=true`). `generation: unsupported`면 사유를 보고하고 그 진입점은 건너뛴다. `pending_choice`면 확인 질문(무응답이면 `serialized`).
3. **D1~D3** 1·2·3a와 같다: `scan-test-assets --entry`, `inspect-stack`, `plan-tests --entry-kind dbjob`, `dependency-map --entry-kind dbjob`, `find-external-calls` → `inspect-batch --external-calls`, `derive-test-data`. `--dbjob`에서도 `--external-calls`는 `external_isolation`을, `--parallel-override`는 `parallel_safety`를 1·2·3a와 같은 규칙으로 병합하고, 재실행 시 이전 값을 보존한다(REQ-405).
4. **D4** 코드 생성: 템플릿 복사(진입점들의 `adapter_java_class`에 해당하는 어댑터만), 클래스 `{Pascal}DbJobBlackBoxTest`, `sql/{file_stem}-setup.sql`/`-teardown.sql`(공유 모드는 tid 범위 DELETE), `wiremock/{file_stem}-…json`, 데이터는 리터럴 JSON 텍스트 블록 또는 `JavaSerial.of(…)`.
5. **D5** `check-test-code --profile dbjob --batch-map …`.
6. **D6** `run-dbjob-tests …` → `assess-coverage` → `assess-mutation`(`--restart-cmd "docker compose … build dbjob dbjob-isolated"`, `--test-cmd "… run-dbjob-tests … --no-coverage"`).

## 8. 테스트 코드 패턴 (발췌)

**JobRunr recurring, `isolated_instance`(외부화 cron):**

```java
@Execution(CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class JobrunrSettleDailyDbJobBlackBoxTest {

    private static final String STEM = "jobrunr-settle-daily";

    @Test
    void success_settleDaily() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/jobrunr-settle-daily-setup.sql", Map.of("TID", tid));          // DB4: 기동 전 setup
            try (DbJobEnv.Instance app = DbJobEnv.startInstance(tid, STEM, s, List.of(), Duration.ofSeconds(40))) {
                DbJobEnv.Handle h = app.trigger();                                                  // SCHEDULED 행 대기 → 주차 → nudge
                DbJobEnv.Completion c = app.awaitCompletion(h, Duration.ofSeconds(60));
                assertTrue(c.succeeded(), c.toString());
                assertEquals(3, s.db().count("SELECT COUNT(*) FROM SETTLEMENT WHERE status = 'DONE'"));
            }
        }
    }

    @Test
    void noTarget_settleDaily() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid);
             DbJobEnv.Instance app = DbJobEnv.startInstance(tid, STEM, s, List.of(), Duration.ofSeconds(40))) {
            DbJobEnv.Completion c = app.awaitCompletion(app.trigger(), Duration.ofSeconds(60));   // DB3: 부정 단언 전 장벽
            assertTrue(c.succeeded(), c.toString());
            assertEquals(0, s.db().count("SELECT COUNT(*) FROM SETTLEMENT"));
        }
    }
}
```

**db-scheduler one-time, `shared_correlated`(`java_builtin`):**

```java
@Execution(CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
@ResourceLock(value = "dbjob:dbscheduler:notify-user", mode = ResourceAccessMode.READ)
@ResourceLock(value = "table:NOTIFICATION", mode = ResourceAccessMode.READ)
class DbschedulerNotifyUserDbJobBlackBoxTest {

    private static final String STEM = "dbscheduler-notify-user";

    @Test
    void success_notifyUser() throws Exception {
        String tid = BatchLauncher.nextTid();
        SchemaDb db = DbJobEnv.sharedDb();
        DbJobEnv.Handle h = DbJobEnv.insertOneTime(db, STEM, tid + "-1", JavaSerial.of(tid + "-u1"));
        try {
            DbJobEnv.Completion c = DbJobEnv.awaitCompletion(db, h, Duration.ofSeconds(30));
            assertTrue(c.succeeded(), c.toString());
            assertEquals(1, db.count("SELECT COUNT(*) FROM NOTIFICATION WHERE user_id = ?", tid + "-u1"));
        } finally {
            DbJobEnv.cleanup(db, h);
            db.update("DELETE FROM NOTIFICATION WHERE user_id LIKE ?", tid + "%");
        }
    }
}
```

**주입 폴백(`java_custom`, 기본 Java 직렬화의 `MailRequest`):**

```java
@Test
void injectSuccess_sendMail() throws Exception {
    String tid = BatchLauncher.nextTid();
    try (TestSchema s = TestSchema.create(tid)) {
        WireMockStubs.register(Files.readString(Path.of("src/test/resources/wiremock/dbscheduler-send-mail-ok.json"))
                .replace("${TID}", tid));                                                       // 2차 API: register(String mappingJson)
        InvokeLauncher.Result r = DbJobEnv.invoke(tid, "dbscheduler-send-mail", s,
                """
                {"mailId":"%s-m1","to":"a@example.com","template":"WELCOME"}""".formatted(tid), Duration.ofSeconds(90));
        assertTrue(r.invoke().ok(), r.invoke().toString());
        assertEquals(1, s.db().count("SELECT COUNT(*) FROM MAIL_LOG WHERE mail_id = ? AND status = 'SENT'", tid + "-m1"));
    }
}
```

위 세 발췌는 `tests/validate-fixtures/dbjob-valid/`에 컴파일 가능한 클래스로 그대로 두고, 하네스 `check-test-code(dbjob-valid)`와 E2E-D1의 컴파일 단계가 함께 검사한다(C-I10). 발췌가 실제 템플릿 API와 어긋나면 그 단계가 red가 된다.

## 9. 에러 처리

| 상황 | 동작 |
|---|---|
| `dbjob-startup.json` 없음 | precheck exit 3("`--probe-startup` 먼저") |
| 프로브 ④ 발화 실패 | `nudge_ok=false` 기록 + exit 3. 이후 `inspect-batch`가 그 lib의 DB 경로 진입점을 `unsupported(nudge_failed)`로 판정 |
| 버전 범위 밖 / Boot 4 | `generation: unsupported(unsupported_version)`. 생성기는 보고만 |
| batch-map 버전 ≠ 프로브 실측 | precheck exit 3("inspect-batch 재실행") |
| 스키마 생성 권한 없음 | precheck exit 3 + `--dbjob-isolation serialized` 안내(`jobrunr.recurring`은 대안 없음 명시) |
| 공유 SUT 준비 게이트 시한 초과 | exit 3 + `준비 게이트 시한 초과` + 미준비 항목 + 로그 tail. 컨테이너·run 스키마 정리 |
| 인스턴스 미준비(테이블·행·주차) | `AssertionError("인스턴스 미준비: 미충족=…")` → close |
| JobRunr SCHEDULED 행 미생성 | `AssertionError("JobRunr SCHEDULED 행 미생성 … 서버 미기동 또는 마스터 미선출")` |
| nudge 갱신 0행 | 1초 × 5회 재시도 후 `AssertionError("nudge 0행 — picked/상태 전이 중")` |
| 완료 시한 초과 | `AssertionError("잡 미완료: … 마지막 행=…")` + 컨테이너 State |
| `GONE`(행 삭제·DELETED) | `AssertionError("잡 행 소실: …")` |
| 동거 가드 발동 | 컨테이너를 띄우지 않고 `AssertionError("동거 하드코딩 스케줄 … 발화")` |
| `--probe-startup`인데 batch-map 없음 | exit 3("inspect-batch --dbjob 을 먼저", C-I6) |
| 시각 컬럼 형이 datetime/timestamp가 아님 | 그 lib DB 경로 `unsupported`(C-I8) |
| 주입 러너 오류(`TaskNotFound`/`SchedulerNotStarted`/`JacksonMissing`/데이터 바인딩) | `BBTG_INVOKE … result=ERROR exception=…` → exit 1 → 테스트는 `invoke().error()`로 진단 |
| 공유 SUT 테스트 중 사망 | 테스트 결과와 무관하게 exit 1 + exit code·OOMKilled·로그 tail(3a M1) |
| 정상 종료 후 컨테이너·스키마 잔존 | exit 4 + 목록(삭제 안 함) |
| SIGINT/SIGTERM | 정리 → exit 130 |
| 완료 시한 초과(일반) | `AssertionError("잡 미완료: <lib>:<id> 시한=<n>s 마지막 행=<컬럼=값…> 컨테이너=<State.Status>/<ExitCode>")` |
| one-time `picked=1`이 시한까지 지속 | `AssertionError("picked=1 고착: <task>/<instance> — 실행 중 또는 dead execution, 컨테이너=<State>")` |
| `insertOneTime` 기본키 중복 | `AssertionError("one-time 인스턴스 중복: <task>/<instance> — tid 재사용 또는 이전 행 미정리")`(SQL 상태 23000을 감싼다) |
| 주입 데이터 바인딩 실패 | `BBTG_INVOKE … result=ERROR exception=<Jackson 예외 FQN> message=<1줄>`, exit 1 |
| `dbjob-startup.json` 손상·구버전 | `inspect-batch` 경고 + 프로브 없음으로 처리, 실행기 exit 3 |
| 알 수 없는 `--dbjob` id / `--adapter` id | exit 1 / exit 2 |
| 비대상 recurring이 테스트 중 실행됨(사후 검사) | `AssertionError("비대상 recurring <id> 이 테스트 중 실행됨 — 주차 경쟁 …")` |

## 10. 테스트 전략

### 10.1 fixture `tests/springboot-dbjob`

Spring Boot 3.5.16(JobRunr 9.0.1 starter의 빌드 기준과 일치 — plan에서 확정), `jobrunr-spring-boot-3-starter` 9.0.1, `db-scheduler-spring-boot-starter` 16.12.0, JdbcTemplate·MyBatis, MySQL, WireMock(외부 파트너 API). db-scheduler 직렬화기는 기본 Java다. `@Profile("json")`인 `DbSchedulerCustomizer` 빈은 `JacksonSerializer`를 쓴다.

| 진입점 | 형태 | 역할 |
|---|---|---|
| `jobrunr:settle-daily` | `@Recurring(id="settle-daily", cron="${app.jobs.settle-cron}")`, `SETTLE_REQ` → `SETTLEMENT` | 외부화 cron, isolated: success·noTarget |
| `jobrunr:weekly-report` | `@Recurring(id="weekly-report", cron="0 3 * * MON")` + `@Job(retries=2)` + WireMock | 하드코딩 cron, 첫 실패 관측(§2.4), externalDependencyError |
| `jobrunr:chain-kickoff` | `@Recurring(id="chain-kickoff", interval="PT6H")`, 본문이 `BackgroundJob.enqueue(() -> chain.follow(id))` | interval 대상, 완료 대기 헬퍼(§6.4) |
| `jobrunr:heartbeat` | `@Recurring(id="heartbeat", interval="PT30S")`, `HEARTBEAT`만 씀 | 동거 하드코딩 짧은 주기(테이블 비중첩 → 경고만) |
| `dbscheduler:purge-expired` | `Tasks.recurring("purge-expired", Schedules.daily(LocalTime.of(4, 0)))`, `EXPIRING_ITEM` 삭제 | 하드코딩 `nudge` 모드, isolated: success·noTarget |
| `dbscheduler:partner-sync` | `Tasks.recurring("partner-sync", Schedules.parseSchedule(syncSchedule))`, `@Value("${app.dbs.sync-schedule}")`, WireMock → `PARTNER_SYNC` | 외부화 → `startup` 모드, success·failure |
| `dbscheduler:notify-user` | `Tasks.oneTime("notify-user", String.class)`, 데이터 → `NOTIFICATION(user_id)`, `FAIL-` 접두면 예외 | `java_builtin`(기본) / `json`(json 프로필), shared_correlated: success·failure·dataVariant |
| `dbscheduler:send-mail` | `Tasks.oneTime("send-mail", MailRequest.class)`(SUT 고유 `Serializable`), WireMock → `MAIL_LOG` | 기본 프로필: `java_custom` → 주입. json 프로필: `json` → shared_correlated |
| `dbscheduler:rebuild-cache` | `Tasks.oneTime("rebuild-cache")`(void), `UPDATE CACHE_STATS SET rebuilds = rebuilds + 1` | 상관 none → isolated(DB 경로). E2E-D8에서 `serialized` 강제 |

| 테이블 | 상관 컬럼 | 쓰는 진입점 |
|---|---|---|
| `SETTLE_REQ(id PK, amount, status)`, `SETTLEMENT(id PK, req_id, status)` | — | settle-daily |
| `REPORT_LOG(id PK, week, partner_ref)` | — | weekly-report |
| `CHAIN_LOG(id PK, step)` | — | chain-kickoff·follow |
| `HEARTBEAT(id PK, at)` | — | heartbeat |
| `EXPIRING_ITEM(id PK, expires_at)` | — | purge-expired |
| `PARTNER_SYNC(id PK, synced_at, partner_ref)` | — | partner-sync |
| `NOTIFICATION(user_id VARCHAR(64) PK, created_at)` | `user_id` | notify-user |
| `MAIL_LOG(mail_id VARCHAR(64) PK, status)` | `mail_id` | send-mail |
| `CACHE_STATS(id TINYINT PK, rebuilds BIGINT)` + 초기 행 `(1, 0)` | — | rebuild-cache |

정적 전용 소스(컴파일 안 함, `tests/validate-fixtures/dbjob-static/`): `recurringWithPersistentSchedule`, Mongo `StorageProvider`, Boot 4 starter pom, JobRunr 10.0.0 pom(범위 밖), JobRunr 9.1.0 pom(미검증 마이너), 하드코딩 `FixedDelay.ofSeconds(10)` 대상(재실행 → unsupported), 대상 테이블을 쓰는 동거 하드코딩 `FixedDelay`(→ coexisting_conflict), `@Profile("json")` 직렬화기, 미해석 `${missing.cron}`, `-` 스케줄 대상.

### 10.2 하네스·selftest

- `tests/run_tests.py`에 10케이스를 추가해 **70케이스**가 된다(정본은 요구사항명세 부록 A):
  - `inspect-batch --list`(dbjob fixture)
  - `--dbjob` 4건: `jobrunr:settle-daily`, `dbscheduler:purge-expired`, `dbscheduler:notify-user`, `dbscheduler:send-mail`(주입)
  - `prepare-test-env`(dbjob 서비스·DDL)
  - `plan-tests dbjob`
  - `dependency-map dbjob`
  - `check-test-code dbjob` valid/invalid
- selftest 신설 2종으로 **21스위트**가 된다.
  - `run-dbjob-tests`: 가짜 docker, 게이트·주차 SQL 조립, 레지스트리·누수·SIGINT, precheck, `--dry-run`, **가짜 어댑터 실행기 케이스**(§4.5)
  - `generate-dbjob-tests`: `DbJobEnv --dry-run`(DB 없음), `FakeAdapter` 컴파일·디스패치, `JavaSerial` JDK 제한, `DbJobInvokeRunner` 컴파일(db-scheduler jar 없이), `parseInvoke` 접두 필터(두 줄 stdout, C-I1), `InvokeLauncher` 2차 argv 불변 + dbjob argv(C-I2)
- 기존 selftest 확장:
  - `common_lib`: `dbjob_adapter_contract`(등록된 모든 어댑터 + `fake_v1`·`fake_v2` 파라미터화), `dbjob_sql_parity`(Java `--dump-sql` ↔ Python, 빈 keep 목록·`far_future` 변형·capabilities 포함, JDK 17 없으면 SKIP), 어댑터 격리 lint(red, L-I7), DDL 렌더(비기본 테이블 이름·잘못된 식별자 fail-closed, G-I4), `shared_sut` 단위(누수 접미사 `shr`/`dbj`, G-I5)
  - 2차 `generate-scheduled-tests`: `bbtg.invoke.mode` 기본값에서 기존 기대값 불변, `block-only`에서 `BBTG_INVOKE` 미출력
  - `inspect-batch`: `dbjob_judge` §3.1 표 전 행, 가짜 어댑터 판정, `registry.select` 표
  - `check-test-code`: DB1~DB7 위반 각 1건 이상
  - `prepare-test-env`, `plan-tests`, `entry_point`
- 1·2·3a selftest 기대값 불변(특히 `run-listener-tests` 734줄 selftest — 추출 회귀). Python 3.9와 tree-sitter 폴백 모드에서도 green이어야 한다.

### 10.3 E2E (`tests/e2e/dbjob/run_e2e.py --all`, Docker)

**완료 정의에 포함**: 아래 E2E-D1~D17 전부 PASS, 요구사항 매트릭스 대상 100%, 1·2·3a 회귀 green, 누수 0.

| 케이스 | 검증 |
|---|---|
| E2E-D1 | 고정 산출물(`examples/dbjob/`) 존재 + `check-test-code --profile dbjob` 전부 exit 0 + 지원 클래스(어댑터 2종 포함) fixture classpath에서 컴파일 |
| E2E-D2 | (D2a, 맨 앞) 새로 `--probe-startup` → `dbjob-startup.json`(`libs.jobrunr.version=9.0.1`, `libs.dbscheduler.version=16.12.0`, 두 `nudge_ok=true`, `injection_ok=true`). (D2b, 맨 뒤) D3~D8이 `--server-dir`로 공유 머지한 exec 기준 비-diagnostic 테스트 합계 ≥ 20 green·커버리지 ≥ 70% PASS, `assess-mutation`(notify-user 핸들러) 판정 기록(정보용 — 1·2·3a와 같이 게이트 아님, F-I14). 테스트를 D2에서 다시 돌리지 않는다(F-I4) |
| E2E-D3 | JobRunr isolated: settle-daily success·noTarget, weekly-report 첫 실패 관측(`@Job(retries=2)` — `state=SCHEDULED` + `FailedState` 판정) + externalDependencyError green. 각 테스트 종료 시 비대상 테이블(`HEARTBEAT`, `CHAIN_LOG`) 0행 + `nonTargetActivity` 0건. heartbeat 첫 실행 실측(결정적, C-I9): 주차 전에 읽은 heartbeat SCHEDULED 행의 원래 `scheduledAt` ≥ 컨테이너 기동 시각 + 20초(어댑터 `immediate_initial=false`와 일치). `chain-kickoff`(D15)도 이 실행에 묶는다 |
| E2E-D4 | db-scheduler recurring isolated: purge-expired(`nudge`) success·noTarget, partner-sync(`startup`) success·failure green. 완료 뒤 대상 행 `execution_time == far_future`(재주차, `nudge` 모드) 또는 ≥ 완료 시각 + 86400초(`startup` 모드)를 양성 단언하고, 3 × poll(3초) 동안 `last_success` 재변화 없음(F-I3) |
| E2E-D5 | one-time shared_correlated(기본 프로필): notify-user success·failure(`consecutive_failures=1`, teardown 뒤 행 0)·dataVariant. 병렬도 4로 3회 반복 green, run record 시작·종료 구간이 겹치는 테스트 쌍이 1개 이상(결정적 중첩 판정, `max_concurrency ≥ 2`), 교차 오염 0(다른 tid 행 미변경) |
| E2E-D6 | json 패스: `--spring-profile json`으로 재판정 → send-mail·notify-user `encoding=json`, `shared_correlated` → `--prop spring.profiles.active=json`으로 실행 green |
| E2E-D7 | 주입 폴백(기본 프로필 send-mail `java_custom`): `injectSuccess`(OK, MAIL_LOG SENT) + `injectFailure`(WireMock 5xx → `exception=TaskFailed`, exit 1) green. 주입 SUT에서 비대상 recurring 미실행(`EXPIRING_ITEM` 불변) |
| E2E-D8 | serialized 강제(rebuild-cache, `--dbjob-isolation serialized`) 4개 테스트가 WRITE 락으로 겹치지 않음(run record 구간 비중첩) + 차분 단언 green. 이어서 기본(isolated) 재판정 후 별도 클래스 `DbschedulerRebuildCacheIsolatedDbJobBlackBoxTest#aggregate_rebuildCache`가 집계값 정확 일치 |
| E2E-D9 | 동거 가드: ① 정적 — fixture `--list`에서 heartbeat `window_risk=true` 경고 + 대상 generation supported, 정적 소스 coexisting_conflict·target_reexec → `unsupported`. ② 런타임 — batch-map 사본의 weekly-report `cron6`를 리스트 `["*/10 * * * * *"]`(10초마다 발화)로 바꿔 settle-daily 테스트 실행(고정 오프셋 "지금+20초"는 mvn·실행기 기동 지연 뒤 가드 창 W를 벗어날 수 있어 바꿨다) → 컨테이너 미기동 + `AssertionError("동거 하드코딩 스케줄 …")`(diagnostic) |
| E2E-D10 | 프로브 발화 실패: `--prop jobrunr.background-job-server.enabled=false`를 강제한 프로브 → exit 3 + `libs.jobrunr.nudge_ok=false` → `inspect-batch` settle-daily `generation_reasons`에 `nudge_failed` |
| E2E-D11 | 버전 어댑터(정적, Docker 불필요): 9.1.0 → 경고 + supported, 10.0.0 → `unsupported_version`, `--adapter jobrunr=jobrunr_v9` 강제 + 실측 없음 → unsupported 유지, Boot 4 starter → 정적 등재 + 런타임 unsupported, 빌드 9.0.0 vs 프로브 9.0.1 → 실측 우선 경고 |
| E2E-D12 | SIGINT 중 정리(diagnostic 테스트가 컨테이너 running·스키마 생성 뒤 stdout에 `BBTG_E2E_MARK ready`를 찍고, 하네스는 그 줄을 본 뒤 SIGINT — F-I8): 공유 SUT·인스턴스 컨테이너·스키마(`dbj` 포함) 잔존 0, exit 130 |
| E2E-D13 | exit 4: diagnostic 테스트가 `TestSchema.close()`를 우회해 스키마를 남김 → exit 4 + 이름 출력 + 미삭제(이후 스크립트가 try/finally로 직접 삭제) |
| E2E-D14 | 준비 게이트 실패: `--ready-timeout 1` → exit 3 + `준비 게이트 시한 초과` + 미준비 항목, 컨테이너·run 스키마 잔존 0 |
| E2E-D15 | 완료 대기 헬퍼: chain-kickoff 테스트가 `awaitJobsDone(…, "follow")`로 후속 잡 SUCCEEDED 확인 후 `CHAIN_LOG` 2행 green |
| E2E-D16 | 문서: README KO/EN, `plugin.json` 1.5.0, `ci.yml` 주석(70케이스/21스위트), 라우팅 문구(create·run), SKILL.md "어댑터 추가 가이드" 존재 |
| E2E-D17 | 빠른 회귀(`--regression` — `--all`에 포함되지 않음): `run_tests.py` 70/70, `run_selftests.py` 21/21, compileall, 3a E2E `--case E2E-L1 --case E2E-L3 --case E2E-L12 --case E2E-L13 --case E2E-L19`(공유 SUT 추출 회귀), 2차 `--case E2E-S1 --case E2E-S11 --case E2E-S12`, 1차 `--case E2E-B8 --case docs_check`(1.5.0·70·21 기대값 갱신) |

- **시간 예산**: `tests/e2e/dbjob/run_e2e.py --all`(D1~D16) ≤ 1500초(25분). 첫 측정 후 1회, 상한 2400초까지만 개정할 수 있다(REQ-386은 분모에 남는다). 회귀 부분집합(D17)은 별도로 측정해 기록한다. 테스트별 인스턴스(D3·D4·D7·D8)마다 Spring Boot JVM이 뜨는 것이 주요 변수다. 단축은 3a Ruling 17처럼 단언을 약화하지 않는 방식(케이스 묶음, 비-Docker 케이스 병행)만 쓴다.
- **모드 정의(C-I10)**: `run_e2e.py --all` = D1~D16, `--regression` = D17. PR 전 정본 회귀 게이트는 1·2·3a 각 E2E의 `--all` 전체 실행이고(요구사항명세 REQ-382~384, 소요 시간은 측정·기록만 한다), D17은 빠른 사전 점검이다.
- **케이스별 예산(F-I4, 초)**: D1 40, D2a 90, D2b 200, D3(+D15) 220, D4 160, D5 140, D6 120, D7 110, D8 110, D9 50, D10 80, D11 10, D12 50, D13 50, D14 30, D16 10 — 합계 1470. 첫 측정 뒤 케이스별 실측을 함께 기록한다.
- **시각 회피(F-I1)**: 하네스는 시작 시 fixture 하드코딩 발화 시각(`purge-expired` 매일 04:00 UTC, `weekly-report` 월요일 03:00 UTC, JobRunr cron)이 [지금, 지금 + 2400초]와 겹치는지 계산한다. 겹치는 시각까지 W(640초) 이하면 그 시각 + 60초까지 기다리고, 더 멀면 exit 3("fixture 하드코딩 발화 시각 HH:MM 과 겹침 — 이후 재실행")이다. 판단과 대기 시간을 로그에 남긴다.
- **누수 점검 범위(G-I5, F-I9)**: 이 E2E 세션이 쓴 RUN_ID 집합만 본다 — 라벨 `bbtg.run=<RUN>`, 기록한 compose 프로젝트 이름, 스키마 `<base>_T<RUN_ID>…`. 세션 전부터 있던 자원은 누수로 세지 않고 지우지도 않는다.
- **PostgreSQL 런타임**: 실행기 PostgreSQL 분기는 가짜 docker selftest로만 검증한다(런타임 미검증, 요구사항명세 REQ-394 🔵).
- 런타임 E2E가 없는 동작과 근거:
  - PostgreSQL `serialized`: 차분·락 코드는 D8(MySQL 강제)과 같고 방언만 다르다. selftest(`prepare-test-env` 레시피, 판정표)로 갈음한다.
  - MariaDB: 2차와 같이 구문 selftest로 갈음한다.
  - 하드코딩 짧은 one-time 재시도 경고: 정적 판정 selftest로 갈음한다.

## 11. 문서

- README KO/EN: 특징 1줄, 지원 라이브러리·버전 표(어댑터 id), 격리 모드 3종 표, **그레이박스 한계 문단**(주입 테스트에만 bbtg 빈 4개), 사전 준비(DDL, 프로브), 구조 트리, 스킬 표 2행, fixture 표 1행, 라우팅, `examples/dbjob/`.
- README KO/EN의 스킬 개수: 3a 기준 27개(오케스트레이션 5, 분석·실행·운영 19, 부하 테스트 3) → **29개(오케스트레이션 6, 분석·실행·운영 20, 부하 테스트 3)**. 설치 절의 목록에 `generate-dbjob-tests`·`run-dbjob-tests`를 넣고, 라우팅·사전 준비 문구에 dbjob 파이프라인을 넣는다(G-I4).
- `plugin.json` 1.5.0, keywords `jobrunr`, `db-scheduler`.
- `skills/generate-dbjob-tests/SKILL.md`와 `docs/`의 개발 문서(이 spec §4.4를 옮긴 절)에 "어댑터 추가 가이드"를 싣는다.
- `tests/e2e/dbjob/README.md`.

## 12. 한계 (이번 릴리스)

- 런타임 지원 조합은 Boot 3 + JobRunr 9.x + db-scheduler 16.x + MySQL 8(검증), MariaDB(구문 selftest)다. 그 밖의 버전은 어댑터가 추가되기 전에는 정적 탐지만 한다.
- JobRunr recurring은 테스트별 스키마가 가능할 때만 지원한다(R1). PostgreSQL에서는 생성하지 않는다.
- JobRunr `enqueue`/`schedule` 잡은 진입점이 아니다. 완료 대기 헬퍼만 있다.
- `json` 인코딩은 직렬화기의 `ObjectMapper` 사용자 설정(명명 전략, 타입 정보)을 해석하지 않는다.
- `java_builtin`은 JDK 타입만 지원한다. SUT 고유 클래스는 주입(그레이박스)으로만 테스트한다. 주입은 Boot 로더 레이아웃 + Jackson이 classpath에 있을 때만 가능하다.
- 주차할 수 없는 동거 잡(`recurringWithPersistentSchedule`, 동적 id)은 막지 못한다. 대상 테이블과 겹치면 공유 상관 모드를 쓰지 않는다.
- 하드코딩 db-scheduler `FixedDelay`는 기동 즉시 실행된다. 대상이면서 지연이 관측 창 이하면 생성하지 않는다. 비대상이면서 대상 테이블을 쓰면 대상을 생성하지 않는다.
- 하드코딩 짧은 one-time 재시도는 첫 실패 관측 전에 재시도가 돌았을 수 있다(요청 수 `≥ 1`로만 단언).
- 주입 경로에서 대상 테이블과 겹치지 않는 비대상 `FixedDelay`는 기동 직후 러너의 주차보다 먼저 1회 실행될 수 있다(잔여 경쟁, 단언 영향 없음 — C-I11).
- 정적 판정을 통과한 대상이라도 테스트 시각이 우연히 대상·동거 잡의 예정 시각과 겹치면 런타임 가드가 즉시 실패시킨다. 환경적 실패이므로 다른 시각에 재실행한다.
- 멀티 노드 경쟁, heartbeat 회수, 우선순위 순서는 검증하지 않는다.
- 정적 동거 판정의 연속 발화 최소 간격(`cron_min_gap`)은 고정 기준 시각에서 계산하므로, zone이 있는 cron의 일광 절약 시간(DST) 전환으로 생기는 간격 변화(건너뛰거나 겹치는 시각)를 반영하지 않는다.
- DB 규칙은 헬퍼 메서드 안 호출을 추적하지 않는다.
- 설정 해석은 `application*`, 프로필, `--prop`까지다. 환경 변수·Config Server 값은 `--prop`으로 지정해야 한다.

## 13. 구현 추적표

모든 항목은 미구현(계획)이다. 순서는 plan이 정한다. 단 #1(추출)은 3b 기능보다 먼저 별도 커밋으로 한다.

| # | 항목 | 컴포넌트 | 선행(의존) | 검증 |
|---|---|---|---|---|
| 0 | `entry_point.py` kind `db_job`, `dbjob_file_stem`, `load_batch_map` 분기 | common_lib | — | selftest |
| 1 | `shared_sut.py` 추출 + `run-listener-tests` import 전환(누수 접미사 매개변수화 포함) | common_lib, run-listener-tests | — (**3b 기능 커밋보다 먼저 별도 커밋**) | 3a selftest 불변, 하네스 리스너 10, E2E-D17 |
| 2 | fixture `springboot-dbjob` + 정적 전용 소스 + `dbjob-valid` 발췌 + 하네스 10케이스(red) | tests | 0 | run_tests |
| 3 | E2E 스켈레톤 D1~D17(red) | tests/e2e/dbjob | 2 | — |
| 4 | `dbjob_adapters/`(base·capabilities·jobrunr_v9·dbscheduler_v16·registry·DDL 렌더) + 계약 selftest + 가짜 어댑터 2종 + 격리 lint | common_lib | 0 | selftest |
| 5 | `inspect-batch --dbjob`(`detect_dbjob.py`, `dbjob_judge.py`, `--dbjob-isolation`, `--adapter`) | inspect-batch | 4 | selftest + 하네스 |
| 6 | `prepare-test-env` dbjob 섹션·서비스 2개·DDL·PostgreSQL URL·`INFRA_DDL_MARKERS` | prepare-test-env, common_lib | 4 | selftest + 하네스 |
| 7 | `plan-tests`/`dependency-map`/`derive-test-data`/`scan-test-assets` kind 분기 | 각 스킬 | 0, 5 | selftest + 하네스 |
| 8 | `check-test-code --profile dbjob` DB1~DB7 | check-test-code | 5 | selftest + validate-fixtures |
| 9 | 템플릿 `DbJobEnv`·`DbJobAdapter`+2구현·`JavaSerial`·`InvokeLauncher` `Spec` 매개변수화·`parseInvoke` 접두·`BbtgOverrideConfig` `block-only`·`DbJobInvokeRunner` + SQL parity | generate-dbjob-tests, generate-scheduled-tests | 4 | selftest(dry-run, 가짜 어댑터, 2차 argv 불변) |
| 10 | `run-dbjob-tests`(게이트·주차·프로브·누수·SIGINT·build-override·PostgreSQL 분기) | run-dbjob-tests | 1, 4, 5, 9 | selftest(가짜 docker, 가짜 어댑터) |
| 11 | 지시서 SKILL.md(어댑터 추가 가이드 포함) + 라우팅 + `generate-tests` 헬퍼 안내 | generate-dbjob-tests, commands | 5, 9, 10 | E2E-D16 |
| 12 | 고정 산출물 + Docker E2E D1~D15 + `examples/dbjob/` | — | 2~11 | E2E |
| 13 | README/plugin 1.5.0/CI + 최종 회귀 + 매트릭스 100% | docs | 12 | E2E-D16·D17 |

## 14. 리스크와 대응

| 리스크 | 영향 | 대응 |
|---|---|---|
| JobRunr 컬럼만 바꾼 nudge가 `jobAsJson`과 어긋나 무시되거나 낙관적 잠금 실패 | DB 경로 전체 실패 | `version` 불변 규칙. 프로브 ④가 사용자 SUT에서 1회 실측하고, 실패 시 exit 3 + `nudge_failed`로 fail-closed. E2E-D3·D10 |
| `FailedState` 문자열 형태가 다름 | 첫 실패 미검출 → 실패 케이스 타임아웃 | 마커는 어댑터 값. E2E-D3이 `@Job(retries=2)`로 실측. 틀리면 어댑터만 고친다 |
| 주차 전 비대상 발화(기동~주차 구간) | 업무 DB 오염 → 간헐 실패 | 외부화는 프로퍼티로 기동 전 차단. 하드코딩은 정적(테이블 겹침 → unsupported) + 런타임 cron 가드. E2E-D3이 비대상 테이블 0행 단언 |
| JobRunr 마스터 선출 지연 | SCHEDULED 행 생성이 늦어 인스턴스 시한 초과 | 시한 = allowance + 2 × poll + 10초, 진단 메시지에 servers 행 수 |
| 테스트별 SUT 기동 비용 | E2E 25분 초과 | 병렬도 4, 프로브 allowance 산식, 케이스 묶음. 첫 측정 후 1회 개정 |
| `shared_sut` 추출이 3a 동작을 바꿈 | 3a 회귀 | 추출을 먼저 별도 커밋, 같은 이름 재-import, 3a selftest·하네스·E2E 부분집합(D17) |
| 어댑터 밖으로 버전 값이 새어 나감 | 다음 버전 지원 시 판정기·실행기 수정 | 격리 lint + 가짜 어댑터 수용 테스트(§4.5)를 selftest에 상시 포함 |
| Python·Java SQL 템플릿 불일치 | 게이트와 테스트가 다른 행을 봄 | `dbjob_sql_parity` selftest |
| 세 실행기의 `override.jar` 덮어쓰기 | 3a 폴백·2차 주입 기동 실패 | 3b `--build-override`가 3a 소스까지 포함, `commands/run.md`에 "dbjob 빌드를 마지막에" 명시 |
| db-scheduler `priority` 컬럼이 NOT NULL인 사용자 DDL | INSERT 실패 | 어댑터 `insertOneTime`은 `priority` 생략이 기본. 프로브 ②가 컬럼 nullability를 읽어 NOT NULL이면 `priority` 포함 템플릿 변형을 선택한다(어댑터 내부 분기) |

## 15. 3-벤더 리뷰 반영 내역

### 1라운드 (초안, 2026-10-19) — Claude Sonnet(`design-doc-reviewer`), GPT(kiro gpt-5.6-terra), Gemini 슬롯(agy 타임아웃 → kiro glm-5 폴백)

| 지적 | 판정 | 반영 / 근거 |
|---|---|---|
| Sonnet C-I1 (critical) = GPT G-I1 — `BbtgOverrideConfig`가 `target=none`에서도 `BBTG_INVOKE … OK`를 찍고 `parseInvoke`가 첫 줄을 읽어 거짓 판정 | 반영 | `bbtg.invoke.mode=block-only`(기본 불변)로 출력 소유자를 `DbJobInvokeRunner` 하나로, 파서는 `dbscheduler:` 접두만 수용, 두 줄 stdout selftest(§2.3) |
| Sonnet C-I2 — `InvokeLauncher.buildCommand`가 서비스·sources·target·exit을 하드코딩 | 반영 | `Spec` 매개변수화, 기존 시그니처 위임, 2차 argv 바이트 불변 selftest(§3.3) |
| Sonnet C-I3 — db-scheduler nudge 대상의 재실행 가드 부재 | 반영 | 정적 `min_gap_s ≤ W` → `target_reexec`, 런타임 다음 발화 가드, 완료 뒤 `parkTarget` 재주차(§2.5) |
| Sonnet C-I4 — 정적·런타임 가드 불일치(JobRunr interval은 경고만) | 반영 | 하드코딩 interval·cron 최소 간격 ≤ W → `unsupported`. 런타임 가드는 우연한 근접 발화 전용, "환경적" 메시지(§2.5) |
| Sonnet C-I5 — kind 리터럴 분기로는 버전 지침을 지킬 수 없음 | 반영 | `capabilities(kind)`·`trigger_steps` 계약, 판정표를 능력값으로 재작성, 약속 범위 축소(같은 모양 변화만), 의미론이 다른 `fake_v2`, kind 리터럴 lint(§3.1·§4.1·§4.2·§4.4·§4.5) |
| Sonnet C-I6 — 프로브가 batch-map을 필요로 하는데 Pre-Step 순서가 역전 | 반영 | 잠정 `--dbjob` → 프로브 → 재판정 확정, batch-map 없는 프로브 exit 3(§2.7·§7) |
| Sonnet C-I7 — 빈 keep 목록 `NOT IN ()`, 이미 주차된 행 재집계 | 반영 | 빈 목록이면 절 생략, `<> far_future`로 집계, 연속 2회 0, parity 케이스(§2.5) |
| Sonnet C-I8 — MySQL `TIMESTAMP` 컬럼은 2099 불가 | 반영 | 프로브 ②가 `DATA_TYPE` 실측 → `far_future` 2037-12-31 또는 미지원 형 `unsupported`(§2.5·§2.7) |
| Sonnet C-I9 — one-time INSERT의 `consecutive_failures` NULL | 반영 | 0 명시, priority 생략 유지, 프로브 nullability 확인(§2.1·§2.7) |
| Sonnet C-I10 — §8 예제가 없는 `WireMockStubs.register(tid, path)` API 사용 | 반영 | 실제 `register(String)` + 리소스 로드·`${TID}` 치환, 발췌를 `dbjob-valid`로 두고 E2E-D1·하네스가 컴파일(§8) |
| Sonnet C-I11 — 주입 경로에 기동 전 가드·동거 충돌 규칙 누락 | 반영 | `invoke`에도 cron 가드, 겹치는 `FixedDelay`는 주입도 `coexisting_conflict`, 비중첩 잔여 경쟁 문서화(§2.3·§12) |
| GPT G-I2 — PostgreSQL `serialized`의 구체 동작 부재 | 반영 | §3.2 방언 매트릭스(run 스키마 없음, URL·TZ, DDL 확인, psql 실행기, 권한·누수), §6.7 compose URL |
| GPT G-I3 — `injection.supported` 정의와 `JacksonMissing` 런타임 오류 모순 | 반영 | 정의 = 로더 ∧ override 기동 ∧ JSON 바인딩(프로브 ⑤ 실측), `JacksonMissing`은 방어 코드(§2.3·§2.7) |
| GPT G-I4 — 비기본 테이블 이름에서 고정 DDL 파일이 틀림 | 반영 | 어댑터 `ddl()`이 `meta`로 렌더링, 식별자 검증 실패 시 fail-closed(§4.1) |
| GPT G-I5 — `dbj` 공유 스키마가 기존 누수 필터(tid 형식)에 안 잡힘 | 반영 | `leak_scan_base(st, shared_suffixes)` 정확 일치 합집합, 다른 run-id 배제 유지, 발견·크래시 회수 selftest(§6.5·§6.10) |
| glm-5 L-I7 — lint가 경고로 끝날 수 있음 | 반영 | `run_selftests.py` 일반 케이스, 실패 = red(§4.5) |
| glm-5 L-I8 — 상태 리터럴의 출처 불명확 | 반영 | 템플릿 리터럴은 `meta.states` 등에서 렌더링된다는 예시(§2.1) |
| glm-5 L-I10 — 추적표에 의존 관계 없음 | 반영 | §13에 선행(의존) 열 |
| glm-5 L-I6 — `shared_sut` 추출을 별도 선행 작업으로 | 부분 반영 | 별도 문서는 만들지 않고 §13 #1을 "3b 기능 커밋보다 먼저 별도 커밋" 선행 의존으로 명시 |
| glm-5 L-I1·I3·I4·I5·I9 — 참조 파일(`dbjob_adapters/`, `shared_sut.py`, 템플릿, fixture 등)이 저장소에 없음 | 기각 | 이 spec이 정의하는 계획 산출물이다. §13 추적표가 이미 "미구현(계획)"으로 표시한다 |
| glm-5 L-I2 | 기각 | 리뷰어가 스스로 철회했다 |

### 2라운드 (요구사항명세 리뷰와 함께, 2026-10-19) — Claude Sonnet(C), GPT(kiro gpt-5.6-terra, G), glm-5 체인 실패 → Claude Sonnet 폴백(F). 전 건 수용

| 지적 | spec 변경 |
|---|---|
| C-I2 — 사유 접두 집합이 닫혀 있지 않음 | §6.2 닫힌 목록에 `schedule_disabled:`, `unsupported_time_type:` 추가, `injection_unavailable:` 하위 사유, §2.2·§2.5 문구 |
| C-I3 — 빈 수와 jar 클래스 수 혼동 | §2.3에 빈 4개 이름과 `jar tf` 클래스 목록을 분리 |
| C-I4 — 주차 루프 모호 | §2.5 의사코드, SQL 오류 = 0 아님, 예시 park 5회 |
| C-I5 — 가짜 어댑터 능력값 불명 | §4.5 능력표와 위치 |
| C-I6 — 잠정 판정에서 `java_custom` 처리 | §2.7 `injection_unavailable: unprobed` 후 재판정 |
| C-I7 / G-I2 — parity 비교 형식 | §4.1 정규 JSON Lines 형식, 어댑터별 키 집합, 음성 selftest |
| C-I8 / F-I15 — JobRunr 시한 산식 | §2.1 `meta.poll_seconds` 사용 |
| C-I9 / F-I2 — heartbeat 판정 비결정적 | §10.3 D3에 원래 `scheduledAt` 양성 비교 |
| C-I10 / F-I12 — `--all`·회귀 정의 | §10.3 `--all` = D1~D16, `--regression` = D17, 1·2·3a `--all`이 정본 PR 게이트 |
| C-I11 — JDK 없는 SKIP | §6.5 JDK 17 전제, SKIP ≠ green |
| C-I12 — 추출 검증 방법 | §6.10 동일성 import 검사 + 커밋 순서 스크립트 |
| G-I1 — nullable 멤버 | §4.1 `inject_runner: str \| None` |
| G-I3 — 주차 경쟁 | §2.5 4. `nonTargetActivity` 사후 검사, §4.2 계약 |
| G-I4 — README 스킬 수 | §11 29/6/20/3 |
| G-I5 / F-I9 — 누수 점검 범위 | §10.3 세션 RUN_ID 집합 한정 |
| F-I1 — 하드코딩 발화 시각과 E2E 겹침 | §10.3 시각 회피 규칙 |
| F-I3 — D4·D5 단언 | §10.3 양성 단언, 결정적 구간 중첩 |
| F-I4 — 예산·중복 실행 | §10.3 케이스별 예산, D2a/D2b 분리, 상한 2400초 |
| F-I5 — 종료 코드 우선순위 | §6.5 130 > 3·1 > 4, 사망 0→1 |
| F-I6 — 프로브·빌드 실패 경로 | §2.7 ①②③⑤ exit 3·정리·130, §6.5 javac 실패 |
| F-I7 — 오류 경로 누락 | §9 표 행 추가(일반 시한, picked 고착, 키 중복, 바인딩, 손상 파일, 알 수 없는 id, 사후 검사), §6.2 id 종료 코드 |
| F-I8 — SIGINT 동기화 | §10.3 D12 `BBTG_E2E_MARK ready` 마커, D13 try/finally |
| F-I10 — DB 규칙 판정 | §6.6 한 줄 알고리즘, DB7 대상 열거, batch-map 없음 exit 2, 음성 케이스 |
| F-I11 — 회귀 기준선 | 요구사항명세 부록 C(3a HEAD `9401c69` 실측 기준)와 REQ-403 |
| F-I13 — PostgreSQL 런타임 미검증 | §10.3 명시 |
| F-I14 — 뮤테이션은 정보용 | §10.3 D2b |

### 3라운드 (plan 리뷰 동기화, 2026-10-19)

plan 3-벤더 리뷰(GPT·glm-5·Claude Sonnet)가 spec 내용을 바꾼 항목만 적는다.

| 지적 | spec 변경 |
|---|---|
| C5 — 완료 열거 이름이 어댑터 상태 값과 겹침 | §4.2 `PENDING\|DONE_OK\|DONE_ERR\|GONE` |
| G4 — 즉시 실행 여부는 스케줄에 따라 다름 | §4.1 `startup_fires_immediately(schedule)`·`trigger_steps(kind, schedule)` 메서드 행, §4.2 Java 메서드 |
| C6 — psql 인자 형태 | §3.2 `-tA`·`-c` 분리 |
| C8(파생) — PostgreSQL 시각 형 | §2.5 `timestamp with/without time zone`은 기본 `far_future` |

### 4라운드 (SDD 사전 점검 동기화, 2026-10-19)

| 판정 | spec 변경 |
|---|---|
| #12 | §4.1 `sql_templates(meta, keep)`·키 목록, §4.2 `sqlTemplates` 맵·`Sql(text, List<Param>)` |
| #13 | §4.2 `hints()` |
| #14 | §6.1 `trigger.schedule.effective` |
| #18 | §2.7 ⑤ `injection_loader_ok`·`injection_override_ok` |
| #23 | §2.3 빈 이름(예상값, 구현 전 실측 고정) |
| #26 | §2.3 `BbtgOverrideConfig` 근거 서술(target 미지정 → InvalidTarget) |

### 5라운드 (Task 7 리뷰 역전파, 2026-10-20)

| 판정 | spec 변경 |
|---|---|
| 쓰기 불가 데이터 강제 거부 | §3.1 강제 플래그 — `java_custom`에 `shared_correlated`·`serialized` 강제 exit 2 (REQ-319f) |
| `--external-calls`·`--parallel-override` 소유 | §7 D1~D3 — `--dbjob`에도 병합·보존 (REQ-405) |
| 공유 SUT 스케줄 합성 | §2.6 `shared_schedule_overrides[]` 구조화 기록 + 합성 규칙, §3.2 ②, §6.1 예시 (REQ-323f) |

### 6라운드 (Task 9 리뷰 역전파, 2026-10-20)

| 판정 | spec 변경 |
|---|---|
| I-1 JobRunr 사후 검사 | §2.5 ④ — `jobrunr_v9.nonTargetActivity`를 개수에서 행 목록 `(id, recurringJobId, state)`로 바꿔 스냅샷 비교 단일 경로(주차 전 끝난 행은 위반 아님) (REQ-404b·c) |
| I-2 주입 러너 이름 | §2.3 — `DbJobEnv`는 러너 클래스를 어댑터 `hints().inject_runner`(Python `inject_runner`와 같은 값)에서 얻고 없으면 `주입 러너 미지정` |
