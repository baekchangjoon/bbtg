# BBTG — Black-Box Test Generator

BBTG(Black-Box Test Generator)는 Java/Spring API의 Black-Box Integration Test를 정적 분석 기반으로 자동 생성하는 [Claude Code 플러그인](https://docs.claude.com/en/docs/claude-code/plugins)입니다.

내부 모킹 없이 실제 서버를 검증하며, 소스코드 분석부터 테스트 코드 생성, 커버리지 측정까지 전 과정을 파이프라인으로 수행합니다.

## 주요 특징

- RestAssured로 순수 HTTP 요청/응답 검증
- WireMock으로 외부 연동 스텁
- 직접 JDBC로 DB 상태 검증
- Python 정적 분석 스킬 14개로 소스코드 자동 분석
- JaCoCo 서버 사이드 커버리지 측정

---

## BBTG 구조

```
bbtg/
├── .claude-plugin/
│   ├── plugin.json          # 플러그인 매니페스트
│   └── marketplace.json     # 로컬 마켓플레이스 (설치용)
├── README.md
├── commands/                # 슬래시 커맨드
│   ├── create.md            # /bbtg:create — 테스트 생성
│   └── run.md               # /bbtg:run — 테스트 실행 + 커버리지
└── skills/                  # Claude Code가 자동 발견하는 스킬
    ├── generate-tests/          # 테스트 생성 파이프라인 (Step 0~6)
    ├── run-tests/           # 테스트 실행 + 커버리지 보강 루프
    ├── common_lib/               # 공통 라이브러리 (Java 파서, ER 그래프, 로거 등)
    ├── inspect-stack/         # 프로젝트 기술 스택 탐지
    ├── dependency-map/          # Controller 의존성 트리 분석
    ├── scan-test-assets/      # 기존 테스트 자산 스캔 (중복/지원클래스/태그규약/빌드필터)
    ├── plan-tests/       # 필수 테스트 케이스 산출물 생성
    ├── mutate-red-params/ # RED 파라미터 기반 Invalid Input 변조 테스트 생성
    ├── inspect-auth/        # 인증 흐름 분석
    ├── find-external-calls/    # 외부 연동 탐지
    ├── derive-test-data/        # DB 테이블/컬럼 분석 + 픽스처 SQL 생성
    ├── check-test-code/       # 테스트 코드 정적 검증
    ├── prepare-test-env/           # 테스트 환경 구성
    ├── server-coverage/            # JaCoCo 커버리지 측정
    ├── assess-coverage/         # 커버리지 판정 + 미커버 분석 + TAUTOLOGY 경고
    ├── assess-mutation/         # 뮤테이션 충분성 게이트 (커버리지 보완)
    ├── troubleshoot-failures/         # 테스트 실패 진단 (13개 에러 패턴)
    └── triage-ci-failures/    # CI 테스트 실패 분석 (Jira + GitHub 연동)
```

---

## 사전 요구사항

BBTG가 실행되는 환경에 아래 프로그램이 필수적으로 설치되어 있어야 합니다.

| 프로그램 | 용도 | 설치 가이드 |
|---------|------|------------|
| Python 3.12+ | 정적 분석 스킬 실행 | [python.org](https://www.python.org/downloads/) |
| Docker Desktop 또는 Docker Engine + Compose | 테스트 서버/DB/WireMock 환경 구성 | [docker.com](https://www.docker.com/products/docker-desktop/) |
| Java (JDK) | 테스트 빌드 및 실행. 대상 프로젝트의 Java 버전에 맞춰 설치 | [adoptium.net](https://adoptium.net/) |
| Gradle 또는 Maven | 프로젝트 빌드 시스템 | 대상 프로젝트에 포함 |

---

## 설치

### 1. Clone

```bash
git clone git@github.com:your-org/bbtg.git
```

### 2. Claude Code에 플러그인 설치

Claude Code 세션에서 clone한 디렉토리를 로컬 마켓플레이스로 등록하고 플러그인을 설치합니다:

```
/plugin marketplace add /path/to/bbtg
/plugin install bbtg@bbtg
```

설치하면 스킬(`generate-tests`, `run-tests` + 분석 스킬 14종)과
슬래시 커맨드(`/bbtg:create`, `/bbtg:run`)가 자동 등록됩니다.
대상 프로젝트로 파일을 복사할 필요가 없습니다 — 스킬 안의 스크립트는 플러그인 경로(`${CLAUDE_PLUGIN_ROOT}`)에서 직접 실행됩니다.

### 3. Python 의존성

정적 분석 스킬이 사용하는 패키지를 설치합니다:

```bash
pip install -r requirements.txt
```

`requirements.txt`에는 `tree-sitter`, `tree-sitter-java`가 선언되어 있습니다. 부하 테스트 스킬(k6/locust/jmeter)은 각 스킬 디렉토리의 `requirements.txt`를 따로 설치합니다.

### (옵션) 참조 데이터 준비

프로젝트 루트에 `.bbtg/` 디렉토리를 생성하고, 참조 데이터를 넣어두면 테스트 정확도가 높아집니다:

```bash
mkdir -p .bbtg/references .bbtg/artifacts
```

| 유형 | 파일 패턴 | 위치 | 용도 |
|------|----------|------|------|
| DDL | `*.sql` | `.bbtg/references/` | 테이블 구조, FK, 트리거 등 DB 스키마 참조 |
| API 스펙 | `*api*.yml`, `*api*.yaml` | `.bbtg/references/` | 엔드포인트 요청/응답 스펙 교차 검증 |

---

## 빠른 시작

### 테스트 생성: 첫 프롬프트 예시

플러그인 설치와 Python 의존성 설치가 완료되면, Claude Code에서 아래와 같이 요청합니다 (또는 `/bbtg:create` 커맨드 사용):

```
src/main/java/com/example/controller/OrderController.java 파일에 대해 
Black-Box API Integration Test를 생성해줘.
```

BBTG가 자동으로 파이프라인(Step 0 → 5)을 실행하며, 다음 산출물을 생성합니다:

- 테스트 코드: `src/test/java/.../CreateOrderBlackBoxTest.java`
- Setup/Teardown SQL: `src/test/resources/sql/create-order-setup.sql`, `create-order-teardown.sql`
- WireMock 스텁: `src/test/resources/wiremock/create-order-*.json` (외부 연동이 있는 경우)

### 테스트 실행: 두 번째 프롬프트 예시

테스트 코드가 생성되었다면, 이제 실제로 테스트를 실행하고 커버리지를 측정할 차례입니다. Claude Code에서 아래와 같이 요청하세요 (또는 `/bbtg:run` 커맨드 사용):

```
생성된 OrderControllerBlackBoxTest를 실행하고 커버리지를 측정해줘.
```

접속 정보(서버 URL, DB, WireMock 등)는 테스트 생성 단계의 Pre-Step에서 생성된 `.bbtg/artifacts/test-env/{ProjectName}.json` 산출물을 BBTG가 자동으로 참조합니다.

테스트 생성 파이프라인의 Pre-Step에서 BBTG가 Docker 환경 파일을 자동 생성합니다:

```
docker/
├── Dockerfile              # 대상 서비스 빌드 (WAR/JAR → 이미지)
├── docker-compose.yml      # 전체 테스트 환경 (app + DB + WireMock, JaCoCo agent 포함)
├── init-db/                # DDL 초기화 스크립트
├── jacoco-agent/           # JaCoCo agent JAR
├── jacoco-output/          # 커버리지 exec 파일 출력
└── conf-override/          # 외부 라이브러리 설정 오버라이드 (필요 시)
```

테스트 실행 시 BBTG가 다음 루프를 수행합니다:

1. `docker compose up`으로 app 서버(JaCoCo agent 포함) + DB + WireMock 기동
2. 로컬에서 Gradle/Maven으로 테스트 실행 (RestAssured → app 서버 → DB/WireMock)
3. app 컨테이너 종료 → JaCoCo exec 파일 수집 → 커버리지 리포트 생성
4. 대상 클래스별 구문 커버리지 70% 이상인지 판정
5. 미달 시 미커버 분기를 분석하여 테스트를 자동 추가하고 1번부터 재실행 (최대 3회 반복)


---

## 스킬 상세

### 테스트 생성 파이프라인 스킬

| 스킬 | 설명 |
|------|------|
| `inspect-stack` | 프로젝트 빌드 파일(pom.xml, build.gradle)과 설정 파일을 분석하여 기술 스택 탐지 |
| `dependency-map` | Controller → Service → Mapper → SQL → DB 테이블 의존성 트리를 정적 분석하여 마크다운 산출물 생성 |
| `scan-test-assets` | 대상 저장소에 이미 있는 테스트 클래스·커버 엔드포인트·공용 지원 클래스·태그/네이밍 규약·빌드 태스크 필터를 스캔하고, 각 테스트가 어느 빌드 태스크에서 실제로 선택되는지 예측 (중복 생성 방지 + "공허한 green" 차단) |
| `plan-tests` | RED 파라미터의 분기 조건과 DTO Bean Validation 제약(@NotNull/@Size/@Min 등)에서 필수 Happy Path/Invalid Input/Error Path 테스트 케이스를 자동 도출 |
| `mutate-red-params` | RED 파라미터에 변조 룰(NULL, EMPTY, SPECIAL_CHAR 등)을 적용하여 Invalid Input 테스트 계획 + Java 코드 스니펫 생성 (인증 헤더·응답 계약은 inspect-auth 산출물/실측값만 주입, 미확인 시 TODO 주석) |
| `inspect-auth` | 인터셉터/필터 체인을 분석하여 인증 통과에 필요한 헤더, throw 분기, DB 의존성 추출 |
| `find-external-calls` | Controller DI 체인을 재귀 탐색하여 non-DI 외부 연동(new, static, HTTP)과 이벤트/메시지 발행(Kafka, ApplicationEventPublisher 등)을 수집 + WireMock/컨슈머 검증 전략 판단 |
| `derive-test-data` | JPA Entity/MyBatis Mapper를 분석하여 테스트용 DB 셋업/티어다운 SQL 자동 생성 |
| `check-test-code` | 생성된 테스트 코드의 금지 키워드(@MockBean 등), 내부 import, WireMock JSON 유효성, 항상 참인 단언·teardown SQL 과대범위 삭제 정적 검증 |
| `prepare-test-env` | 프로젝트 분석 기반 테스트 환경(서버 타입, DB, 빌드 시스템) 구성 정보 생성 |

### 테스트 실행 및 커버리지 스킬

| 스킬 | 설명 |
|------|------|
| `server-coverage` | Docker Compose로 앱 서버에 JaCoCo agent를 붙여 서버 사이드 커버리지 측정 |
| `assess-coverage` | JaCoCo 리포트(XML/HTML)를 파싱하여 클래스별 커버리지 판정(PASS/FAIL) + 미커버 라인 분석. 산출 범위(메서드 필터 여부)를 명시하고 INSTRUCTION/BRANCH를 병기하며, 분기 0개 메서드에 TAUTOLOGY 경고 |
| `assess-mutation` | 프로덕션 코드에 고위험 결함(뮤턴트)을 가역적으로 주입해 테스트가 실제로 실패하는지 검증하는 충분성 게이트. `targets` 로 인증·암호 클래스를 필수 대상에 넣고, 미실행 뮤턴트·미커버 연산자·실행 커맨드를 산출물에 남겨 거짓 PASS를 막는다. 커버리지 게이트의 보완 단계 ([설계](docs/design/mutation-score-gate.md)) |
| `troubleshoot-failures` | 테스트 실패 시 Maven 로그를 분석하여 13개 에러 패턴(AUTH, DB, WireMock, FK 등) 자동 매칭 + 수정 방향 제시 |

### CI/운영 스킬

| 스킬 | 설명 |
|------|------|
| `triage-ci-failures` | Jira 미분석 티켓 조회 → GitHub 아티팩트 다운로드 → 실패 데이터 수집 → 근본 원인 분석 → Jira 댓글 추가 파이프라인 |

### 공통 라이브러리

| 모듈 | 설명 |
|------|------|
| `common_lib/source_parser.py` | tree-sitter 기반 Java 소스 파서 |
| `common_lib/inspector.py` | 공통 분석 유틸리티 |
| `common_lib/entity_graph.py` | ER 관계 그래프 |
| `common_lib/log_util.py` | 스킬 공통 로거 |

---

## 프로젝트 폴더 구조

BBTG는 대상 프로젝트 루트에 다음 디렉토리와 파일을 생성합니다:

```
대상 프로젝트/
├── .bbtg/
│   ├── references/                          # DDL, API 스펙 등 참조 문서 (사용자가 배치)
│   └── artifacts/                           # 스킬 산출물 (자동 생성)
│       ├── test-env/{ProjectName}.json      #   테스트 환경 정보
│       ├── dev-stack/{ProjectName}.md       #   기술 스택 분석 결과
│       ├── dependency-map/{Controller}_{method}.md  #   의존성 트리
│       ├── test-assets/scan.json            #   기존 테스트 자산 스캔 결과
│       ├── test-plan/{Class}_{Method}.md    #   테스트 플랜
│       └── invalid-input-plan/{Class}_{Method}.md     #   Invalid Input 변조 테스트 플랜
├── docker/
│   ├── Dockerfile                           # 서비스 빌드
│   ├── docker-compose.yml                   # 테스트 환경 (app + DB + WireMock)
│   ├── init-db/                             # DDL 초기화 스크립트
│   ├── jacoco-agent/                        # JaCoCo agent JAR
│   └── jacoco-output/                       # 커버리지 exec 파일
└── src/test/
    ├── java/.../{PascalCase}BlackBoxTest.java       # 테스트 코드
    └── resources/
        ├── sql/{api-kebab}-setup.sql        # 테스트 데이터 삽입
        ├── sql/{api-kebab}-teardown.sql     # 테스트 데이터 정리
        └── wiremock/{api-kebab}-*.json      # WireMock 스텁 매핑
```

---

## 스킬 검증 테스트

`tests/` 폴더에 bbtg 스킬의 자동 검증 테스트가 포함되어 있습니다. 3개 fixture 프로젝트에 대해 7개 스킬을 검증하고, check-test-code는 별도 fixture로 검증합니다.

```bash
# 전체 테스트 실행
python3 tests/run_tests.py

# 특정 fixture만 실행
python3 tests/run_tests.py --fixture springboot-mybatis

# 특정 스킬만 실행
python3 tests/run_tests.py --skill inspect-stack
```

> **tree-sitter는 선택이 아니라 필수입니다.** `tests/run_tests.py`를 비롯한 정적 분석 스킬은
> tree-sitter 기반이므로, `requirements`가 설치된 인터프리터로 실행해야 합니다.
> 미설치 인터프리터에서는 정규식 폴백으로 동작해 `run_tests.py` 일부가 실패하고,
> `assess-mutation`은 생성 가능한 뮤테이션 연산자가 15종 → 5종으로 줄어
> **게이트가 UNDETERMINED로 퇴화**합니다 (`skills/assess-mutation/SKILL.md` 참조).

### 스킬 셀프테스트 (fixture 독립)

픽스처 통합 검증과 별개로, 각 스킬의 회귀는 `skills/<name>/selftest.py`가 고정합니다.
대부분은 외부 의존성(tree-sitter, Docker, DB) 없이 어디서나 바로 실행됩니다.

```bash
# 전체 셀프테스트 (skills/*/selftest.py를 모두 실행)
python3 tests/run_selftests.py

# 특정 스킬만
python3 tests/run_selftests.py --skill check-test-code
python3 skills/check-test-code/selftest.py

# 커버리지 산출 범위 + TAUTOLOGY 경고 — 합성 JaCoCo XML로 검증
python3 skills/assess-coverage/selftest.py

# 뮤테이션 게이트 E2E — 별도 프로세스 HTTP SUT를 실제로 띄워 검증 (JDK 필요)
# Docker가 있으면 컨테이너 반영 경로까지 검증하고, 없으면 자동 skip한다
python3 skills/assess-mutation/selftest.py
python3 skills/assess-mutation/selftest.py --no-docker   # Docker 케이스 생략
```

### Fixture 프로젝트

| Fixture | 프레임워크 | ORM | 빌드 |
|---------|-----------|-----|------|
| springboot-mybatis | Spring Boot | MyBatis | Maven |
| springboot-jpa | Spring Boot | JPA | Gradle |
| spring-mybatis | Spring Framework | MyBatis | Maven |
| validate-fixtures | — | — | — |

### 검증 대상 스킬

| 스킬 | 검증 방식 |
|------|----------|
| inspect-stack | JSON 출력에서 framework, build_system, java_version, ORM, RDBMS 검증 |
| dependency-map | Markdown 출력에서 DI 서비스, 테이블, 인터셉터 존재 검증 |
| plan-tests | JSON 출력에서 테스트 케이스 수, 접두사(Happy Path/Invalid Input/Error Path) 검증 |
| find-external-calls | JSON 출력에서 외부 연동 타입/패턴, DI 외부 서비스 검증 |
| inspect-auth | JSON 출력에서 필수 헤더, 인터셉터 수, throw 분기, state checks 검증 |
| prepare-test-env | JSON 출력에서 서버 타입, DB, 빌드 시스템 검증 |
| derive-test-data | JSON 출력에서 테이블/컬럼 추출 검증 (MyBatis/JPA 모드) |
| check-test-code | 올바른 테스트 → PASS, 위반 테스트 → FAIL + 구체적 위반 항목 검증 |

이 저장소에는 CI 워크플로가 포함되어 있지 않으므로, `skills/` 또는 `tests/` 변경 시 위 명령을 로컬에서 실행해 검증합니다.

---

## 샘플 산출물

`examples/` 폴더에 BBTG가 실제 프로젝트에서 생성한 산출물 예시가 포함되어 있습니다. 전화번호 유효성 검증 API(`POST /user/phone/check`)를 대상으로 파이프라인 전체를 실행한 결과물입니다. (식별자·패키지·호스트명은 범용 명칭으로 치환되어 있습니다.)

```
examples/
├── .bbtg/artifacts/          # 스킬 산출물 (의존성 트리, 테스트 플랜, 인증 분석 등)
├── docker/                      # Docker 환경 (Dockerfile, docker-compose.yml, DDL)
└── src/test/
    ├── java/.../SamplePhoneCheckControllerBlackBoxTest.java
    └── resources/
        ├── sql/user-phone-check-setup.sql, user-phone-check-teardown.sql
        └── wiremock/user-phone-check-*.json
```

JaCoCo 커버리지 리포트(`build/reports/server-coverage/`)는 파이프라인 실행 시 대상 프로젝트에서 생성됩니다.

`tests/` 폴더의 각 픽스처 프로젝트(`tests/<fixture>/.bbtg/artifacts/`)에도 분석 스킬 산출물 예시가 있습니다.

---

<sub>License: Apache-2.0</sub>
