---
name: check-test-code
description: 생성된 블랙박스 테스트 코드(.java)와 관련 리소스(WireMock JSON, SQL)를 정적 검증합니다. 금지 키워드(@MockBean, stubFor 등), 내부 클래스 import, WireMock JSON 유효성, 병렬 활성화 설정을 자동 검사합니다.
metadata:
  compatibility: "Java 8-21 (per-release forbidden tokens), JUnit 5, Dockerfile FROM check"
---

# check-test-code

테스트 코드 생성 후, 빌드/실행 전에 정적 검증을 수행하는 1차 방어선입니다.

## 검증 항목

1. 금지 키워드 검사: `@MockBean`, `@Mock`, `@InjectMocks`, `mockStatic`, `MockedConstruction`, `stubFor(`, `@SpringBootTest`, `@Autowired` 등
2. 내부 클래스 import 검사: `import com.example.demo.*` 패턴 탐지
3. WireMock JSON 매핑 검증: 유효한 JSON + `request`/`response` 키 존재
4. SQL 파일 존재 확인: setup/teardown SQL 파일 유무
5. 병렬 활성화 검증: `@Execution(CONCURRENT)` 존재 + `src/test/resources/junit-platform.properties`에 `junit.jupiter.execution.parallel.enabled=true` 부재 → 경고 (조용한 순차 실행 방지)
6. **항상 참인 단언 검사**: `size() >= 0`, `assertTrue(true)`, 리터럴 `assertNotNull` 등
   **컨텍스트와 무관하게** 구조적으로 실패할 수 없는 단언만 위반으로 처리
7. **SQL 스코프/내용 검사**:
   - teardown이 WHERE 없이 `DELETE`/`UPDATE`하거나 `TRUNCATE`를 쓰면 위반
   - `DELETE ... WHERE a = '${KEY}' OR status = 'X'`처럼 **최상위 OR 항이 이 테스트의
     `${PLACEHOLDER}`로 한정되지 않으면** 위반 (도메인 값 전역 삭제 = 스코프 격리 위반)
   - setup SQL에 `INSERT`가 하나도 없으면 위반 (시드 0건 → 조회 단언이 공허)
8. **생성 테스트 품질 검사 (R2 감사 결함)** — 아래 표 참조

## 생성 테스트 품질 검사 (B1/B2/B4/B7/B8/SQLSPLIT)

4개 실제 프로젝트 산출물을 독립 감사관이 뮤테이션 사고실험으로 검증해 나온 결함을 정적으로 막는다.
각 규칙의 생성 측 지침은 `generate-tests` SKILL.md의 "테스트 유의미성 규칙"에 있다.

| ID | 무엇을 잡는가 | 판정 |
|----|---------------|------|
| **B1** | 이벤트 **미발행(음성) 단언**이 있는데 관측 장치 생존을 증명하는 센티널이 없음. 브로커 주소를 틀리게 바꿔 컨슈머를 죽여도 "수신 0건"은 그대로 참이라 12건이 전부 GREEN이었다 | 위반 |
| **B2** | 실패 경로의 **"행 미생성"(count=0) 단언의 키가 그 메서드가 보낸 요청 어디에도 없음**. 그 키의 행은 애초에 만들어질 수 없어 구조적으로 항상 참 | 위반 |
| **B4** | 같은 **(HTTP 메서드, 경로)**에서 같은 상태코드를 기대하는 `@Test`가 2건 이상인데 응답 본문 구분 필드를 단언하지 않음. 분기 arm을 바꿔치기해도 전부 GREEN | 위반 |
| **B8** | `@BeforeAll`/`@BeforeEach`가 더미 리터럴(`"dummy-token"` 등)을 대입하거나, HTTP 셋업 실패를 catch/else 대입으로 흡수하면서 실패시키는 코드가 없음 | 위반 |
| **B7** | `testId`가 메서드명 해시만 써서 실행 간 불변 — 선제 DELETE와 결합하면 동시 실행이 서로의 데이터를 지운다 | 경고 |
| **SQLSPLIT** | SQL 실행 문맥에서 따옴표를 무시한 naive `.split(";")`(또는 `split("\\s*;\\s*")` 류)로 문장을 분할함. SPECIAL_CHAR 변조값(`'a;b'`) 리터럴 안의 세미콜론에서 문장이 끊겨 teardown이 부분 실행되고 다른 테스트의 행까지 삭제된 독푸딩 실측 결함 — 따옴표 인지 분할 헬퍼 `splitSqlStatements`(generate-tests SKILL.md)를 쓰라고 안내한다 | 위반 |
| **B2**(약) | count가 0이 아닌 부수효과 단언의 키가 요청에 없음 — 대조군 불변 검증이면 정상이므로 판단은 사람이 한다 | 경고 |

### 오탐 방지 계약 (이 검사들이 지키는 것)

1. 모든 구조 스캔은 **문자열 리터럴/주석을 공백으로 마스킹한 사본** 위에서 수행한다.
   Javadoc에서 `@SpringBootTest`나 `"dummy-token"`을 *설명*만 하는 것은 위반이 아니다.
   (오프셋이 보존되므로 리터럴 내용이 필요할 때는 같은 위치의 원본을 읽는다.)
2. 요청 영역은 **문장 단위**로 판별한다(`.when(`/`.post(`… 를 포함하는 문장의 `.then(` 이전).
   체인 시작 헬퍼가 **다른 파일의 지원 클래스**에 있어도(`authenticated().body(...)`) 놓치지 않는다.
   요청 본문이 지역변수를 거쳐 조립되는 경우(`String malformed = "..." + f.lastName;`)도 펼쳐서 본다.
3. 판단 근거가 메서드 밖에 있으면(키가 파라미터/상수, 요청을 특정할 수 없음, 상태코드가
   헬퍼 파라미터) **검사를 건너뛴다**. 미탐은 리뷰에서 보이지만 오탐은 정상 코드를 막는다.
4. B2 위반은 **실패 경로**(`invalidInput_`/`errorPath_` 또는 4xx/5xx 단언)에만 적용한다.
   성공 경로의 count=0은 "시드된 행이 갱신되어 사라졌다"는 정당한 단언일 수 있어 경고로 낮춘다.
5. B4는 **엔드포인트가 다르면 묶지 않는다**(`GET /x` 404 와 `PUT /x` 404 는 혼동될 수 없다).
   WireMock 스텁 등록 같은 테스트 인프라 호출의 경로는 대상 엔드포인트로 섞이지 않는다.
6. SQLSPLIT는 **같은 메서드 안**에 ① 세미콜론이 든 문자열 리터럴 인자의 `.split(...)`,
   ② SQL 실행 증거(`Statement`/`execute*`/`addBatch`), ③ split 대상과 SQL의 연결(수신자
   식별자를 대입으로 추적해 `sql`/`ddl`/`script` 류이거나, 메서드가 `.sql` 리소스를 읽음)이
   **모두** 있을 때만 위반이다. 헤더(`application/json;charset=...`) 등 일반 문자열 split은
   같은 메서드에 JDBC 호출이 있어도 잡지 않는다.

## 검사 범위: 실행 코드만 (주석/Javadoc 제외) — D3

금지 키워드·내부 import·항상 참 단언 검사는 **주석 본문을 제외한 소스**에 대해 수행한다.
Step 0.5는 "기존 자산이 in-process(`@SpringBootTest` / MockMvc)라 재사용하지 않는다"는 판정
근거를 Javadoc에 남기라고 요구하는데, 주석까지 검사하면 그 설명 한 줄로 exit 1이 나서
두 지침이 정면 충돌했다.

- `//` 줄 주석, `/* */`·`/** */` 블록 주석(Javadoc)의 본문은 검사하지 않는다.
- **문자열 리터럴은 그대로 검사한다.** 리터럴 안의 `//`·`/*`를 주석으로 오인해 그 뒤 실제 코드를
  날려버리면 진짜 위반을 놓치기 때문이다(텍스트 블록 `"""..."""` 포함).

## 경고(warnings) — 실패 처리하지 않는 항목

정적으로 유효성을 단정할 수 없는 항목은 `violations`가 아니라 `warnings`로 보고하고
exit code에 영향을 주지 않는다. 사람이 판단해야 하는 항목이다.

- `assertFalse(rs.next())` **+ 선행 `next()` 소비 있음**: 조회 술어가 PK/unique면 DB가 유일성을
  이미 보장하므로 공허하고, non-unique 키면 중복 INSERT를 잡는 **유효한** cardinality 단언이다.
  술어 컬럼의 유일성은 소스만으로 알 수 없으므로 경고로만 남긴다.
  (선행 `next()` 없이 쓰인 `assertFalse(rs.next())`는 "행 없음/삭제됨" 검증이므로 경고도 없다.)
- **[B7]** 실행 간 불변 `testId` (위 표 참조)
- **[B2 약]** count ≠ 0 인 부수효과 단언의 키가 요청에 없음 (대조군 불변 검증이면 정상)
- **[B2]** 성공 경로에서 요청에 없는 키로 count = 0 (시드된 행이 사라졌음을 보는 단언이면 정상)

## SQL 파싱 정확도

`WHERE`/`OR` 판정은 **문자열 리터럴 밖 + 괄호 depth 0**에서만 이뤄진다.

- `WHERE id = '${ID}' AND (status='A' OR status='B')` → 괄호 안 OR은 상위 AND로 한정되므로 정상
- `DELETE ... WHERE x IN (SELECT ... WHERE a OR b) AND id = '${ID}'` → 서브쿼리 WHERE가 아니라
  **바깥 WHERE**를 검사
- 탭/개행으로 구분된 `WHERE`도 인식하며, 문자열 안의 `;`은 문장 분리에 쓰이지 않는다

## 사용법

```bash
# Java 파일만 검증
python3 "$CLAUDE_PLUGIN_ROOT"/skills/check-test-code/cli.py \
  --java-file src/test/java/.../ControllerBlackBoxTest.java

# 전체 리소스 검증
python3 "$CLAUDE_PLUGIN_ROOT"/skills/check-test-code/cli.py \
  --java-file src/test/java/.../ControllerBlackBoxTest.java \
  --wiremock-dir src/test/resources/wiremock \
  --sql-dir src/test/resources/sql
```

## 배치 프로파일 (`--profile batch`)

배치(Spring Batch Job/Runner) 블랙박스 테스트용 프로파일이다. 기본값은 `http`이며 http 동작은 바뀌지 않는다.
`batch`에서는 공통 검사(금지 키워드, 내부 import, 항상 참 단언 등)에 더해 아래 BB1~BB7을 적용하고,
RestAssured/HTTP 마커를 전제로 하는 검사(B2 side-effect key, B4 status discriminator, B8의 HTTP 셋업 분기)는 건너뛴다.
`--batch-map`(선택)을 주면 BB4(테이블·wiremock 락)/BB5/BB7이 활성화되고, 생략하면 BB1~BB3, BB6 과 BB4 의 `batch:global` 존재 검사만 실행한다.

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/check-test-code/cli.py --profile batch \
  --batch-map batch-map.json \
  --java-file src/test/java/.../SettlementJobBatchBlackBoxTest.java \
  --wiremock-dir src/test/resources/wiremock \
  --sql-dir src/test/resources/sql
```

| 규칙 | 구분 | 내용 |
|------|------|------|
| BB1 | 위반 | 인프로세스 배치 실행 금지 (`org.springframework.batch.test.*`, `@SpringBatchTest`, `JobLauncherTestUtils`, `JobLauncher`, `JobOperator`, `JobRepository`) |
| BB2 | 위반 | `BatchLauncher.launch` 를 부르는 테스트(`@Test`/`@ParameterizedTest`/`@RepeatedTest`/`@TestFactory`)에 **`assert*` 호출의 인자로** `BatchMeta` 결과(또는 그 파생 변수 `exec`→`step`), `Db.count/decimal/string/query…` 조회 결과, 같은 클래스의 조회 헬퍼(본문에서 그 조회를 하는 메서드) 호출이 하나도 없음. 셋업용 `Db.execute`/`Db.update`, `r.exitCode()` 만으로는 통과하지 않는다. 문자열 리터럴 안의 마커(예: assert 메시지 `"BatchMeta.status expected"`)는 근거로 세지 않는다 |
| BB3 | 위반 | 메서드 안의 **모든** `BatchLauncher.launch`·`launchPlainMain`(4c 1회 실행형) 호출 각각에 리터럴 `Duration.ofX(N)` 타임아웃이 없거나 10분 초과 (BB2 와 같은 테스트 어노테이션 대상) |
| BB4 | 위반 | batch-map `parallel_safety.tables`별 클래스 수준 `@ResourceLock("table:<NAME>")` 누락 또는 모드 부족 (Job verdict 기준: `partitioned`면 모든 테이블 READ, 그 외 READ_WRITE. 필요한 것보다 강한 락은 위반 아님). **전역 락**: `BatchLauncher.launch` 를 부르는 모든 배치 테스트 클래스는 `@ResourceLock("batch:global", mode = READ)` 를 선언해야 한다(`--batch-map` 이 없어도 검사). verdict 가 `partitioned` 가 아니면서 `tables` 가 비면(Runner 포함) `READ_WRITE` 필수. 필요보다 강한 `READ_WRITE` 는 허용. `external_isolation.mode=lock`이면 `externals[]`마다 `wiremock:<ext>` READ_WRITE 필요 |
| BB5 | 위반 | `external_isolation.mode=url_prefix`인데 **이 Job 의 매핑**(`{job-kebab}-*.json`, job-kebab 은 batch-map `file_stem` 의 kebab-case — `settlementJob` → `settlement-job`)의 스텁 경로가 `/t/${TID}/`로 시작하지 않음. 디렉터리의 다른 JSON 은 JSON 유효성만 본다. `file_stem` 이 없으면 전체 JSON 을 검사 |
| BB6 | 경고 | 로그 문구(stdout/stderr에 예외명 등) 단언 — 메시지는 계약이 아님 |
| BB7 | 경고 | `exit_code.generator=none`인 Runner/Job에 비0 exit code 기대 (Boot 기본은 항상 0) |
| SQL1 | 위반 | (batch·scheduled 공통) `--sql-dir` 의 `*.sql` 과 테스트 소스의 Java 문자열 리터럴 안에서 플레이스홀더 `${KEY}` 가 작은따옴표 문자열 리터럴 안에 있음(`'${KEY}'`, `'{"id":"${TID}"}'`). batch·scheduled 의 `Db`/`SchemaDb` 는 `${KEY}` 를 PreparedStatement `?` 로 바인딩하므로 따옴표 안의 `?` 는 리터럴이 되어 실행 시 실패한다 — 따옴표 없이 쓰고 문자열 조합은 `CONCAT('…', ${KEY}, '…')`. 주석(`--`, `/* */`)은 보지 않는다. http 프로필은 문자열 치환 관례라 대상이 아니다 |

4c 1회 실행형(`launchPlainMain`): BB2 는 `BatchMeta` 대신 업무 테이블(테스트 스키마) 조회 결과 또는 WireMock 요청 수(`WireMockStubs.verifyCount`·`count…`)를 단언하면 통과한다(HTTP 전용 앱 허용, 종료 코드만 단언하면 위반). BB2 의 WireMock 근거는 `launchPlainMain` 뒤의 최상위(if/루프/람다 밖) `WireMockStubs.verifyCount(n≠0, 경로)` 또는 assert 에 쓰이는 `count…(경로)` 이고, 경로는 `"/t/` 로 시작하거나 launch 의 tid 식을 담아야 한다. 기본 스키마 행 수 단언(`assertEquals(before, Db.count(…))`, 생성 규칙 O6)만으로도 BB2 는 통과하므로 WireMock 근거 규칙은 DB 단언이 없을 때만 의미가 있다. BB4 의 전역·테이블 락은 `launchPlainMain` 만 쓰는 테스트에서 batch-map `isolation.mode` 가 `db_per_test`(테스트별 스키마) 또는 `none` 이고, HTTP effects 가 있으면 `external_isolation.mode == url_prefix` 일 때 요구하지 않는다(launch 혼용 클래스는 면제 없음). 시계 이동(`clock.*`·`bbtg.clock*`) 키 리터럴을 테스트가 직접 쓰면 R-F4 위반이다(launcher 전용, scheduled 프로파일). 한계: `clock.` 로 시작하는 무관한 리소스 이름 리터럴(`"clock.properties"` 등)은 오탐할 수 있고, 리터럴 결합(`"--bbtg." + "clock.target"`)은 잡지 못한다(기존 `bbtg-agent` 검사와 같음).

한계: BB2/BB3 는 테스트 메서드 본문에 `BatchLauncher.launch(` 가 직접 보일 때만 적용한다. launch 를 감싼 헬퍼 메서드를 거치는 테스트는 추적하지 않는다(헬퍼 내부 launch 미지원).

## 스케줄 프로파일 (`--profile scheduled`)

스케줄 배치(`@Scheduled`/Quartz) 블랙박스 테스트용 프로파일이다. 공통 검사와 batch 와 같은 HTTP 마커 검사 생략이 적용되고,
아래 SB1~SB7 이 추가된다. `--batch-map`(선택)을 주면 `start_method.class`(SB1), `isolation.mode`(SB4)를 반영한다. 생략하면 `isolation.mode` 는 `db_per_test` 로 본다.

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/check-test-code/cli.py --profile scheduled \
  --batch-map settle-scheduler-settle-daily.json \
  --java-file src/test/java/.../SettleSchedulerSettleDailyScheduledBlackBoxTest.java
```

| 규칙 | 구분 | 내용 |
|------|------|------|
| SB1 | 위반 | 인프로세스 실행(화이트박스) 금지: `@SpringBootTest`, `SpringApplication.run(`, `@EnableScheduling`, `@EnableAsync`, `SchedulerFactoryBean`, 대상 스케줄러 클래스 직접 생성(`new SettleScheduler(…)`, FQN 형태 포함; batch-map `start_method.class`·`quartz.job_class` 및 런처에 넘기는 `"pkg.Class#method"` 의 클래스) |
| SB2 | 위반 | `InvokeLauncher.launch`/`ScheduledLauncher.start`/`awaitDb` 를 부르는 테스트에 `assert*` 인자로 `s.db().count/decimal/string/query…`·`Db` 조회 결과(또는 그 파생 변수·조회 헬퍼)가 없음. `QuartzMeta` 결과는 관측 보조일 뿐 근거로 인정하지 않는다. `invoke().ok()` 만으로는 통과하지 않는다. 문자열 리터럴 속 마커는 근거가 아님. 프로브 수신값(`awaitRecord`/`awaitMessage` 결과)은 관측으로 인정하지만 DB 단언 1개 이상은 계속 요구한다 |
| SB3 | 위반 | 런처/`awaitDb` 호출 **각각**에 리터럴 `Duration.ofX(N)` 이 없거나(상수·변수 불가) 10분 초과 |
| SB4 | 위반 | `isolation.mode=db_per_test`: `TestSchema.create` 없이 static `Db.` 로 DB 접근, 또는 `TestSchema` 를 try-with-resources / finally 의 `drop()`·`close()` 로 정리하지 않음. `isolation.mode=lock`: `parallel_safety.tables` 별 `@ResourceLock("table:<NAME>", mode=READ_WRITE)` 누락 |
| SB5 | 위반 | setup(`executeFile`/`execute`/`subscribe`/`WireMockStubs.register`)이 런처 호출 뒤에 있음, 또는 `ScheduledLauncher` 를 try-with-resources / `finally { stop(); }` 밖에서 사용 |
| SB6 | 위반 | `assert*` 인자에서 `stdout()`/`stderr()`/`awaitLog` 를 단언(값 인자 개수를 넘는 뒤쪽 인자, 즉 assertTrue 의 2번째·assertEquals 의 3번째 메시지 인자는 허용) — 로그는 계약이 아님 |
| SB7 | 위반 | 클래스 수준 `@ResourceLock("batch:global", mode = READ)` 누락(READ_WRITE 는 허용) |
| SQL1 | 위반 | batch 프로파일의 SQL1 과 같다 |

한계: SB2~SB6 은 테스트 메서드 본문에 런처 호출이 직접 보일 때만 적용한다. 런처를 감싼 헬퍼 메서드는 추적하지 않는다(조회 헬퍼는 SB2 에서만 추적).

### 형태 규칙 R-F (batch-map 에 4a~4c 형태 필드가 있을 때, scheduled 프로파일)

| 규칙 | 구분 | 내용 |
|------|------|------|
| R-F1 | 위반 | `ScheduledLauncher.startResident(…)` 결과가 try-with-resources 자원이거나 그 변수의 `stop()`/`close()` 가 `finally` 에 있어야 한다(상주형 SUT 정지). 시계 이동도 프로세스 종료로 원복되므로 이 규칙이 해제를 강제한다 |
| R-F2 | 위반 | overlay(`BatchLauncher.writeOverlay`)를 쓰면 `finally`/`@AfterEach` 에서 `removeOverlay` |
| R-F3 | 위반 | Boot 상주형(F7) 외부 URL 재정의 인자 `--<key>=http://wiremock:8080/t/`+tid, `lock` 진입점의 `@ResourceLock(키, READ_WRITE)` |
| R-F4 | 위반 | **agent 설정·시계 이동 설정은 launcher 만 쓴다.** 테스트 소스의 문자열 리터럴이 `bbtg-agent`(agent 경로·`bbtg-agent-cfg`)를 담거나, 시계 이동 키 `clock.…`·`bbtg.clock…`(`--` 접두 허용)로 **시작**하면 위반이다. 시계 이동 해제는 R-F1 이 강제한다 (REQ-552b). 양성·음성 사본: `tests/validate-fixtures/rf4-clock-valid`·`rf4-clock-invalid` |

한계(R-F4 시계): `clock.` 으로 시작하는 무관한 리소스 이름 리터럴(`"clock.properties"` 등)은 오탐할 수 있고, 리터럴 결합(`"--bbtg." + "clock.target"`)은 잡지 못한다(기존 `bbtg-agent` 검사와 같음).

## 리스너 프로파일 (`--profile listener`)

Kafka/RabbitMQ 리스너 블랙박스 테스트용. 공통 검사에 아래 LB1~LB8 이 추가된다. `--batch-map`(선택)의 `isolation.mode`(기본 `shared_correlated`), `completion.mode`(기본 `offset_commit`), `destination.name`, `start_method.class` 를 반영한다. SUT 패키지는 `--internal-package` 로 주며, 생략하면 batch-map 리스너 클래스의 패키지를 쓴다.

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/check-test-code/cli.py --profile listener \
  --batch-map <batch-map.json> --java-file <Test.java> --internal-package <sut.base.package>
```

| 규칙 | 구분 | 내용 |
|------|------|------|
| LB1 | 위반 | `@SpringBootTest`/`@EmbeddedKafka`/`@SpringRabbitTest`/`@KafkaListener`/`@RabbitListener`/`SpringApplication.run`, 대상 리스너 `new`, SUT 패키지 import(테스트 자신의 패키지 하위는 제외) |
| LB2 | 위반 | `assert*` 인자에 DB 조회(`db()`/`sharedDb()`/`Db.`) 또는 프로브 수신값(`awaitRecord`/`awaitMessage`/`recordsWithTid`/`messagesWithTid` 결과)이 없음 |
| LB3 | 위반 | `awaitProcessed`/`awaitRecord`/`awaitMessage`/`awaitDb`/`startIsolated` 에 리터럴 `Duration` 이 없거나 10분 초과 |
| LB4 | 위반 | `shared_correlated`: `send`/`publish` 인자(또는 그 변수의 정의)와 DB 단언 SQL·바인딩에 `tid` 가 없음(`SchemaDb d = ListenerEnv.sharedDb();` 같은 별칭 수신자 포함). `serialized`: 기준선 변수(`before = count(…)`) 대비 증분 단언이 없음. 공유 모드(`shared_correlated`/`serialized`)에서 정적 `Db.count/string/decimal/execute/executeFile/update(` 사용(클래스 전체) — `ListenerEnv.sharedDb()` 를 쓴다(`isolated_instance` 는 `TestSchema.db()`) |
| LB5 | 위반 | 부정 단언(`assertEquals(0,`·`assertEquals(<식>, 0)`·`assertEquals(before,`·`assertFalse`·`assertNull`·`assertTrue(<식> == 0)`·`isEmpty()`·AssertJ `isZero()`/`isEqualTo(0)`/`hasSize(0)`/`isNull()`/`isFalse()`) 앞의 장벽: `offset_commit` 은 `awaitProcessed(`, `terminal_topic` 은 종단 관측(`awaitRecord`/`awaitMessage`/`awaitDb`)이 필요하다(`awaitProcessed` 만으로는 부족). `poll_only` 는 부정 단언 자체가 위반 |
| LB6 | 위반 | `KafkaProbe`/`RabbitProbe`/`ListenerLauncher`/`TestSchema` 를 try-with-resources 또는 `finally` 의 `close()`/`stop()`/`drop()` 밖에서 사용 |
| LB7 | 위반 | `batch:global` READ 누락, `shared_correlated` 의 `listener:<목적지>` READ 누락, `serialized` 의 `listener:<목적지>` READ_WRITE 누락 |
| LB8 | 위반 | `assert*` 값 인자에서 `stdout()`/`stderr()`/`awaitLog`/`docker logs` 단언(메시지 인자는 허용) |


## 출력

```json
{
  "valid": false,
  "java_file": "src/test/java/.../Test.java",
  "violations": [
    "금지 키워드 발견: @MockBean",
    "내부 클래스 import 금지: import com.example.demo.api.service.XxxService;"
  ],
  "warnings": [
    "[warn] assertFalse(rs.next()): 선행 rs.next() 소비가 있는 cardinality 단언입니다. …"
  ]
}
```

`warnings`는 exit code에 영향을 주지 않는다 (`valid`는 `violations`만으로 결정된다).

## 셀프테스트

```bash
python3 skills/check-test-code/selftest.py     # 이 스킬만
python3 tests/run_selftests.py                 # 전체 스킬
```

## Exit Code

| Code | 의미 |
|------|------|
| 0 | 검증 통과 |
| 1 | 검증 실패 (위반 사항 존재) |
