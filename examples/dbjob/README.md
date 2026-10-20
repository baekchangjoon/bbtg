# bbtg DB 저장 잡 예제 — dbjob-app (JobRunr 9 + db-scheduler 16 + MySQL)

이 디렉토리는 bbtg DB 저장 잡 파이프라인(`generate-dbjob-tests` → `run-dbjob-tests`)을
`tests/springboot-dbjob` 샘플 프로젝트에 실제로 실행해 얻은 고정 산출물이다. 실행일: 2026-10-20.
`tests/e2e/dbjob/run_e2e.py` 가 이 산출물을 샘플 프로젝트 복사본(스크래치 git 저장소)에 겹쳐 놓고
정적 검증·기동 프로브·테스트별 인스턴스·공유 SUT·주입 폴백·직렬 실행·가드·누수·중단 정리를 검사한다.

> 이 산출물은 "고정 산출물이 설계 계약을 만족한다"를 보여 준다. D4(코드 생성)는 LLM 단계라
> "LLM 이 항상 이렇게 생성한다"를 보장하지는 않는다.

> 산출물 속 로컬 절대경로는 `tools/sanitize_examples.py` 로 `${WORK_DIR}` 등으로 바꿔 두었다.

> 단계 라벨: Pre-Step=환경 구성(compose·Dockerfile·오버라이드 jar·기동 프로브), D0=진입점 재판정(`inspect-batch --dbjob`),
> D1=기존 자산·스택, D2=테스트 계획(`plan-tests`), D3=의존성·외부 호출·테스트 데이터, D4=코드 생성(LLM 단계),
> D5=정적 검증(`check-test-code --profile dbjob`), D6=실행·커버리지·뮤테이션.

## 재현하기

가장 쉬운 방법은 E2E 스크립트다. 저장소 루트에서 실행한다 (Docker, JDK 17, Maven 필요):

```bash
python3 tests/e2e/dbjob/run_e2e.py --case E2E-D3 --keep      # 출력의 "workspace: <경로>" 가 작업 디렉토리
python3 tests/e2e/dbjob/run_e2e.py --all                     # 전체 (아래 "E2E 결과" 의 소요 시간 참고)
```

손으로 재현하려면 `tests/springboot-dbjob` **와** 이 디렉토리의 `docker/`·`src/test/`·`.bbtg/` 를 함께 복사해야 한다.
D4 는 CLI 가 아니므로 아래 "실행한 명령" 만으로는 테스트 클래스·compose·Dockerfile 이 만들어지지 않는다:

```bash
# 저장소 루트에서
WORK=$(mktemp -d)/dbjob-app
mkdir -p "$WORK" && cp -R tests/springboot-dbjob/. "$WORK"/
rm -rf "$WORK"/target "$WORK"/.bbtg "$WORK"/.bbtg-fixture
cp -R examples/dbjob/docker examples/dbjob/src examples/dbjob/.bbtg "$WORK"/   # src/ 는 src/test 만 들어 있다
cd "$WORK" && git init -q && git add -A && git commit -q -m init
```

처음부터 새 프로젝트에 적용하는 흐름은 `skills/generate-dbjob-tests/SKILL.md` 를 따른다.

## 샘플 프로젝트

- 위치: `tests/springboot-dbjob` (Maven, Spring Boot 3.5.16, Java 17, `jobrunr-spring-boot-3-starter` 9.0.1, `db-scheduler-spring-boot-starter` 16.12.0, MyBatis, MySQL 8, 외부 파트너 API는 WireMock)
- `inspect-batch --list`: `db_job` 9 (JobRunr 4, db-scheduler 5)

| 진입점 | 형태 | 격리 모드 / 트리거 | 생성 클래스 |
|---|---|---|---|
| `jobrunr:settle-daily` | `@Recurring(cron="${app.jobs.settle-cron}")` | `isolated_instance` / `nudge` | `JobrunrSettleDailyDbJobBlackBoxTest` |
| `jobrunr:weekly-report` | `@Recurring(cron="0 3 * * MON")` + `@Job(retries=2)`, 파트너 HTTP | `isolated_instance` / `nudge` | `JobrunrWeeklyReportDbJobBlackBoxTest` |
| `jobrunr:chain-kickoff` | `@Recurring(interval="PT6H")`, 후속 잡 enqueue | `isolated_instance` / `nudge` | `JobrunrChainKickoffDbJobBlackBoxTest` |
| `jobrunr:heartbeat` | `@Recurring(interval="PT30S")` | `unsupported` (`target_reexec:` — 30초 ≤ 관측 창 640초) | 없음(사유만 보고) |
| `dbscheduler:purge-expired` | `Schedules.daily(04:00)` | `isolated_instance` / `nudge` | `DbschedulerPurgeExpiredDbJobBlackBoxTest` |
| `dbscheduler:partner-sync` | `Schedules.parseSchedule("${app.dbs.sync-schedule}")`, 파트너 HTTP | `isolated_instance` / `startup` | `DbschedulerPartnerSyncDbJobBlackBoxTest` |
| `dbscheduler:notify-user` | `Tasks.oneTime(…, String.class)` | `shared_correlated` / `insert` (`java_builtin`, json 프로필이면 `json`) | `DbschedulerNotifyUserDbJobBlackBoxTest` |
| `dbscheduler:send-mail` | `Tasks.oneTime(…, MailRequest.class)`, 파트너 HTTP | `isolated_instance` / `inject` (`java_custom`); json 프로필이면 `shared_correlated` / `insert` (`json`) | `DbschedulerSendMailDbJobBlackBoxTest`(주입) + json 프로필 판정용 `DbschedulerSendMailJsonDbJobBlackBoxTest` |
| `dbscheduler:rebuild-cache` | `Tasks.oneTime("rebuild-cache")`(void), 집계 UPDATE | `serialized`(강제) / `insert` | `DbschedulerRebuildCacheDbJobBlackBoxTest` + 기본 판정(`isolated_instance`)용 `DbschedulerRebuildCacheIsolatedDbJobBlackBoxTest` |

- `rebuild-cache` 의 기본 판정은 `isolated_instance` 다(상관 없음 + 스키마 격리 가능). 고정 batch-map 은 `inspect-batch --dbjob-isolation serialized` 로 강제한 판정이다.
  batch-map 은 진입점당 isolation 이 하나이므로 집계 정확값 테스트는 별도 클래스로 나누고, 실행기 호출도 나눈다(E2E-D8).
- `send-mail` 은 기본 프로필에서 데이터가 SUT 고유 클래스라 테스트가 행을 만들 수 없다. 주입 경로는 SUT 컨텍스트에 bbtg 빈 4개(2차 3개 + `DbJobInvokeRunner`)를 넣는 그레이박스다.
  json 프로필(`inspect-batch --spring-profile json`)에서는 `encoding=json`, `shared_correlated` 로 판정되므로 그 판정의 계획(`test-plan/dbscheduler-send-mail-json.md`)을
  `DbschedulerSendMailJsonDbJobBlackBoxTest` 로 따로 생성했다(MailRequest 필드 이름 그대로의 JSON 리터럴로 one-time 행 INSERT). 이 클래스는 json 판정 +
  공유 SUT `--prop spring.profiles.active=json` 실행에서만 의미가 있다(E2E-D6). 기본 판정에서 돌리면 `DbJobEnv.data` 가 `java_custom` 을 거부한다.

## 디렉토리 구성

| 경로 | 내용 |
|------|------|
| `.bbtg/references/` | `init-schema.sql` |
| `.bbtg/artifacts/` | batch-map(db_job 9 + index), dependency-map, test-plan, find-external-calls, test-assets, dev-stack, test-env(`dbjob-app.json`, `dbjob-startup.json`) |
| `docker/` | `Dockerfile`(eclipse-temurin:17-jre + fat jar), `docker-compose.yml`, `init-db/00-init-schema.sql`, `init-db/04-dbscheduler-mysql.sql`, `bbtg-override/override.jar` + `src/` |
| `src/test/java/com/example/dbjob/blackbox/` | 테스트 10클래스, 지원 클래스 템플릿 13종(첫 줄 package 만 치환), 진단 다리 `DiagnosticSupport` |
| `src/test/java/com/example/dbjob/blackbox/diagnostic/` | 진단 4클래스(E2E 전용, DB1~DB7 검증 대상 아님) |
| `src/test/resources/sql/` | 진입점마다 setup(+ noTarget 변형)·teardown |
| `src/test/resources/wiremock/` | 파트너 스텁 7종(`/t/${TID}/report`·`/sync`·`/mail`, 200 / 503 / 500) |
| `src/test/resources/junit-platform.properties` | 병렬 설정(클래스·메서드 concurrent, fixed 4) |

`docker-compose.yml` 은 `recipes.compose_dbjob` 에 `dbjob`·`dbjob-isolated` 의 `APP_PARTNER_BASE_URL: "http://wiremock:8080"` 를 더한 것이다.
`PartnerClient` 가 행 id 의 tid 부분으로 `/t/{tid}/…` 를 부르므로 스텁이 테스트별로 나뉜다.
`find-external-calls` 는 `PartnerClient` 생성자의 `@Value("${app.partner.base-url}")` 를 URL 프로퍼티로 잡지 못한다. 그래서 그 산출물에 `url_properties: ["app.partner.base-url"]`
를 보정한 입력(`find-external-calls/*.url-corrected.json`)으로 `inspect-batch --dbjob … --external-calls` 를 다시 판정해 weekly-report·partner-sync·send-mail 의
`external_isolation.mode` 를 `url_prefix` 로 확정했다(락 없음, 스텁은 `/t/${TID}/…`). partner-sync 의 외부 케이스 이름은 이 판정에서 `_partner` 가 된다.
**후속 과제**: `find-external-calls` 가 생성자 주입 `@Value` 의 URL 프로퍼티를 탐지하도록 고친다(이번 범위 밖).

## 사전 요구사항

| 항목 | 내용 |
|---|---|
| Docker | Docker Engine + compose v2. 이미지 `mysql:8`, `wiremock/wiremock:3.5.4`, `eclipse-temurin:17-jre` |
| JDK 17 | `JAVA_HOME` 을 JDK 17 로 지정한다 (`mvn`·`java`·`javac` 사용) |
| Python | 3.9 이상, `pip install -r requirements.txt` |
| 포트 | `13307`(MySQL), `9091`(WireMock) 이 비어 있어야 한다 |

## 실행한 명령

`$CLAUDE_PLUGIN_ROOT` 는 bbtg 플러그인 루트다. Maven 과 실행기는 `JAVA_HOME` 을 JDK 17 로 잡은 셸에서 실행했다.

```bash
# 사전 확인 + Pre-Step
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --list           # db_job 9
mkdir -p .bbtg/references .bbtg/artifacts && cp db/init-schema.sql .bbtg/references/
python3 "$CLAUDE_PLUGIN_ROOT"/skills/prepare-test-env/cli.py --path . --write-ddl docker/init-db   # 04-dbscheduler-mysql.sql
python3 -c 'import json,sys; sys.stdout.write(json.load(open(sys.argv[1]))["recipes"]["compose_dbjob"])' \
  .bbtg/artifacts/test-env/dbjob-app.json > docker/docker-compose.yml               # + APP_PARTNER_BASE_URL (위 설명)
cp db/init-schema.sql docker/init-db/00-init-schema.sql
#   docker/Dockerfile 은 1·2·3a 와 같은 형식 (jar 이름만 dbjob-app-1.0.0-SNAPSHOT.jar)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --dbjob jobrunr:settle-daily      # … 9개 모두(잠정 판정)
mvn -q -DskipTests package
python3 "$CLAUDE_PLUGIN_ROOT"/skills/run-dbjob-tests/cli.py --project-dir . --docker-compose docker/docker-compose.yml --project-name bbtg-gen-dbjob \
  --db-url "jdbc:mysql://localhost:13307/dbjobdb?connectionTimeZone=UTC" --db-user dbjob_user --db-password dbjob_pass \
  --db-admin-user root --db-admin-password root_pass --build-override
python3 "$CLAUDE_PLUGIN_ROOT"/skills/run-dbjob-tests/cli.py … --probe-startup                       # 같은 인자 → dbjob-startup.json
#   src/test/resources/junit-platform.properties 는 fixture 에 이미 있어 그대로 둔다

# D0 (프로브 뒤 재판정) — 9개 모두, rebuild-cache 만 serialized 강제
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --dbjob dbscheduler:notify-user
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --dbjob dbscheduler:rebuild-cache --dbjob-isolation serialized

# D1 / D3 / D2 — 진입점마다 (예: weekly-report)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/scan-test-assets/cli.py --path . --entry "dbjob jobrunr:weekly-report"
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-stack/cli.py --path .
python3 "$CLAUDE_PLUGIN_ROOT"/skills/dependency-map/cli.py --entry-kind dbjob --batch-map .bbtg/artifacts/batch-map/jobrunr-weekly-report.json
python3 "$CLAUDE_PLUGIN_ROOT"/skills/find-external-calls/cli.py --file src/main/java/com/example/dbjob/jobs/ReportJobs.java --src-root src/main/java --include-di-analysis
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --dbjob jobrunr:weekly-report \
  --external-calls .bbtg/artifacts/find-external-calls/ReportJobs.json
python3 "$CLAUDE_PLUGIN_ROOT"/skills/derive-test-data/cli.py --entry "dbjob jobrunr:weekly-report" \
  --dependency-map .bbtg/artifacts/dependency-map/jobrunr-weekly-report.md
python3 "$CLAUDE_PLUGIN_ROOT"/skills/plan-tests/cli.py --entry-kind dbjob --batch-map .bbtg/artifacts/batch-map/jobrunr-weekly-report.json
#   db-scheduler 빈(lambda) 진입점은 find-external-calls 가 lambda 안을 따라가지 않아 호출 서비스 파일(MailService·PartnerClient)에 실행했다

# D5 — 클래스마다
python3 "$CLAUDE_PLUGIN_ROOT"/skills/check-test-code/cli.py --profile dbjob \
  --batch-map .bbtg/artifacts/batch-map/jobrunr-weekly-report.json \
  --java-file src/test/java/com/example/dbjob/blackbox/JobrunrWeeklyReportDbJobBlackBoxTest.java \
  --wiremock-dir src/test/resources/wiremock --sql-dir src/test/resources/sql --internal-package com.example.dbjob

# D6 — 실행 (E2E-D3 와 같은 호출)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/run-dbjob-tests/cli.py --project-dir . --docker-compose docker/docker-compose.yml --project-name bbtg-gen-dbjob \
  --test-classes JobrunrSettleDailyDbJobBlackBoxTest,JobrunrWeeklyReportDbJobBlackBoxTest,JobrunrChainKickoffDbJobBlackBoxTest \
  --base-package com.example.dbjob --db-url "jdbc:mysql://localhost:13307/dbjobdb?connectionTimeZone=UTC" --db-user dbjob_user --db-password dbjob_pass \
  --db-admin-user root --db-admin-password root_pass --wiremock-url http://localhost:9091
```

## 테스트 구성

모든 클래스: `@Execution(CONCURRENT)`, `@ResourceLock("batch:global", READ)`. 메서드마다 `tid = BatchLauncher.nextTid()`.
메서드 이름은 `plan-tests` 계획 이름(`<케이스>_<pascal_name 첫 글자 소문자>`)을 그대로 쓴다.

| 클래스 | 케이스 | 단언 |
|---|---|---|
| `JobrunrSettleDaily…` | success, noTarget | 정산 3건·요청 DONE, 대상 0건이면 변경 0. 인스턴스 기동부터 35초(heartbeat 주기 30초 이상) 관측한 뒤 `HEARTBEAT`·`CHAIN_LOG` 0행 |
| `JobrunrWeeklyReport…` | success, noTarget, externalDependencyError_…_partner | 파트너 5xx → `failed()` + 행 `state=SCHEDULED`(첫 실패 뒤 재시도 대기, `@Job(retries=2)`) + 보고 미완료 + 요청 ≥ 1 |
| `JobrunrChainKickoff…` | success | `awaitJobsDone(…, "follow")` 뒤 START·FOLLOW 각 1행, 대조군 행 불변 |
| `DbschedulerPurgeExpired…` | success, noTarget | 만료 행 삭제, 완료 뒤 완료 결과 행 `execution_time == 2099-01-01`(재주차) + 3 × 3초 `last_success` 불변 |
| `DbschedulerPartnerSync…` | success, noTarget, externalDependencyError_…_partner | `execution_time ≥ last_success + 86400초`, 3 × 3초 재실행 없음, 5xx → `failed()` |
| `DbschedulerNotifyUser…` | success, failure, dataVariant_empty, dataVariant_maxLength | 공유 SUT, `DbJobEnv.data(STEM, JSON, JDK 값)`(프로필별 인코딩), 실패는 `consecutive_failures=1` + cleanup 뒤 행 없음, 대조군 행 불변 |
| `DbschedulerSendMail…` | success, externalDependencyError_…_partner, injectSuccess, injectFailure | 주입(`DbJobEnv.invoke`), `TaskFailed` + exit 1, 주입 SUT 의 비대상 recurring 미실행(`EXPIRING_ITEM` 불변) |
| `DbschedulerRebuildCache…` | success, noTarget, serializedDelta, serializedDelta_…_burst | `serialized`(READ_WRITE 락), 기준선 차분 1·0·2·3. `_burst` 는 계획 3케이스에 더한 E2E-D8 용 사례(4개 테스트 비중첩 판정) |
| `DbschedulerRebuildCacheIsolated…` | aggregate_rebuildCache | 테스트별 스키마에서 3회 실행 → 집계값 정확히 3. 기본 판정으로 되돌린 뒤(`inspect-batch --dbjob dbscheduler:rebuild-cache`) 따로 실행한다 — 고정 batch-map(serialized)으로 단독 실행하면 E2E-D8 의 의미와 다르다 |
| `DbschedulerSendMailJson…` | success, externalDependencyError_…_partner, dataVariant_nullField, dataVariant_maxLength | json 프로필 판정(`--spring-profile json` 재판정 + 공유 SUT `--prop spring.profiles.active=json`)에서 shared_correlated INSERT 경로. `@DisplayName("REQ-375b: …")` |

진단 4클래스(`diagnostic/`, 태그 `diagnostic`, `SigintMarker…` 는 `sigint-diagnostic` 도)는 E2E 전용 수작성이다.
지원 클래스가 package-private 이라 하위 패키지에서 쓰도록 `DiagnosticSupport`(공개 다리)를 둔다.

| 진단 | E2E | 내용 |
|---|---|---|
| `HeartbeatFirstRunDiagnosticTest` | D3 | 주차 없이 SUT 를 띄워 heartbeat 원래 `scheduledAt` 과 컨테이너 `StartedAt` 출력 |
| `GuardDiagnosticTest` | D9② | 동거 cron 가드 `AssertionError` 를 `BBTG_E2E_GUARD` 로 출력 |
| `LeakSchemaDiagnosticTest` | D13 | `TestSchema.close()` 우회 → 실행기 exit 4 |
| `SigintMarkerDiagnosticTest` | D12 | 인스턴스 준비 뒤 `BBTG_E2E_MARK ready` 출력 후 60초 대기 |

## 실측값 (2026-10-20)

| 항목 | 값 |
|---|---|
| `dbjob-startup.json` | startup 2.2초 → 권장 allowance 10초, jobrunr 9.0.1 / dbscheduler 16.12.0, 두 lib `time_type=datetime`(far_future 2099), `nudge_ok=true`(jobrunr chain-kickoff 9.1초, dbscheduler rebuild-cache 1.2초), `injection_ok`·`injection_json_ok=true` |
| JobRunr nudge | `scheduledAt` 만 과거로 당기고 `version` 을 바꾸지 않아도 SUCCEEDED 로 실행된다(프로브 ④, E2E-D3) |
| JobRunr 첫 실패 표지 | `@Job(retries=2)` 잡 실패 뒤 행은 `state=SCHEDULED` + `jobAsJson` 에 `FailedState` (E2E-D3) |
| JobRunr interval 첫 실행 | heartbeat(PT30S) 원래 `scheduledAt` − 컨테이너 기동 = 약 32초 → 어댑터 `immediate_initial=False` 와 일치 |
| db-scheduler | 완료 판정 `picked=0` ∧ `last_success` 변화가 실제와 맞는다. nudge 완료 뒤 재주차된 행은 9초 동안 재실행 없음 |

## E2E 결과

`tests/e2e/dbjob/run_e2e.py --all` 최종 실행(2026-10-20, JDK 17, RUN_ID `b385ac`): D1~D16 전부 PASS(실패 0), 총 850초(상한 1500초).
케이스별 실측/예산(초): D2a 34/90, D1 6/40, D11 1/10, D9① 1/20, D3(+D15) 90/220, D4 28/160, D5 38/140, D6 24/120, D7 17/110,
D8 33/110, D9② 10/30, D10 144/80, D14 6/30, D12 17/50, D13 10/50, D16 0/10, D2b 386/200(assess-mutation 포함). 케이스별 예산은 정보용이고
게이트는 총 소요 상한이다. D2b 의 머지 exec 기준 비-diagnostic 테스트는 28건 전부 green, 커버리지 8개 진입점 모두 70% 이상이다.
요구사항 매트릭스의 Coverage 줄에 같은 근거가 있다.

## 한계

- 고정 산출물이 계약을 만족하는지 검증한다. LLM 이 테스트를 생성하는 과정 자체는 검증하지 않는다.
- PostgreSQL 런타임은 검증하지 않는다.
