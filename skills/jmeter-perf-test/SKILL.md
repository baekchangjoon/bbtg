---
name: jmeter-perf-test
description: Generates Apache JMeter XML test plans (.jmx) for AWS Distributed Load Testing (DLT). Use when the user wants to create performance or load tests using JMeter, needs to test API endpoints under load with JMeter test plans, or wants to upload a JMeter test package to AWS DLT. Supports multi-step HTTP samplers, authentication via setUp ThreadGroup (JWT, API Key, Basic, OAuth2), CSV Data Set Config, and teardown ThreadGroup.
compatibility: Requires Python 3.8+. Install dependencies with pip install -r requirements.txt. JMeter 5.x+ required for running tests (can be managed by bzt/Taurus automatically).
metadata:
  version: "1.0.0"
  author: agent-skills
allowed-tools: Bash, Read, Write
---

## Overview

이 스킬은 [AWS Distributed Load Testing on AWS](https://aws.amazon.com/solutions/implementations/distributed-load-testing-on-aws/) 에 업로드하여 사용할 수 있는 **Apache JMeter (.jmx) 성능 테스트 스크립트**를 자동으로 생성합니다.

사용자와 대화하여 정보를 수집한 후, `build_jmeter_plan.py`를 실행하여 AWS DLT에서 실행 가능한 JMeter .jmx 파일과 패키지(ZIP)를 생성합니다.

### 생성 결과물
- `output/<test_name>/<test_name>.jmx` — JMeter 테스트 플랜 파일
- `output/<test_name>/data/<csv_file>` — 테스트 데이터 파일 (필요 시)
- `output/<test_name>_jmeter.zip` — AWS DLT 업로드용 패키지
- `output/<test_name>_config.json` — 재사용 가능한 설정 파일

---

## Prerequisites

- Python 3.8+
- JMeter 5.x+ (Taurus가 자동 관리 가능)

```bash
cd jmeter-perf-test
pip install -r requirements.txt
```

---

## AI Agent Instructions

이 스킬이 호출되면, 아래 단계별 질문으로 정보를 수집하고 `build_jmeter_plan.py`를 실행합니다.
**[필수]** 항목은 반드시 수집해야 하며, **[선택]** 항목은 없으면 기본값 또는 생략 처리합니다.

---

## Step 1: [필수] 기본 테스트 설정

```
1. 테스트 이름 (예: user-login-flow)
2. 테스트 대상 Base URL (예: https://api.example.com)
3. 공통 Request Headers (예: Content-Type: application/json) — 없으면 "없음"
4. 공통 Query Parameters (예: version=v1) — 없으면 "없음"
5. 기본 Request Body JSON — 없으면 "없음"
```

선택 입력 (기본값 있음):
```
6. 스레드(사용자) 수 (기본값: 100)
7. Ramp-up 시간 초 (기본값: 30)
8. Loop count — -1은 무한 반복 (기본값: -1)
9. 테스트 지속 시간 초 (기본값: 300 = 5분)
10. P95 응답시간 임계값 ms (기본값: 2000)
```

---

## Step 2: [선택] 인증/보안 설정

```
1) 없음 (Anonymous) ← 기본
2) JWT / Bearer Token — setUp ThreadGroup에서 토큰 발급
3) API Key — HTTP Header Manager에 추가
4) Basic Authentication
5) OAuth2 Client Credentials
```

JWT 선택 시 setUp ThreadGroup이 생성되어:
- HTTP Sampler로 로그인 API 호출
- JSON Extractor로 토큰 추출
- BeanShell PostProcessor로 JMeter 전역 변수에 저장

---

## Step 3: [선택] 비즈니스 플로우

```
JMeter ThreadGroup 내 HTTP Sampler 순서를 정의합니다.
없으면 "없음" (기본: 단일 HTTP Sampler 1개)

각 단계:
- 단계 이름
- HTTP 메서드
- 엔드포인트 경로
- 기대 상태코드 (기본: 200)
- Request Body JSON (POST/PUT 시)
- 응답값 추출 (JSON Extractor 변수명)
- Think time 밀리초 (기본: 1000ms)
```

---

## Step 4: [선택] 테스트 데이터

```
CSV Data Set Config로 외부 데이터를 로드합니다.
없으면 "없음"

[y 선택 시]
- CSV 파일명 (예: users.csv)
- CSV 컬럼 목록 (예: username,password)
- 공유 방식: all threads (기본) / each thread
```

---

## Step 5: [선택] Teardown

```
tearDown ThreadGroup으로 테스트 종료 후 처리합니다.
없으면 "없음"

[y 선택 시]
- 정리 작업 설명
- 정리 API 단계 정의
```

---

## Step 6: 스크립트 생성 실행

```bash
# 대화형 모드
python "$CLAUDE_PLUGIN_ROOT"/skills/jmeter-perf-test/build_jmeter_plan.py

# 설정 파일 재사용
python "$CLAUDE_PLUGIN_ROOT"/skills/jmeter-perf-test/build_jmeter_plan.py --config output/<test_name>_config.json

# 출력 디렉토리 지정
python "$CLAUDE_PLUGIN_ROOT"/skills/jmeter-perf-test/build_jmeter_plan.py --output ./my-tests
```

---

## Step 7: Taurus 검증

```bash
bzt output/<test_name>/<test_name>.jmx \
  -o execution.concurrency=1 \
  -o execution.hold-for=10s
```

---

## AWS DLT 업로드 방법

1. AWS Console → DLT 솔루션 접속
2. "Create Test" 클릭
3. "Script" 탭 → "JMeter" 엔진 선택
4. ZIP 파일 업로드: `output/<test_name>_jmeter.zip`
5. 환경변수 설정 후 테스트 실행

---

## JMeter 테스트 플랜 구조

```
TestPlan
├── setUp ThreadGroup          ← 인증 토큰 발급 (JWT/OAuth2 시)
│   └── HTTP Sampler (login)
│   └── JSON Extractor (token)
│   └── BeanShell PostProcessor
│
├── ThreadGroup (main)
│   ├── HTTP Request Defaults  ← Base URL 설정
│   ├── HTTP Header Manager    ← 공통 헤더 + 인증 헤더
│   ├── CSV Data Set Config    ← 테스트 데이터 (선택)
│   └── [각 API 단계]
│       ├── HTTP Sampler
│       ├── Response Assertion
│       ├── JSON Extractor     ← 응답값 추출 (선택)
│       └── Constant Timer     ← Think time
│
├── tearDown ThreadGroup       ← 후처리 (선택)
│   └── HTTP Sampler (cleanup)
│
├── ResultCollector (Summary)
└── ResultCollector (View Results Tree)
```

---

## 환경변수 설정

| 변수명 | 설명 |
|--------|------|
| `BASE_URL` | 테스트 대상 URL |
| `AUTH_USERNAME` | 인증 사용자명 |
| `AUTH_PASSWORD` | 인증 비밀번호 |
| `API_KEY` | API 키 |
| `OAUTH_CLIENT_ID` | OAuth2 Client ID |
| `OAUTH_CLIENT_SECRET` | OAuth2 Client Secret |

---

## 생성 스크립트 특징

- **순차 실행**: ThreadGroup 내 HTTP Sampler가 순서대로 실행
- **외부 데이터**: CSV Data Set Config로 `./data/<filename>` 상대 경로 사용
- **토큰 공유**: setUp ThreadGroup에서 토큰 발급 → `__P(token)` 전역 변수
- **응답 검증**: Response Assertion으로 상태코드 검증
- **변수 추출**: JSON Extractor로 응답값 추출 및 다음 단계 전달
- **Teardown**: tearDown ThreadGroup으로 테스트 종료 후 자동 실행

---

## 관련 스킬

- `k6-perf-test` — K6 (.js) 성능 테스트 스크립트 생성
- `locust-perf-test` — Python 기반 Locust 성능 테스트 스크립트 생성
