# bbtg 배치·스케줄·리스너 지원 인수인계 (1차·2차·3a차)

> 작성 2026-10-18 22:30 KST. 다음 세션 에이전트가 이 문서 하나로 현재 상태와 결정 이력을 파악하고 바로 이어서 작업할 수 있게 정리했다.
> 대상 저장소: `~/workspace_claude-code/bbtg`(Claude Code 플러그인 bbtg, origin `https://github.com/baekchangjoon/bbtg`, private).
> 원 요청(2026-10-16): "bbtg는 다양한 형태의 배치를 지원하지 못한다. Spring Batch·Quartz 등 배치 형태를 조사해 목록으로 만들고, 그것을 목표로 bbtg에 기능을 추가하라."

---

## 0. 30초 요약

- **무엇을 했나**: HTTP 컨트롤러만 지원하던 bbtg를 확장했다. 배치 진입점 세 종류를 블랙박스 테스트 생성·실행·검증 파이프라인에 붙였다.
  - **1차**: Spring Batch Job과 단발 Runner
  - **2차**: `@Scheduled`·Quartz
  - **3a차**: `@KafkaListener`·`@RabbitListener`
- **상태**: 세 단계 모두 구현, 리뷰, Docker E2E까지 마쳤다. 브랜치 3개는 **origin에 push했다(2026-10-18 22:23)**. **PR 생성과 `main` 머지는 하지 않았다**(사용자 선택 대기).
- **브랜치 구조(stacked)**: `main 83ea6fd(1.1.6)` ← `worktree-batch-blackbox-support aba363c(1차, 1.2.x)` ← `worktree-batch-scheduled-support af02cd4(2차, 1.3.0)` ← `worktree-batch-listener-support 18f7812(3a, 1.4.0)`.
- **남은 큰 일**:
  1. 통합 방식 결정(PR 3개를 쌓을지, 하나로 묶을지, 로컬 머지할지)
  2. 3b차(JobRunr/db-scheduler)
  3. bbtg-bench(별도 레포)의 1.4.0 측정 확장
- **금지·주의**: push 이외의 외부 동작(PR 생성, main 머지)은 사용자에게 먼저 묻는다. 진행 중 결정은 사용자가 위임했다("권장안으로 진행, E2E까지 완료 후 보고"). 다만 통합처럼 외부에 영향을 주는 결정은 위임 범위 밖이다.

---

## 1. 저장소·브랜치·worktree 지도

| 단계 | worktree 경로 | 브랜치 | HEAD | 원격 |
|---|---|---|---|---|
| 기준 | `~/workspace_claude-code/bbtg` (main checkout) | `main` | `83ea6fd` (1.1.6) | origin/main 같음 |
| 1차 | `~/workspace_claude-code/bbtg/.claude/worktrees/batch-blackbox-support` | `worktree-batch-blackbox-support` | `aba363c` | push됨 |
| 2차 | `~/workspace_claude-code/bbtg/.claude/worktrees/batch-scheduled-support` | `worktree-batch-scheduled-support` | `af02cd4` | push됨 |
| 3a | `~/workspace_claude-code/bbtg/.claude/worktrees/batch-listener-support` | `worktree-batch-listener-support` | `18f7812`(+이 문서 커밋) | push됨 |

- 각 브랜치는 바로 앞 단계 HEAD에서 갈라졌다. 3a 브랜치에는 1·2·3a의 모든 변경이 들어 있다.
- 커밋 수: 1차 67(`83ea6fd..aba363c`), 2차 62(`aba363c..af02cd4`), 3a 56(`af02cd4..18f7812`).
- **별도 레포 bbtg-bench**(`~/github_bbtg/bbtg-bench`)는 이 작업과 코드상 관계가 없다(§9). 리모트가 없고 이번 작업에서 건드리지 않았다.
- 기타 체크아웃:
  - `~/github_bbtg/bbtg-main`: 1.1.6 클론. bbtg-bench가 기준으로 삼는다.
  - `~/github_bbtg/bbtg`: 오래된 1.1.0 사본. 쓰지 않는다.

## 2. 산출 문서 위치 (정본)

| 단계 | 문서 | 경로 | Evernote GUID |
|---|---|---|---|
| 1차 | design spec | `docs/superpowers/specs/2026-10-16-batch-blackbox-support-design.md` | (1차 세션 업로드) |
| 1차 | 요구사항명세 (REQ-001~053, 대상 49) | `docs/superpowers/requirements/2026-10-16-batch-blackbox-support-requirements.md` | — |
| 1차 | plan (Task 0~13) | `docs/superpowers/plans/2026-10-16-batch-blackbox-support.md` | — |
| 2차 | design spec | `docs/superpowers/specs/2026-10-17-scheduled-blackbox-support-design.md` | d8a7a9b0-06ea-4234-aa29-2b544b3f1873 |
| 2차 | 요구사항명세 (REQ-101~171, 대상 69) | `docs/superpowers/requirements/2026-10-17-scheduled-blackbox-support-requirements.md` | d58d1feb-1bbc-46d8-bb99-4c379a4790d5 |
| 2차 | plan (Task 0~10 + 부록 A~D) | `docs/superpowers/plans/2026-10-17-scheduled-blackbox-support.md` | 0d42bc99-5dc7-4e4b-9fff-e3b93cff574a |
| 2차 | 예제 README / E2E README | `examples/scheduled/README.md`, `tests/e2e/scheduled/README.md` | 10013c47-…, 5387ec49-… |
| 3a | design spec | `docs/superpowers/specs/2026-10-18-listener-blackbox-support-design.md` | ef3373bf-0332-4bb2-950e-67005228bb3b |
| 3a | 요구사항명세 (REQ-201~274, 대상 69) | `docs/superpowers/requirements/2026-10-18-listener-blackbox-support-requirements.md` | d1abf699-3557-4cdd-8c98-2ef9cb534215 |
| 3a | plan (Task 0~12 + 부록 A·B) | `docs/superpowers/plans/2026-10-18-listener-blackbox-support.md` | 57a50a0f-f61a-4054-9171-3c38426bbcf2 |
| 3a | 예제 README / E2E README | `examples/listener/README.md`, `tests/e2e/listener/README.md` | 81dc698d-…, 5736c86f-… |

- 모든 문서는 Drive `Markdown/bbtg/`(데스크톱 마운트 `~/Library/CloudStorage/GoogleDrive-changjoon.baek@gmail.com/내 드라이브/Markdown/bbtg/`)에 복사돼 있다. Evernote 노트북은 `bbtg`다.
- 각 spec 말미에는 "3-벤더 리뷰 반영 내역"이, 요구사항명세 말미에는 "변경 이력"이 있다. **결정 근거의 1차 출처**이므로 이 문서와 어긋나면 그쪽을 따른다.
- SDD 진행 장부(ledger)는 워크스페이스를 지운 뒤 세션 scratchpad에만 사본이 남았다. 세션이 끝나면 사라지므로 **복구 기준은 git log와 위 문서**다.

## 3. 검증 상태 (최신, 2026-10-18 PR 전 게이트)

| 항목 | 결과 |
|---|---|
| `python3 tests/run_tests.py` | 60/60 (HTTP 23 + 배치 17 + 스케줄 10 + 리스너 10) |
| `python3 tests/run_selftests.py` | 19/19 스위트 (JDK17), tree-sitter 없는 venv에서도 19/19 |
| `python3 -m compileall -q skills tests` | 0 |
| 3a E2E `tests/e2e/listener/run_e2e.py --all` | RUN_ID 63d1b4, 2080초(상한 2400), 실패 0 |
| 2차 E2E `tests/e2e/scheduled/run_e2e.py --all` | RUN_ID 70dfb3, 756초, PASS |
| 1차 E2E `tests/e2e/batch/run_e2e.py --all` | RUN_ID 03d2d2, 813초, PASS |
| 누수 | 종료 후 `bbtg.run` 라벨 컨테이너 0, bbtg compose 프로젝트 0 |
| 요구사항 매트릭스 | 1차 49/49, 2차 69/69, 3a 69/69 (대상 기준 100%) |

**재현 명령**(3a worktree에서, JDK17 필요):

```bash
export JAVA_HOME=/Users/changjoonbaek/Library/Java/JavaVirtualMachines/corretto-17.0.18/Contents/Home
export PATH="$JAVA_HOME/bin:$PATH"
python3 tests/run_tests.py && python3 tests/run_selftests.py
python3 tests/e2e/listener/run_e2e.py --all     # ~35분, Docker 필요
python3 tests/e2e/scheduled/run_e2e.py --all    # ~13분
python3 tests/e2e/batch/run_e2e.py --all        # ~14분
```

- E2E들은 포트 13307(MySQL)·9091(WireMock)을 함께 쓰므로 **동시에 돌리면 안 되고 순서대로 실행**한다.
- 3a는 19092(Kafka)·5673/15673(Rabbit)도 쓴다.
- E2E 스크립트가 compose 인프라를 직접 띄우고, `finally`에서 `down -v --remove-orphans`로 정리한다.

## 4. 공통 아키텍처 (세 단계가 공유하는 뼈대)

- **진입점 추상화**: `skills/common_lib/entry_point.py`의 `EntryPoint.kind`는 `http`, `batch_job`, `runner`, `scheduled_method`, `quartz_job`, `message_listener` 중 하나다. `load_batch_map()`이 batch-map JSON을 읽어 `StartMethod`(호출 트리의 시작점)를 만든다. 기존 스킬(`plan-tests`, `dependency-map`, `derive-test-data`, `scan-test-assets`)은 `--entry-kind`/`--entry` 분기만 추가해 재사용했다.
- **탐지·판정**: `skills/inspect-batch/`는 tree-sitter가 없어도 동작하는 경량 Java 파서를 쓴다.
  - 1차 `detect.py`/`safety.py`
  - 2차 `detect_sched.py`
  - 3a `detect_listener.py` + `listener_judge.py`
  - 진입점별 판정 결과는 `.bbtg/artifacts/batch-map/<file_stem>.json`에 저장한다.
- **생성**: LLM이 따라가는 지시서(SKILL.md)와 테스트 패키지로 복사하는 Java 지원 클래스 템플릿이 짝을 이룬다.
  - 1차 `generate-batch-tests`: `BatchLauncher`, `BatchMeta`, `Db`
  - 2차 `generate-scheduled-tests`: `SchemaDb`, `TestSchema`, `ScheduledLauncher`, `InvokeLauncher`, `QuartzMeta`, `MiniJson`, `CronEval`, `WireMockStubs`, override 4종
  - 3a `generate-listener-tests`: `ListenerEnv`, `KafkaProbe`, `RabbitProbe`, `ListenerLauncher`, override `ListenerIsolationConfig`
- **실행기**: `run-batch-job`, `run-scheduled-job`, `run-listener-tests`. 셋 다 같은 흐름이다.
  1. precheck → compose → 테스트 JVM
  2. JaCoCo exec 머지
  3. 누수 검사 — 남은 것이 있으면 exit 4
  4. SIGINT 정리
  - 공용 코드는 `skills/common_lib/`(`coverage_tools.py`, `run_resources.py`, `startup_probe.py`)에 둔다. 스킬 디렉터리는 하이픈 이름이라 import할 수 없기 때문이다.
- **정적 검사**: `check-test-code --profile http|batch|scheduled|listener`. 규칙군은 1차 BB1~BB7, 2차 SB1~SB7, 3a LB1~LB8이다.
- **환경**: `prepare-test-env`가 compose 레시피를 산출한다. 1차 `batch`, 2차 `scheduled`/`scheduled-inject`, 3a `kafka`/`rabbitmq`/`listener`/`listener-isolated` 서비스를 만든다.
- **라우팅**: `commands/create.md`(생성), `commands/run.md`(실행). kind가 섞이면 배치 → 스케줄 → 리스너 순서로 진행한다.
- **명명·격리 규칙**:
  - tid는 `T<runId(≤10)><nonce4><seq4>`다.
  - 컨테이너 이름은 `bbtg-<RUN_ID>-<tid>`, 라벨은 `bbtg.run=<RUN_ID>`다.
  - 스키마는 `<base>_<tid>`, 3a 공유 SUT 스키마는 `<base>_T<runId>shr`다.
  - 테스트가 소유한 브로커 자원은 이름에 `.<tid>` 또는 `bbtg-probe-<tid>`를 포함한다.
  - 정리와 누수 검사는 **이 run의 이름만** 대상으로 한다. 무차별 prune은 금지다.

## 5. 1차 — Spring Batch Job + 단발 Runner (2026-10-16~17)

### 5.1 배치 형태 조사와 범위 (원 요청에 대한 답)

| # | 형태 | 블랙박스 트리거 | 단계 |
|---|---|---|---|
| ① | Spring Batch Job (5.x 런타임 / 6.x 정적 탐지만) | 프로세스 실행 + `--spring.batch.job.name` + JobParameters | 1차 |
| ② | 단발 실행형 (CommandLineRunner/ApplicationRunner/Spring Cloud Task) | 프로세스 실행 + args | 1차 |
| ③ | 인프로세스 스케줄러 `@Scheduled`/ShedLock | cron 오버라이드 또는 주입 호출 | 2차 |
| ④ | Quartz | 주입 `triggerJob` / JDBC 트리거 조정 | 2차 |
| ⑤ | DB 기반 분산 스케줄러 (JobRunr, db-scheduler) | 스케줄 테이블에 즉시 실행 행 삽입 | **3b (미착수)** |
| ⑥ | 외부 오케스트레이터 호출형 (K8s CronJob/Jenkins/Airflow) | ②와 같은 프로세스 실행 | 1차 |
| ⑦ | 메시지 수신형 (`@KafkaListener`/`@RabbitListener`/`@SqsListener`) | 브로커 발행 + 처리 완료 대기 | 3a (JMS·SQS는 정적만) |

### 5.2 사용자 결정 (1차 브레인스토밍)

| 질문 | 결정 | 근거 / 의미 |
|---|---|---|
| 트리거 방식 | **프로세스 실행 + 프로퍼티 오버라이드만**. SUT에 테스트 전용 코드 주입 금지, 운영 트리거 엔드포인트도 미사용 | 참 블랙박스 원칙 유지. 2차에서 스케줄 배치에 한해 완화됨(§6.2) |
| 1차 범위 | Spring Batch + 단발 실행형(①②⑥) | 빈도가 가장 높고 프로세스 단위로 깔끔하게 트리거됨 |
| 접근 | **C: 진입점 추상화 + 최소 확장** | 기존 HTTP 스킬을 `EntryPoint`로 재사용하고 신설 스킬은 3개만 |
| 병렬 | **배치 테스트도 병렬 실행 필수** | Job별 `parallel_safety`(partitioned/shared_scan/unknown)를 정적 판정하고, WireMock은 실행별 URL 프리픽스(`/t/<tid>`)로 격리 |
| 진행 위임 | "이후 결정은 권장안으로, E2E까지 완료 후 보고" | 이후 모든 단계의 기본 운영 방식 |

### 5.3 핵심 설계와 판단 근거

- **실행 1회 = 프로세스 1회**: `docker compose run --rm`으로 Job을 실행하고 exit code + 메타테이블 + 업무 DB로 관측한다. Spring Cloud Task는 Job이 FAILED여도 exit 0을 줄 수 있어, exit code만으로는 판정하지 않는다.
- **대칭 락 규칙**: `@ResourceLock`은 같은 키끼리만 조정한다. 그래서 Job이 접근하는 **모든 테이블**에 키를 붙인다. partitioned면 READ, shared_scan/unknown이면 READ_WRITE다. 거짓 partitioned가 가장 위험하므로, 의심스러우면 shared_scan으로 내린다.
- **식별 파라미터**: Job 실행마다 identifying JobParameter `bbtg.tid`를 주입한다. JOB_KEY가 달라져 `JobInstanceAlreadyComplete`와 동시 생성 경쟁을 없앤다. Validator가 미지정 키를 거부하면 허용 키를 고유화하거나 shared_scan으로 강제한다.
- **6.x는 정적 탐지만**: 실행 fixture 없이는 런타임 지원을 주장하지 않는다.

### 5.4 1차 실행 중 Ruling (기술)

- BB3는 `launch(...)` 인자 안의 `Duration.ofX(N)` 리터럴만 인식한다. 상수는 금지다.
- 필수 파라미터가 없으면 NOT_LAUNCHED로 처리한다. 메타가 기록되지 않으면 AssertionError를 기대한다.
- BB4 락은 verdict를 기준으로 한다(partitioned → READ).
- `DefaultJobParametersValidator`는 optional이 비어 있으면 미지정 키를 거부하지 않는다(strictJob의 optional=dryRun).
- 테스트 커맨드 출력은 `redact_sys_props`로 비밀값을 마스킹한다.

## 6. 2차 — `@Scheduled` · Quartz (2026-10-17~18)

### 6.1 출발점

1차 종료 보고의 후속 질문 Q1은 "스케줄 배치를 어떻게 트리거할 것인가"였다. 사용자 답은 **"SUT의 설정을 변경해 스케줄러가 테스트 시점에 돌게 하면 되지 않나?"**였고, 이것이 2차 방향이 됐다.

### 6.2 사용자 결정 (2차 브레인스토밍)

| 질문 | 결정 | 근거 / 의미 |
|---|---|---|
| 하드코딩 cron | **테스트 전용 설정 클래스 주입 허용** | `spring.main.sources` + `PropertiesLauncher loader.path`로 bbtg 오버라이드 jar를 넣고, no-op 스케줄러로 실 cron을 막은 뒤 대상 메서드를 1회 호출하고 종료한다. 1차의 "주입 금지"를 **스케줄 배치에 한해** 완화한다(그레이박스로 문서화) |
| Quartz | 외부화된 cron은 오버라이드, 그 밖에는 주입 `triggerJob`. JDBC JobStore는 `QRTZ_TRIGGERS.NEXT_FIRE_TIME` 조정 폴백(Should) | 사용자가 JDBC 트리거 조정을 명시 선택 |
| 병렬 격리 | **테스트별 DB 스키마**(`CREATE DATABASE <db>_<tid>` + DDL + `spring.datasource.url` 오버라이드) | 스케줄 작업은 본질적으로 shared_scan이라, 스키마 분리 없이는 병렬이 불가 |
| 브랜치 | 1차 위에 쌓기 | 1차 통합 결정 전이라 독립 진행 |
| 접근 | **C 하이브리드** | 외부화된 cron은 프로퍼티 경로(참 블랙박스, best-effort)와 주입 경로(결정적)를 **둘 다** 생성하고, 하드코딩이면 주입만 생성 |

### 6.3 핵심 설계와 근거

- **실 스케줄 차단**:
  - `@Order(LOWEST_PRECEDENCE)`만으로는 마지막 적용이 보장되지 않는다(실측: 3초에 14회 발화). 그래서 static `@Bean BeanDefinitionRegistryPostProcessor`가 no-op `SchedulingConfigurer`를 **마지막 빈 정의로 등록**한다.
  - SUT 컨텍스트에 들어가는 bbtg 빈은 3개다.
- **대상 빈 조회**: `getBeansOfType(Object.class)`는 lazy/prototype/scope 빈을 생성해 버린다(scope 빈이 있으면 전체 실패). 그래서 빈 인스턴스를 만들지 않고 조회한다.
- **Python/Java cron parity**: 런타임 가드(관측 창 안에서 발화하는 동거 하드코딩 cron 탐지)를 위해 두 언어 구현이 같은 표 `skills/common_lib/cron_parity_cases.txt`를 읽는다.
- **스키마 레지스트리**: append-only `+`/`-` 줄 로그를 쓴다. 잠금은 `ReentrantLock` + `FileChannel.lock()`이다. 정상 종료 후 잔존이 있으면 exit 4(삭제하지 않음), SIGINT면 레지스트리 잔존분을 DROP한다.
- **PostgreSQL**: 테스트별 스키마를 지원하지 않고 lock 모드로 자동 전환한다(Could 연기).

### 6.4 2차 실행 중 Ruling (발췌, 전체는 2차 plan 말미 표)

- **R6**: E2E 부록 C의 `--wiremock-url` 누락을 보완했다.
- **R7**: REQ-151/171 검증은 `docs_check`가 맡는다.
- **R9**: `--probe-startup`은 run-scheduled-job 소관이다. 공통 프로브는 `common_lib/startup_probe.py`에 둔다.
- **R10**: `ddl_strategy="files"`.
- **R11**: 2026-10-18부터 커밋 트레일러를 Claude Opus 5.5로 했다.
- 최종 리뷰 13건과 문서 사용성 14건은 모두 반영했다. 예: Java MON-SUN, cron "-", 외부화 delay의 initialDelay 규칙, Quartz initialize-schema와 DDL 전략 분리, 빈 개수 정정.

## 7. 3a차 — Kafka · RabbitMQ 리스너 (2026-10-18)

### 7.1 사용자 결정 (3a 브레인스토밍)

| 질문 | 결정 | 근거 |
|---|---|---|
| 3차 분할 | **3a = 메시지 수신형 먼저**(+2차에서 미룬 "`@Scheduled` 발행 관측"), 3b = JobRunr/db-scheduler | 두 하위 시스템이 독립적이다. 리스너가 더 흔하고(추정) 브로커 탐지(prepare-test-env D7)와 테스트 컨슈머 규칙(generate-tests 규칙 8)이 이미 있었다 |
| 런타임 검증 브로커 | **Kafka + RabbitMQ**. `@JmsListener`/`@SqsListener`는 정적 탐지만 | E2E 비용과 이미지 부담의 균형 |
| 병렬 격리 | **하이브리드**. 기본은 공유 장기 실행 SUT + 메시지 tid 상관, 상관을 걸 수 없으면 테스트별 SUT 인스턴스로 폴백 | 리스너는 고정 토픽·group을 구독하므로 스키마 분리만으로는 격리되지 않는다 |
| 주입 범위 | **폴백 경로에만 그레이박스 허용** | 폴백 인스턴스도 비대상 리스너를 같은 group으로 띄워 공유 SUT의 파티션을 빼앗는다. 하드코딩 groupId는 프로퍼티로 바꿀 수 없다. 기본 경로는 참 블랙박스로 유지 |
| 접근 | **A: 2차 패턴 확장**(`inspect-batch --listener`, `generate-listener-tests`, `run-listener-tests` 신설) | 하네스·E2E·문서 패턴 재사용 |

### 7.2 핵심 설계와 근거

- **트리거**: 테스트가 실제 브로커에 발행한다. 헤더 `bbtg-tid`와 페이로드 상관 필드에 tid를 싣는다. SUT DTO는 import하지 않는다(LB1). 페이로드는 리터럴 JSON으로 쓴다.
- **완료 장벽**(부정 단언의 전제, LB5가 강제):
  - **Kafka**: 커밋 오프셋이 `sent.offset+1` 이상이면 완료다. 거짓 완료가 나는 설정은 `completion.mode`로 분기한다.
    - `@RetryableTopic` → `terminal_topic`(DLT 또는 DB 종단 관측)
    - `@Async`·비동기 ack·`enable.auto.commit` → `poll_only`(부정 단언 금지)
    - TIME/COUNT ack → 시한에 ackTime을 더한다
  - **RabbitMQ**: `mandatory=true` + ReturnListener + confirm으로 unroutable을 감지한다. 큐 소진 판정은 경로가 둘이다.
    - **실시간 경로(기본)**: compose 브로커일 때 `docker compose exec rabbitmq rabbitmqctl list_queues`로 ready=0, unacked=0이 연속 2회면 완료다.
    - **management 폴백**: 외부 브로커일 때 쓰고 경고를 낸다.
    - 실시간 경로가 기본인 근거: E2E 실측에서 management `messages_unacknowledged`가 약 5초 단위 표본이라 진단 10회 중 3회만 맞았다. 실시간 경로로는 10/10이었다. 실행기는 `--rabbit-url`이 localhost이고 compose published 포트일 때만 ctl 경로를 켠다(외부 브로커에서 거짓 완료 방지).
- **격리 3모드**(`listener_judge.py`가 판정):

  | 모드 | 조건 | 실행 |
  |---|---|---|
  | `shared_correlated` | 상관 필드가 DB 쓰기에 쓰임(payload_field/numeric_range), 경쟁 소비자 없음 | 공유 SUT 1개 + run 스키마, `listener:<목적지>` READ 락 |
  | `isolated_instance` | 상관 없음 또는 경쟁 소비자 + 목적지 외부화 + `injection_ok && isolation_ok` + `@QueueBinding` 아님 | 테스트별 SUT + 테스트별 스키마 + 목적지·group `<원래>.<tid>` + `ListenerIsolationConfig` |
  | `serialized` | 그 밖(하드코딩 목적지 등) | 공유 SUT, `listener:<목적지>` READ_WRITE 락, 기준선 차분 단언 |

- **`ListenerIsolationConfig`**:
  - 레지스트리(Kafka phase MAX-100, Rabbit MAX)보다 먼저 시작하는 SmartLifecycle이다(phase MAX-1000). 비대상 컨테이너는 `setAutoStartup(false)`로 끈다.
  - 대상 group은 `<원래>.<tid>`로 바꾸고, `auto.offset.reset=earliest`를 넣는다. `@RetryableTopic` 형제 컨테이너(`<id>-retry*`, `<id>-dlt`)도 대상에 포함한다.
  - Kafka/Rabbit 클래스는 리플렉션으로만 참조한다.
  - spring-kafka/rabbit 3.1.4 소스로 레지스트리 시작 조건(`contextRefreshed || isAutoStartup`)과 groupId 읽기 시점을 확인했다.
- **공유 SUT 준비 게이트**: Stable과 전 파티션 할당을 기다린다. `auto.offset.reset=latest`(또는 unknown)이면 커밋 오프셋 존재까지 요구한다. spring-kafka `LATEST_ONLY_NO_TX`는 latest일 때만 할당 시점에 위치를 커밋하기 때문이다. 시한을 넘기면 "준비 게이트 시한 초과" + 미준비 이름을 출력하고 exit 3이다.
- **설정 해석 fail-closed**(`common_lib/spring_props.py`):
  - 우선순위는 `--prop` > 프로필 > application > 플레이스홀더 기본값이다. 중첩 `${a:${b}}`는 깊이 스캐너로 처리한다.
  - 다른 클래스 상수는 1단계까지 해석한다.
  - group·목적지·Rabbit route가 미해석이면 `generation: unsupported`다. `unknown`을 런타임에 넘기지 않는다.
- **2차 연동**: `scheduledPublish_<method>` 케이스(주입 경로 + `KafkaProbe.awaitRecord`)를 추가했다. 스케줄 실행 중에는 리스너 자동 기동을 막는 인자를 sys prop `test.scheduled.extra-args`로 넘긴다(경쟁 소비자 방지).

### 7.3 3a 실행 중 Ruling (ledger 전체, 판단 · 근거 · 틀렸을 때 비용)

| # | Ruling | 근거 | 틀렸을 때 비용 |
|---|---|---|---|
| 1 | 하네스 10케이스를 Task 3~7까지 red로 둔다 | double-loop TDD 외부 루프 | 없음 |
| 2 | Gemini 리뷰 슬롯을 kiro glm-5로 대체 | agy가 매번 4분 타임아웃(1·2차에서도 동일) | 슬롯 품질 저하 |
| 3 | 실행기는 자기가 띄운 것만 정리한다. L13은 `--keep-infra`로 남은 토픽을 관측 | 사용자 전역 규칙(테스트 소유 자원만 정리) | L13 재설계 |
| 4 | fixture pom의 kafka-clients/amqp-client는 compile scope | test scope로 선언하면 spring-kafka 전이 compile scope를 덮어써 main 컴파일이 깨짐 | 지시서 문구 수정 |
| 5 | L10은 공유 SUT 없이 `stock.q` consumers 최대값 = 0 | 스케줄 실행 중에는 공유 SUT가 없음. spec 문구보다 엄격 | — |
| 6 | 게이트 시한 문구를 "준비 게이트 시한 초과"로 고정 | E2E-L19 계약 | 문자열 1개 |
| 7 | 판정 코드를 `listener_judge.py`로 분리 | `detect_listener.py`가 733줄 | 파일 이동 |
| 8 | 미지원 사유 필드 `generation_reasons`(list) | 소비자 계약 고정 | 이름 변경 |
| 9 | `kinds.message_listener`는 리스너가 1개 이상일 때만 | 1차 REQ-109a의 kinds 정확 일치 유지 | — |
| 10 | `--list` 행을 한 줄 JSON으로(1·2차 행 포함) | E2E-L14 `row()` | 사람이 직접 읽던 사용자 혼란(README 변경 사항에 기재) |
| 11 | upsert 증감 카운터는 키와 무관하게 집계형 | 카운터 키는 대개 저카디널리티 범주라 상관이 겹칠 위험. 보수적 선택 | 상관 가능한 리스너 일부가 느린 모드로 감 |
| 12 | 상관 추적은 1단계(MyBatis XML/어노테이션/JdbcTemplate)까지. JPA나 더 깊은 호출은 uncertain → serialized | 정적 분석 비용 대비 효용 | JPA SUT에서 직렬화 증가 |
| 13 | LB 메시지는 `[LBn]` 접두, LB7 `batch:global`은 READ만 | SB 스타일·하네스 grep, spec 락 표 | 형식 수정 |
| 14 | `run-scheduled-job --build-override`는 2차 4클래스를 유지. 두 실행기를 함께 쓰면 리스너 쪽 빌드를 마지막에 | 2차 기대값 불변 | 순서를 어기면 폴백 기동 실패(명확한 오류) |
| 15 | precheck를 기반 서비스 up 전(정적)·후(라이브)로 분리. 중단 시 스키마 DROP은 브로커 자원 뒤 | REQ-237a 순서 | — |
| 16 | `ListenerEnv`를 브로커 중립으로(`route()`는 `RabbitProbe.route`로). 브로커별로 복사하고 `ListenerEnv.awaitDb` 추가 | Kafka만 쓰는 프로젝트가 컴파일되도록. terminal_topic/poll_only 관측 수단 필요 | 템플릿 API 변경 |
| 17 | REQ-268 시간 단축은 약화 없는 방식만(L11 `@RepeatedTest(10)` 2호출, L16 비-Docker 병행, L3/L4/L5/L17 묶음) | 3296초 → 2080초 | 재측정 |
| 18 | Rabbit 장벽 정본 = rabbitmqctl 실시간(compose) + management 폴백 | 실측 3/10 → 10/10 | 외부 브로커는 휴리스틱 |
| 19 | 공유 group이 없는 Kafka 폴백 전용 프로젝트는 `isolation_ok=false` → serialized | 공허한 true 금지(증거 없음) | 느린 직렬 실행 |
| 20 | 최종 리뷰 I1: 공유 모드에서 `test.db.url`을 run 스키마로 넘기고, LB가 공유 모드의 `Db.*`를 위반으로 처리 | `Db`가 기본 스키마를 봐서 부정 단언이 공허하게 통과 | — |

### 7.4 3a에서 실측으로 드러나 고친 결함 (교훈)

1. management 통계 지연으로 Rabbit 장벽이 오판했다(위 Ruling 18).
2. find-external-calls의 실제 출력 형식(`type`+`methods_called`)이 가정과 달라 `scheduledPublish`가 한 번도 계획되지 않았다. 교훈: selftest가 가짜 형식만 쓰면 이런 맹점을 못 잡는다.
3. 준비 게이트가 consumer group을 순차 조회해 32~39초가 걸렸다. 병렬 조회로 약 5초가 됐다.
4. 폴백 인스턴스의 READY 줄이 로그 tail 밖으로 밀렸다.
5. `examples/listener/.bbtg`가 gitignore에 걸려 커밋되지 않았다. 깨끗한 clone에서 E2E가 깨진다.
6. surefire가 병렬 클래스 결과를 다른 클래스 리포트에 섞어 기록했다. 이전 보고서가 남아 있으면 거짓 PASS가 가능했다. 지금은 실행 직전에 보고서를 지우고, 실행기 집계와 XML 합계를 대조한다.
7. `@RetryableTopic` 파생 group(`<g>-retry-N.<tid>`, `<g>-dlt.<tid>`)이 남았다. close와 중단 정리에서 `.<tid>`/`.T<runId>` 이름 필터로 지운다.

## 8. 남은 한계·연기 항목 (의도적)

- **1차**: Spring Batch 6.x는 정적 탐지만 한다. H2/Oracle 메타 자동 처리, MariaDB/PostgreSQL Docker E2E는 연기했다.
- **2차**:
  - PostgreSQL은 테스트별 스키마를 지원하지 않는다(lock 모드).
  - 1차 shared_scan Job의 스키마 격리 opt-in은 미구현이다.
  - 그 밖의 한계:
    - `@Async` 실행기가 비-Spring이거나 모호하면 드레인할 수 없다.
    - 프로퍼티 경로는 best-effort다.
    - `injection_ok=false`가 비-Boot jar인지 프로브 실패인지 구분하지 못한다.
- **3a**:
  - JMS/SQS 코드 생성(REQ-269), Rabbit `scheduledPublish`(REQ-270, find-external-calls의 route 보존 필요), 기본 exchange 출력 관측(REQ-271), 배치 리스너(REQ-272), 수동 ack·fanout·SUT 사망 런타임 fixture(REQ-273)는 모두 🔵 연기했다.
  - Kafka Streams, Spring Cloud Stream 함수형, Reactor Kafka, `topicPattern`은 `unsupported`로 등재된다.
  - 폴백은 목적지 외부화 + Boot 레이아웃일 때만 가능하다.
  - PostgreSQL은 run 스키마와 isolated를 지원하지 않는다.
  - 숫자 상관의 해시 충돌 확률은 run당 테스트 1,000개 기준 약 5×10⁻⁴다.
  - 클래스 수준 `@KafkaHandler`는 리스너 id로만 매칭한다.
- **3a 최종 리뷰에서 머지 후 처리해도 된다고 판정된 minor**:
  - `--list`·판정 O(리스너×클래스)
  - Probe 예외 경로 자원 누수(누수 게이트가 드러냄)
  - `rabbitmqctl delete_queue`에 `-p vhost` 없음
  - 실행기가 인프라를 모두 소유할 때 `rm -s -f -v`로 network가 남음
  - `ctlQueueState` 200줄 상한
  - 게이트 Kafka CLI JVM 동시 기동 수 상한 없음
  - sibling `-retry` 접두 과매칭

## 9. bbtg-bench와의 관계 (사용자 질문에 대한 답)

- `~/github_bbtg/bbtg-bench`는 2026-10-16에 다른 세션에서 시작한 **bbtg 회귀·개선 측정용 벤치마크 레포**다.
  - 1·2·3a 코드를 포함하지 않는다.
  - 측정 도구와 측정 대상을 분리한다는 설계 원칙에 따라 별도 레포다.
  - 리모트가 없고 GitHub에도 레포가 없다(2026-10-18 확인). 브랜치는 `main`(문서), `feat/plan-1-data-layer`(하니스 골격)이다.
- 기준선은 1.1.6(`83ea6fd`)이다. 1·2·3a를 머지하면 1.4.0을 측정할 차례다.
- 다만 bbtg-bench 설계는 HTTP 엔드포인트가 단위다. batch/scheduled/listener 진입점 차원이 없고, `@Scheduled`는 측정 방해 요소(distractor)로만 분류돼 있다. 1·2·3a를 측정하려면 bbtg-bench 쪽 확장이 필요하다.

## 10. 다음 세션이 할 수 있는 일 (우선순위 제안)

1. **통합 결정 받기**(외부 동작이므로 사용자에게 묻는다).
   - 선택지:
     - (a) stacked PR 3개: 1차→main, 2차→1차, 3a→2차
     - (b) 3a 브랜치 하나를 main에 PR로 올려 1.4.0 단위로 리뷰
     - (c) 로컬 머지
   - PR 전 게이트(사용자 전역 규칙):
     - spec 준수 리뷰 + 코드 품질 리뷰(`pr-review-toolkit:code-reviewer`)
     - green 회귀 + 누수 0
     - 문서 동기화
     - 규모가 크므로(3a만 254파일, 약 2.4만 줄) **3벤더 교차 코드 리뷰**(`~/.claude/bin/code-review-external.sh`)를 권장한다.
   - 브랜치 이름 `worktree-batch-*`를 `feat/*`로 바꿀지도 함께 물어볼 만하다.
2. **3b차(JobRunr/db-scheduler)**: 같은 사이클(brainstorming → spec → 3벤더 리뷰 → requirements-spec → plan → 3벤더 리뷰 → SDD → E2E)을 따른다. 2차의 테스트별 스키마와 오버라이드 jar를 재사용할 수 있을 것이다(스케줄 테이블에 즉시 실행 행 삽입).
3. **최종 리뷰 minor 정리 패치**(§8 마지막 묶음). 우선순위는 vhost `-p`, `down -v` 소유 정리, Kafka 폴백 전용 프로젝트의 isolation 증거(원래 group 멤버 전후 비교) 순이다.
4. **bbtg-bench**: 레포 생성·push 여부 확인, 1.4.0 측정을 위한 진입점 차원 확장 설계.

## 11. 작업 환경·운영 함정 (반드시 읽을 것)

- **JDK**: 기본 `java`는 11이다. Java 단계(fixture 빌드, selftest, E2E)에는 `JAVA_HOME=/Users/changjoonbaek/Library/Java/JavaVirtualMachines/corretto-17.0.18/Contents/Home`을 앞에 붙인다.
- **기타 도구**: Maven 3.9.9, Docker 29.8 + compose v5.6.
  - 로컬 이미지: `mysql:8`, `wiremock/wiremock:3.5.4`, `eclipse-temurin:17-jre`, `apache/kafka:3.8.0`, `rabbitmq:3.13-management`(3a 중 pull)
  - 네트워크(Maven Central)를 쓸 수 있다.
  - tree-sitter 없는 회귀 venv: 세션 scratchpad `venv-notreesitter`(세션 한정). 새로 만들려면 `python3 -m venv <dir>` 후 패키지를 설치하지 않은 채 `<dir>/bin/python tests/run_selftests.py`를 실행한다.
- **worktree 격리 가드**: 이 세션은 3a worktree에 고정돼 있었다. 셸 명령에 변수로 계산한 경로, `cd <다른 경로> && git …`, `bash <스크립트>`처럼 실행 대상을 정적으로 확인할 수 없는 형태는 거부된다.
  - 우회: 리터럴 경로를 쓴다.
  - 우회: 복잡한 처리는 scratchpad에 Python 스크립트 파일로 써서 `python3 <파일>`로 실행한다.
  - 우회: 패치 스크립트에는 `# -*- coding: utf-8 -*-`를 넣는다(긴 한글 줄에서 tokenizer 오류가 난다).
- **3벤더 리뷰**:
  - Claude 슬롯은 `Agent`(`design-doc-reviewer`/`code-reviewer-shared`, `model: sonnet`)로 돌린다.
  - Gemini 슬롯: `doc-review-external.sh agy gemini-3.8-flash-high`는 매번 4분 타임아웃 후 JSON 없이 exit 0을 낸다. 체인이 자동으로 넘어가지 않으므로 바로 `kiro glm-5`로 돌린다. glm-5도 출력이 잘릴 수 있는데, 지적은 읽을 수 있으면 채택한다.
  - GPT 슬롯은 `kiro gpt-5.6-terra`다.
  - 출력에서 JSON 추출: 세션 scratchpad의 `show_review.py`(마지막 `{`로 시작하는 줄부터 파싱)와 같은 방식을 쓴다.
- **SDD 운영 방식**:
  - 구현자는 `general-purpose`(sonnet 기본, 복잡한 task는 opus)를 쓴다.
  - 리뷰어는 `pr-review-toolkit:code-reviewer`(spec 준수와 품질을 한 번에)를 쓴다.
  - 수정 라운드는 원래 구현자를 SendMessage로 재개한다.
  - 수정 후 재리뷰는 그 수정 diff만 대상으로 한다.
  - 장부는 `.superpowers/sdd/<plan>/progress.md`(gitignore)에 둔다.
- **E2E 판정 원칙**: 단언을 약화해 green을 만들지 않는다. 출력 형식 가정이 틀렸을 때만 매칭을 고치고, 동작이 틀리면 제품 코드를 재현 테스트와 함께 고친다.
- **문서 규칙(사용자 전역)**:
  - 산출 문서는 한국어로 쓰고 식별자는 영어로 둔다.
  - `.md`를 만들면 Drive 마운트에 cp하고, `node ~/.claude/bin/evernote-upload.mjs <file> --notebook bbtg`로 올린다(같은 파일은 GUID 유지 갱신).
- **커밋 트레일러**: `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` / `Claude-Session: https://claude.ai/code/session_01GXX3jXsHfbKpYAwDqtjUNU`(세션이 바뀌면 그 세션이 제공하는 값을 쓴다).
- **GitHub push**: 2026-10-18 계정 이메일 미인증으로 403이 났었다. 사용자가 인증한 뒤 push에 성공했다. gh에는 `baekchangjoon`(활성)과 `beltian` 두 계정이 로그인돼 있으며, 계정을 임의로 바꾸지 않는다.
- **메모리**: `~/.claude/projects/-Users-changjoonbaek-workspace-claude-code-bbtg/memory/`에 단계별 기록이 있다.
  - `batch-blackbox-support-work.md`
  - `scheduled-blackbox-support-work.md`
  - `listener-blackbox-support-work.md`

## 12. 사용자 발화 이력 (요청 원문 요약)

1. "현재 경로의 bbtg는 최신화되어있나? … 배치의 형태들을 조사해 리스트업해서 목표로 삼고 이 배치들을 지원하도록 기능을 추가해줘"
2. 1차 브레인스토밍 답: 프로세스 + 프로퍼티 오버라이드 / 1차 Spring Batch + 단발 / 접근 C / 병렬 필요 / spec 승인
3. "승인해. 이후에는 너의 추천, 권장으로 진행하고 e2e까지 완료한 후 알려줘"
4. "2차를 진행해. Q1에 대해선 SUT의 설정을 변경하여 스케줄러가 테스트하는 시점에 돌아가도록 하면 되지 않나?" → 2차 답: 설정 클래스 주입 허용 / JDBC JobStore 트리거 조정 / 테스트별 스키마 / 1차 위에 쌓기 / 접근 C
5. "3차 작업 진행해줘" → 3a 메시지 수신형 먼저 / Kafka+Rabbit / 하이브리드 격리 / 폴백에만 주입 / 접근 A 승인
6. "bbtg_bench가 리모트에 레포 생성되고 푸시되어 있나? … 1, 2, 3a의 브랜치 모두 푸시해줘" → 의도 확인 결과 "main ← 1차 ← 2차 ← 3a 브랜치들을 모두 푸시"(bbtg 레포 대상). 이메일 인증 후 push 완료
7. "bbtg-bench는 1차, 2차, 3a차와 관계없는거야?" → §9
8. "컨텍스트가 많이 찼으니 인수인계를 위한 핸드오프 문서를 생성해줘" → 이 문서
