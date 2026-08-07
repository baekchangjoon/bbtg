---
name: test-migration
description: Use ONLY when the user explicitly asks to migrate existing black-box tests to another branch's changes (typically via the /bbtg:migrate command). Classifies git diff changes into 5 categories (controller, external integration, config, service/mapper, build/infra) and systematically updates affected tests.
---

# BBTG-MIGRATE — 블랙박스 테스트 마이그레이션 가이드

> 기존 브랜치(`test/make-integration-tc`)의 블랙박스 테스트를 `feature/jdk21-springboot` 브랜치의 변경사항에 맞게 마이그레이션한다.
> 이 스킬은 `/bbtg:migrate` 커맨드로 실행한다.

## 🎯 목적

코드 변경(브랜치 간 diff)을 구조적으로 분석하여, 기존 블랙박스 테스트가 깨질 수 있는 지점을 탐지하고 테스트 코드를 수정한다.

## 📌 핵심 원칙

1. **기존 testing.md의 모든 원칙을 계승한다** — 내부 클래스 import 금지, 순수 HTTP 테스트, WireMock만 사용, 직접 JDBC 등
2. **블랙박스 테스트는 HTTP 인터페이스만 검증한다** — 내부 패키지 변경, 어노테이션 변경, DTO 클래스명 변경은 테스트에 직접 영향 없음
3. **변경 영향도를 5개 카테고리로 분류하여 체계적으로 처리한다**
4. **기존 테스트의 시나리오(NTC/VTC/ATC)와 @DisplayName은 그대로 유지한다**

---

## 🔍 마이그레이션 파이프라인

### Step M-0: Git Diff 기반 변경점 추출

```bash
# 프로젝트 루트에서 실행
git diff test/make-integration-tc..origin/feature/jdk21-springboot --stat
git diff test/make-integration-tc..origin/feature/jdk21-springboot -- src/main/java/
```

변경 파일을 다음 카테고리로 분류한다:

| 카테고리 | 패턴 | 테스트 영향도 |
|---------|------|-------------|
| A. 컨트롤러 | `**/controller/*.java` | ⚠️ 엔드포인트 URL, 파라미터, 응답 구조 변경 가능 |
| B. 외부 연동 | `**/external/**`, `**/adapter/**` | ⚠️ WireMock 스텁 URL/응답 변경 가능 |
| C. 설정/프로퍼티 | `**/application*.properties`, `**/config/**` | ⚠️ DB URL, 외부 API URL, 암호화 키 변경 가능 |
| D. 서비스/매퍼 | `**/service/**`, `**/mapper/**`, `**/vo/**` | 🟢 블랙박스 테스트에 직접 영향 없음 (내부 구현) |
| E. 빌드/인프라 | `pom.xml→build.gradle`, `Dockerfile` | ⚠️ 테스트 실행 환경 변경 |

### Step M-1: 카테고리별 영향도 분석

#### A. 컨트롤러 변경 분석 (가장 중요)

각 변경된 컨트롤러에 대해 다음을 확인한다:

```bash
# 특정 컨트롤러의 diff 확인
git diff test/make-integration-tc..origin/feature/jdk21-springboot -- \
  "src/main/java/**/controller/SamplePhoneCheckController.java"
```

**확인 항목 체크리스트**:

| # | 확인 항목 | 변경 시 테스트 수정 필요 | 확인 방법 |
|---|---------|----------------------|---------|
| 1 | `@RequestMapping`/`@PostMapping` URL 경로 | ✅ 엔드포인트 상수 변경 | diff에서 어노테이션 값 비교 |
| 2 | HTTP 메서드 (GET→POST 등) | ✅ RestAssured 호출 메서드 변경 | diff에서 어노테이션 타입 비교 |
| 3 | Content-Type (form→json 등) | ✅ RestAssured contentType 변경 | 신규 컨트롤러의 `consumes` 속성 확인 |
| 4 | 응답 JSON 필드명 | ✅ body assertion 변경 | 신규 응답 DTO의 `@JsonProperty` 확인 |
| 5 | HTTP 상태 코드 | ✅ statusCode assertion 변경 | ExceptionResolver 변경 확인 |
| 6 | 에러 코드 체계 | ✅ ResultCode assertion 변경 | 컨트롤러 내 resultCode 값 비교 |
| 7 | 파라미터명 변경 | ✅ 요청 파라미터명 변경 | Request DTO 필드명 확인 |
| 8 | 어노테이션만 변경 (`@Controller`→`@RestController`) | ❌ 영향 없음 | - |
| 9 | 내부 DTO 클래스명 변경 | ❌ 영향 없음 (블랙박스) | - |
| 10 | Swagger 어노테이션 추가 | ❌ 영향 없음 | - |

#### B. 외부 연동 변경 분석

```bash
git diff test/make-integration-tc..origin/feature/jdk21-springboot -- \
  "src/main/java/**/external/**" "src/main/java/**/adapter/**"
```

**확인 항목**:

| # | 확인 항목 | 변경 시 테스트 수정 필요 |
|---|---------|----------------------|
| 1 | 외부 API 호출 URL 경로 변경 | ✅ WireMock 스텁 JSON의 `urlPath` 수정 |
| 2 | 외부 API 요청 헤더/바디 변경 | ✅ WireMock 스텁 JSON의 `request` 수정 |
| 3 | 외부 API 응답 파싱 로직 변경 | ✅ WireMock 스텁 JSON의 `response.jsonBody` 수정 |
| 4 | 외부 API URL이 프로퍼티에서 읽는 키 변경 | ✅ docker-compose 환경변수 키 수정 |
| 5 | 패키지 이동만 (`adapter`→`external`) | ❌ 영향 없음 (블랙박스) |

**⚠️ 프로퍼티 기반 URL 변경 주의**:
기존에 `posa_config.properties`에서 읽던 URL이 `PosaProperties` 클래스(Spring Boot `@ConfigurationProperties`)로 변경된 경우,
프로퍼티 키가 바뀔 수 있다. 이 경우 docker-compose의 환경변수도 함께 수정해야 한다.

예시:
```yaml
# 기존 (posa_config.properties 키)
POSA_SELL_COMPLETE_URL: http://wiremock:8080/posa/sellComplete

# 신규 (application-{profile}.properties 키, Spring Boot 방식)
POSA_SELL-COMPLETE_URL: http://wiremock:8080/posa/sellComplete
# 또는 환경변수 오버라이드:
DEMO_EXTERNAL_POSA_SELL_COMPLETE_URL: http://wiremock:8080/posa/sellComplete
```

#### C. 설정/프로퍼티 변경 분석

```bash
git diff test/make-integration-tc..origin/feature/jdk21-springboot -- \
  "src/main/resources*/**" "src/main/java/**/config/**" "src/main/java/**/properties/**"
```

**확인 항목**:

| # | 확인 항목 | 변경 시 테스트 수정 필요 |
|---|---------|----------------------|
| 1 | DB 드라이버 (MariaDB→MySQL) | ✅ JDBC URL 형식 변경 (`jdbc:mariadb://`→`jdbc:mysql://`) |
| 2 | DB 스키마명 변경 | ✅ SQL 픽스처의 테이블 참조 수정 |
| 3 | context-path 변경 | ✅ 테스트의 CONTEXT_PATH 상수 수정 |
| 4 | 암호화 키 변경 | ✅ 테스트의 암호화 헬퍼 메서드 키 수정 |
| 5 | 인터셉터 인증 로직 변경 | ✅ 인증 헤더 값/패턴 수정 |
| 6 | 프로퍼티 파일 구조 변경 (분리→통합) | ❌ 영향 없음 (서버 내부 설정) |

#### D. 서비스/매퍼 변경 (영향 없음)

블랙박스 테스트는 내부 구현에 의존하지 않으므로, 서비스/매퍼/VO 변경은 테스트에 직접 영향을 주지 않는다.
단, MyBatis 매퍼 XML의 테이블명/컬럼명 변경은 SQL 픽스처에 영향을 줄 수 있으므로 확인한다.

```bash
git diff test/make-integration-tc..origin/feature/jdk21-springboot -- \
  "src/main/resources/mapper/**"
```

#### E. 빌드/인프라 변경

| # | 확인 항목 | 변경 시 테스트 수정 필요 |
|---|---------|----------------------|
| 1 | Maven→Gradle | ✅ 테스트 실행 명령어 변경 (`mvn test`→`gradle test`) |
| 2 | 시스템 프로퍼티 전달 방식 | ✅ Gradle task에 systemProperty 설정 |
| 3 | 테스트 의존성 버전 | ✅ REST Assured, WireMock 호환성 확인 |

### Step M-2: 테스트 코드 수정

각 테스트 파일에 대해 다음 순서로 수정한다:

#### 2-1. 인프라 상수 수정

```java
// 기존
private static final String DB_URL = System.getProperty("db.url", "jdbc:mariadb://localhost:3306/DEMO");

// 신규 (MySQL로 변경)
private static final String DB_URL = System.getProperty("db.url", "jdbc:mysql://localhost:3306/DEMO");
```

#### 2-2. 엔드포인트/파라미터 수정 (변경된 경우만)

Step M-1-A의 체크리스트에서 변경이 감지된 항목만 수정한다.

#### 2-3. WireMock 스텁 수정 (변경된 경우만)

Step M-1-B에서 외부 연동 URL이 변경된 경우, 해당 WireMock JSON 파일의 `urlPath`를 수정한다.

#### 2-4. SQL 픽스처 수정

- MariaDB 전용 구문 → MySQL 호환 구문 변환
- `ENGINE=Aria` → `ENGINE=InnoDB`
- `SEQUENCE` → `AUTO_INCREMENT` 또는 별도 시퀀스 테이블
- 테이블명/컬럼명 변경 반영 (매퍼 XML diff 기반)

#### 2-5. 암호화 헬퍼 수정 (변경된 경우만)

```bash
# 암호화 키 변경 확인
git diff test/make-integration-tc..origin/feature/jdk21-springboot -- \
  "src/main/resources*/prop/posa_config.properties" \
  "src/main/resources/application*.properties" \
  "src/main/java/**/properties/PosaProperties.java"
```

### Step M-3: 동등성 검증

마이그레이션 후 다음을 확인한다:

1. **테스트 메서드 수 동일**: 기존과 신규의 `@Test` 메서드 수가 같은지
2. **@DisplayName 동일**: 모든 테스트의 DisplayName이 유지되는지
3. **시나리오 유형 동일**: NTC/VTC/ATC 분류가 유지되는지
4. **@Order 동일**: 실행 순서가 유지되는지

---

## 📋 프로젝트별 변경 매핑 (your-api-project → feature/jdk21-springboot)

### 확정된 변경사항 (모든 테스트에 공통 적용)

| 항목 | 기존 값 | 신규 값 | 테스트 수정 |
|------|--------|--------|-----------|
| DB JDBC URL | `jdbc:mariadb://` | `jdbc:mysql://` | ✅ DB_URL 상수 |
| DB 드라이버 | `org.mariadb.jdbc.Driver` | `com.mysql.cj.jdbc.Driver` | ✅ (드라이버 로딩 코드가 있는 경우) |
| context-path | `/DemoOpenApi` | `/DemoOpenApi` (동일) | ❌ 변경 없음 |
| 응답 JSON 필드 | `Result`, `ResultCode`, `ResultMessage` | 동일 | ❌ 변경 없음 |
| 인증 헤더 | `Api-Id`, `Access-Key`, `Service-Id` | 동일 | ❌ 변경 없음 |
| 엔드포인트 URL | 각 컨트롤러별 | 동일 (확인 필요) | ⚠️ 개별 확인 |

### 프로퍼티 키 변경 매핑

기존 `posa_config.properties` → 신규 `application-{profile}.properties` + `PosaProperties.java`:

```
# 기존 키 → 신규 키 (Spring Boot @ConfigurationProperties 방식)
# PosaProperties 클래스의 필드명을 확인하여 매핑
```

이 매핑은 WireMock 대상 URL을 docker-compose 환경변수로 오버라이드할 때 필요하다.

---

## ⚠️ 주의사항

1. **테스트 본문은 최소 변경**: 블랙박스 테스트 특성상 HTTP 인터페이스가 동일하면 테스트 본문 변경이 불필요
2. **SQL 픽스처 호환성**: MariaDB→MySQL 전환 시 구문 차이 주의 (SEQUENCE, ENGINE 등)
3. **WireMock 스텁 재사용**: 외부 API URL이 변경되지 않았으면 기존 스텁 그대로 사용
4. **암호화 키 일치 확인**: POSA_SECRET, AES_KEY 등이 신규 프로퍼티와 일치하는지 반드시 확인
5. **Gradle 테스트 태스크**: Maven surefire 설정을 Gradle test 태스크로 변환 필요

---

## 🔧 실행 명령어 (마이그레이션 후)

```bash
# Gradle 기반 테스트 실행
./gradlew test \
  -Dserver.url=http://localhost:8080 \
  -Ddb.url=jdbc:mysql://localhost:3306/DEMO \
  -Ddb.username=demo \
  -Ddb.password=demo \
  -Dwiremock.url=http://localhost:9090 \
  --tests "*BlackBoxTest"
```
