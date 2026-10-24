---
name: dependency-map
description: >
  Java Controller의 전체 의존성 트리를 정적 분석하여 마크다운 산출물로 저장합니다.
  Controller → Service → Mapper → MyBatis XML(SQL) → DB 테이블 경로를 추적하고,
  static 유틸 호출, 외부 어댑터, 인터셉터 적용 여부까지 포함합니다.
  산출물은 .bbtg/artifacts/dependency-map/{ControllerName}.md에 저장되며,
  이후 테스트 생성 시 하위 파일 탐색 없이 이 산출물만 참조하면 됩니다.
---

# Dependency Tree

Java Spring Controller의 전체 의존성 트리를 정적 분석하여 중간산출물(마크다운)로 저장하는 스킬입니다.

## 목적

- API 테스트 생성 시 매번 Controller → Service → Mapper → SQL을 탐색하는 비용을 제거
- 1회 분석 후 산출물을 재사용하여 토큰/시간 절약
- generate-tests.md 파이프라인의 Step 2~4를 산출물 참조로 대체

## Usage

Controller 파일을 지정하여 실행합니다:

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/dependency-map/cli.py --file [CONTROLLER_FILE] [--method <핸들러 메서드>] [--src-root [SOURCE_ROOT]] [--mapper-root [MAPPER_XML_ROOT]] [--orm-type auto|mybatis|jpa] [--output [OUTPUT_DIR]]
```

배치 Job / 단발 Runner 는 `inspect-batch` 산출물(batch-map)을 입력으로 지정합니다:

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/dependency-map/cli.py --entry-kind batch --batch-map .bbtg/artifacts/batch-map/settlementJob.json [--output [OUTPUT_DIR]]
```

batch-map 의 사용자 코드 시작 메서드(Processor/Tasklet/Writer/Runner)를 트리 루트로 삼아 Service → Mapper/Repository → 테이블을 추적하고,
Reader/Writer 의 입출력 테이블을 병합합니다. 산출물은 `{file_stem}.md`(예: `settlementJob.md`)이며 인터셉터 섹션은 없습니다.

## Arguments

- `--file` (`--entry-kind http` 에서 필수): 분석할 Controller Java 파일 경로
- `--entry-kind` (선택): `http`(기본) | `batch` | `runner` | `scheduled` | `listener` | `dbjob`. `batch|runner|scheduled|listener|dbjob` 는 `--file` 대신 `--batch-map` 이 필요합니다
- `--batch-map` (`batch|runner|scheduled|listener|dbjob` 에서 필수; `scheduled` 는 `scheduled_method`/`quartz_job`, `listener` 는 `message_listener`, `dbjob` 은 `db_job` batch-map): `inspect-batch` 산출물 JSON 경로
- `--method` (선택): 특정 핸들러 메서드(API 엔드포인트) 하나만 분석. 미지정 시 Controller의
  전체 엔드포인트를 분석. 지정 시 산출물 파일명에 `_{method}` 접미사가 붙습니다
  (예: `OrderController_createOrder.md`)
- `--src-root` (선택): Java 소스 루트 (기본: 자동 탐지)
- `--mapper-root` (선택): MyBatis XML 매퍼 디렉토리 (기본: `src/main/resources/mapper`)
- `--orm-type` (선택): `auto`(기본, 자동 감지) | `mybatis` | `jpa`
- `--output` (선택): 산출물 저장 디렉토리 (기본: `.bbtg/artifacts/dependency-map`)

## Output

`.bbtg/artifacts/dependency-map/{ControllerName}.md` 파일이 생성됩니다.

산출물 구조:

```markdown
# {ControllerName} Dependency Tree

## 기본 정보
- 클래스: {FQN}
- 인터셉터 적용: Y/N (적용 경로 패턴)
- 인터셉터 클래스: InterceptorDemo (적용 시)

## 인터셉터/필터 DB 의존성

인터셉터/필터가 요청 처리 전에 호출하는 Service/DAO의 DB 의존성입니다.
이 테이블/컬럼이 DDL에 누락되면 인증 단계에서 모든 API 호출이 실패합니다.

```
[Interceptor] → OpenApiService.getOpenApiAuth
  └── [Mapper] OpenApiMapper.getOpenApiAuth
      └── [Table] API_CREDENTIAL (API_ID, ACCESS_KEY, SERVICE_LIFE, KEY_TYPE, ...)
```

## 엔드포인트 목록
| Method | Path | Handler Method |
|--------|------|----------------|
| POST   | /enabler/posa/callback | posaCallback |

## 의존성 트리

### posaCallback (POST /enabler/posa/callback)
```
posaCallback
├── [DI] B2CService.getCheckCoupon(gift_no)
│   └── [Mapper] B2CMapper.getCheckCoupon
│       └── [SQL] SELECT COUPON_LEDGER TIL, COUPON_ISSUE TI, GIFT_NO_INFO TGNI
│           ├── [Table] COUPON_LEDGER (ISSUE_NO, ISSUE_DATE, GIFT_NO, CODE, ENABLED_YN, REG_EXP_DAY)
│           ├── [Table] COUPON_ISSUE (ISSUE_NO, GIFT_CODE, ISSUE_TYPE, ISSUE_REG_KUB)
│           └── [Table] GIFT_NO_INFO (GIFT_NO, ISSUE_DATE)
├── [DI] SampleService.getDetailSample(paramMap)
│   └── [Mapper] SampleMapper.getDetailSample
│       └── [SQL] SELECT MAIN_INFO WHERE GIFT_CODE=?
│           └── [Table] MAIN_INFO (GIFT_CODE, GIFT_NAME, ...)
├── [Static] AES128Util.decrypt(key, text) — 외부 호출 없음
├── [New] SmsAdapter.sendOrderConfirmation
└── [External] 없음
```

트리 노드 분류:

- `[DI]`/`[Mapper]`/`[Repository]`/`[Dao]`: DI 주입 의존성 (DAO 는 전용 라벨)
- `[Static]`: `ClassName.method(...)` 형태의 static 유틸 호출
- `[New]`: 비-DI 인스턴스 생성 호출 — `new X().m(...)` 체인 호출과
  `X v = new X(...); v.m(...)` 변수 대입형 호출 (JDK/프레임워크 타입 제외)
- `[Crypto]`: 암복호화 패턴, `[External]`: 외부 연동 요약

## DB 테이블 요약
| 테이블명 | 사용 컬럼 | 연산 | 사용 메서드 |
|----------|----------|------|------------|
| COUPON_LEDGER | GIFT_NO, ENABLED_YN, ... | SELECT, UPDATE | getCheckCoupon, updateIssueLedgerEnableYn |

## 외부 연동 요약
| 타입 | 대상 | WireMock 필요 | 비고 |
|------|------|--------------|------|
| (없음) | | | |
```

## 산출물 활용

generate-tests.md 파이프라인에서 다음과 같이 참조합니다:

1. 테스트 대상 Controller의 산출물이 `.bbtg/artifacts/dependency-map/`에 존재하는지 확인
2. 존재하면 → 산출물의 의존성 트리, DB 테이블 요약, 외부 연동 요약을 참조
3. Step 2 (API Spec), Step 3 (External Dependency), Step 4 (DB State)의 하위 파일 탐색을 스킵
4. 존재하지 않으면 → 기존 방식대로 스킬 파이프라인 실행

## 스케줄 산출물 (`--entry-kind scheduled`)

시작 메서드(`start_method.class/method`)에서 1차 Runner 경로와 같은 호출 트리를 만들고, 기본 정보의 진입점 라벨은
`[Scheduled]`(`@Scheduled` 메서드) 또는 `[Quartz]`(Quartz Job)이다. `JdbcTemplate` 직접 SQL 처럼 호출 트리에 잡히지 않는 테이블은
batch-map 의 `parallel_safety.tables` 로 보강해 `## 의존성 트리` 안의 `[Scheduled]`/`[Quartz]` 접근 테이블 노드에 `[Table]` 라인으로 싣는다
(`derive-test-data` 가 읽는다).

4c `cron_main`(F9 순수 Java `main` 크론) batch-map 은 상주형이면 `--entry-kind scheduled`, 1회 실행형이면 `--entry-kind batch` 로 준다.
두 모드 모두 루트 라벨은 `[CronMain]`이고 위와 같이 `parallel_safety.tables` 를 `[Table]` 라인으로 보강한다(직접 JDBC 라 호출 트리에 잘 안 잡힌다).
산출물 이름은 batch-map 에 저장된 `file_stem` 이다. 이 batch-map 은 `inspect-batch --cron-main "<main FQN>#<method>@<k>"` 로 만든다.

## 배치 산출물 예시 (`--entry-kind batch`)

`## 의존성 트리` 안에 Step 별 `[Reader]`/`[Writer]` 의사 노드와 `[Table]` 라인이 들어갑니다
(`derive-test-data` 는 이 섹션의 `[Table]` 만 읽습니다).

````
## 의존성 트리

**Step `settleStep` 입출력 (chunk)**

```
├── [Reader] JdbcCursorItemReader (paidOrderReader)
│   └── [Table] ORDERS (PARTNER_ID, STATUS)  # SELECT
└── [Writer] JdbcBatchItemWriter (settlementWriter)
    └── [Table] SETTLEMENT  # INSERT
```

### process (BATCH settlementJob)

```
process
├── [DI] SettlementProcessor.process
│   ├── [DI] RateClient.getRate
│   └── [Mapper] PartnerMapper.findFeeRate
│       └── [SELECT] PARTNER
│           └── [Table] PARTNER (FEE_RATE, PARTNER_ID)
```
````

## 리스너 산출물 (`--entry-kind listener`)

`inspect-batch --listener` 가 만든 `message_listener` batch-map 의 시작 메서드 1개(`start_method`)에서 호출 트리를 만든다. 호출 트리·테이블 추출은 1차 Runner/2차 scheduled 경로를 그대로 재사용하며,
루트 라벨만 `[Listener] 메시지 리스너` 로 표시한다. 산출물은 `dependency-map/<file_stem>.md`(`common_lib.entry_point.listener_file_stem` 단일 정의).

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/dependency-map/cli.py --entry-kind listener \
  --batch-map .bbtg/artifacts/batch-map/order-event-listener-on-order-created.json --src-root src/main/java
```

## DB 저장 잡 산출물 (`--entry-kind dbjob`)

`inspect-batch --dbjob` 가 만든 `db_job` batch-map 의 시작 메서드 1개(`start_method`)에서 호출 트리를 만든다. 호출 트리·테이블 추출은 listener 와 같은 경로를 재사용하고
루트 라벨만 `[DbJob] DB 스케줄러 잡` 으로 표시한다. 산출물은 `dependency-map/<file_stem>.md`(`common_lib.entry_point.dbjob_file_stem` 단일 정의, 예 `dbscheduler-notify-user.md`).

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/dependency-map/cli.py --entry-kind dbjob \
  --batch-map .bbtg/artifacts/batch-map/dbscheduler-notify-user.json --src-root src/main/java
```
