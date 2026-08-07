---
name: k6-perf-test
description: Generates K6 JavaScript load testing scripts for AWS Distributed Load Testing (DLT). Use when the user wants to create performance or load tests using K6, needs to test API endpoints under load, or wants to upload a K6 test package to AWS DLT. Supports multi-step business flows, authentication (JWT, API Key, Basic, OAuth2), CSV test data, and teardown cleanup.
compatibility: Requires Python 3.8+. Install dependencies with pip install -r requirements.txt. Optionally requires bzt (Taurus) for script validation.
metadata:
  version: "1.0.0"
  author: agent-skills
allowed-tools: Bash, Read, Write
---

## Overview

이 스킬은 [AWS Distributed Load Testing on AWS](https://aws.amazon.com/solutions/implementations/distributed-load-testing-on-aws/) 에 업로드하여 사용할 수 있는 **K6 (.js) 성능 테스트 스크립트**를 자동으로 생성합니다.

사용자와 대화하여 정보를 수집한 후, `build_k6_script.py`를 실행하여 AWS DLT에서 실행 가능한 K6 스크립트와 패키지(ZIP)를 생성합니다.

### 생성 결과물
- `output/<test_name>/<test_name>.js` — K6 테스트 스크립트
- `output/<test_name>/data/<csv_file>` — 테스트 데이터 파일 (필요 시)
- `output/<test_name>_k6.zip` — AWS DLT 업로드용 패키지
- `output/<test_name>_config.json` — 재사용 가능한 설정 파일

---

## Prerequisites

- Python 3.8+

```bash
cd k6-perf-test
pip install -r requirements.txt
```

---

## AI Agent Instructions

이 스킬이 호출되면, 아래 단계별 질문을 통해 정보를 수집하고 `build_k6_script.py`를 실행합니다.
**[필수]** 항목은 반드시 수집해야 하며, **[선택]** 항목은 사용자가 "없음"이라 답하면 기본값 또는 생략으로 처리합니다.

---

## Step 1: [필수] 기본 테스트 설정

다음 정보를 반드시 수집하세요:

```
1. 테스트 이름은 무엇인가요? (예: user-login-flow, checkout-process)
2. 테스트 대상 Base URL은 무엇인가요? (예: https://api.example.com)
3. 공통 Request Headers를 알려주세요. (예: Content-Type: application/json, Accept: application/json)
   → 여러 개면 줄바꿈으로 구분. 없으면 "없음"
4. 공통 Query Parameters를 알려주세요. (예: version=v1&locale=ko)
   → 없으면 "없음"
5. 기본 Request Body 구조를 알려주세요. (JSON 형태)
   → 없으면 "없음"
```

다음은 기본값이 있는 선택 입력입니다 (모르면 Enter/생략 가능):
```
6. 최대 동시 가상 사용자(VU) 수 (기본값: 100)
7. Ramp-up 시간 (기본값: 30s)
8. Steady state 유지 시간 (기본값: 5m)
9. Ramp-down 시간 (기본값: 30s)
10. P95 응답시간 임계값 ms (기본값: 2000)
11. 허용 오류율 0~1 (기본값: 0.01)
```

---

## Step 2: [선택] 인증/보안 설정

```
API 인증 방식을 알려주세요. 없으면 "없음"으로 답해주세요.

선택지:
1) 없음 (Anonymous) ← 기본
2) JWT / Bearer Token — 로그인 API로 토큰 발급
3) API Key — 헤더에 고정 키 포함
4) Basic Authentication
5) OAuth2 Client Credentials
```

[JWT 선택 시 추가 질문]
```
- 로그인 엔드포인트: (예: /api/auth/login)
- 응답에서 토큰 JSON 경로: (예: data.token)
- 토큰 접두사: (기본값: Bearer)
```

[API Key 선택 시]
```
- API 키 헤더명: (예: X-API-Key)
```

[OAuth2 선택 시]
```
- Token URL: (예: https://auth.example.com/oauth/token)
- Client ID 환경변수명: (기본값: OAUTH_CLIENT_ID)
- Client Secret 환경변수명: (기본값: OAUTH_CLIENT_SECRET)
```

> 실제 인증 정보는 스크립트에 하드코딩하지 않고 환경변수로 주입합니다.

---

## Step 3: [선택] 비즈니스 플로우 (API 순차 실행)

```
성능 테스트 시나리오를 구성하는 API 호출 순서를 정의합니다.
없으면 "없음"으로 답해주세요. (기본: 단일 API 1회 호출)

예시 (쇼핑몰 구매 플로우):
1. [GET]  /api/products      → 상품 목록 조회 (200)
2. [GET]  /api/products/{id} → 상품 상세 조회 (200)
3. [POST] /api/cart          → 장바구니 추가  (201)
4. [POST] /api/orders        → 주문 생성     (201) → orderId 추출
5. [GET]  /api/orders/{id}   → 주문 확인     (200)

각 단계:
- 단계 이름
- HTTP 메서드 (GET/POST/PUT/PATCH/DELETE)
- 엔드포인트 경로
- 기대 HTTP 상태코드 (기본: 200)
- Request Body JSON (POST/PUT 시)
- 응답값 추출 변수 (예: orderId = data.id) — 다음 단계에서 사용
- Think time 초 (기본: 1)
```

---

## Step 4: [선택] 테스트 데이터

```
외부 CSV 파일로 테스트 데이터를 제공하시겠습니까?
없으면 "없음"으로 답해주세요.

예시 사용 케이스:
- 여러 사용자 계정으로 동시 테스트
- 다양한 상품 ID로 테스트

[y 선택 시 추가 질문]
1. CSV 파일명 (예: users.csv)
2. CSV 컬럼 목록 (예: username,password,productId)
3. 데이터 선택 방식: sequential(순차) / random(무작위)
```

생성되는 CSV 예시:
```csv
username,password,productId
testuser1,pass123,PROD001
testuser2,pass456,PROD002
```

---

## Step 5: [선택] 테스트 종료 후 처리 (Teardown)

```
테스트 완료 후 데이터 정리나 DB 원복이 필요한가요?
없으면 "없음"으로 답해주세요.

예시:
- 테스트 중 생성된 주문/사용자 데이터 삭제
- 테스트 DB 원복 API 호출

[y 선택 시]
1. 정리 작업 설명
2. 정리 API 단계 정의:
   - HTTP 메서드 + 엔드포인트
   - Request Body (필요 시)
```

---

## Step 6: 스크립트 생성 실행

수집된 정보를 JSON으로 구성하고 생성기를 실행하세요:

```bash
# 대화형 모드
python "$CLAUDE_PLUGIN_ROOT"/skills/k6-perf-test/build_k6_script.py

# 설정 파일 재사용
python "$CLAUDE_PLUGIN_ROOT"/skills/k6-perf-test/build_k6_script.py --config output/<test_name>_config.json

# 출력 디렉토리 지정
python "$CLAUDE_PLUGIN_ROOT"/skills/k6-perf-test/build_k6_script.py --output ./my-tests
```

---

## Step 7: Taurus 검증

생성 후 자동으로 Taurus를 통한 검증이 실행됩니다:

```bash
bzt output/<test_name>/<test_name>.js \
  -o execution.concurrency=1 \
  -o execution.hold-for=10s
```

---

## AWS DLT 업로드 방법

1. AWS Console → DLT 솔루션 접속
2. "Create Test" 클릭
3. "Script" 탭 → "K6" 엔진 선택
4. ZIP 파일 업로드: `output/<test_name>_k6.zip`
5. 환경변수 설정 후 테스트 실행

---

## 환경변수 설정

| 변수명 | 설명 | 예시 |
|--------|------|------|
| `BASE_URL` | 테스트 대상 URL | `https://api.prod.example.com` |
| `AUTH_USERNAME` | 인증 사용자명 | `testuser@example.com` |
| `AUTH_PASSWORD` | 인증 비밀번호 | `securepass` |
| `API_KEY` | API 키 | `sk-xxxx` |
| `OAUTH_CLIENT_ID` | OAuth2 Client ID | `my-client-id` |
| `OAUTH_CLIENT_SECRET` | OAuth2 Client Secret | `my-secret` |

---

## 생성 스크립트 특징

- **순차 실행**: `group()`으로 비즈니스 플로우 단계 순서 보장
- **외부 데이터**: `SharedArray` + `papaparse`로 CSV 로드
- **동적 인증**: `setup()`에서 토큰 발급, 모든 VU에서 공유
- **커스텀 메트릭**: Counter/Rate/Trend로 상세 성능 측정
- **Teardown**: 테스트 종료 후 자동 데이터 정리
- **상대 경로**: `./data/<filename>` 사용 (AWS DLT 호환)
- **환경변수**: 민감 정보는 `__ENV.VAR_NAME` 참조

---

## 관련 스킬

- `locust-perf-test` — Python 기반 Locust 성능 테스트 스크립트 생성
- `jmeter-perf-test` — Apache JMeter (.jmx) 성능 테스트 스크립트 생성
