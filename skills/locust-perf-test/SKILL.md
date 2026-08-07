---
name: locust-perf-test
description: Generates Locust Python load testing scripts for AWS Distributed Load Testing (DLT). Use when the user wants to create performance or load tests using Locust, needs to test API endpoints under load with Python-based scripts, or wants to upload a Locust test package to AWS DLT. Supports sequential task sets, per-user authentication (JWT, API Key, Basic, OAuth2), CSV test data, and teardown via event listeners.
compatibility: Requires Python 3.8+. Install dependencies with pip install -r requirements.txt. Optionally requires bzt (Taurus) for script validation.
metadata:
  version: "1.0.0"
  author: agent-skills
allowed-tools: Bash, Read, Write
---

## Overview

이 스킬은 [AWS Distributed Load Testing on AWS](https://aws.amazon.com/solutions/implementations/distributed-load-testing-on-aws/) 에 업로드하여 사용할 수 있는 **Locust (.py) 성능 테스트 스크립트**를 자동으로 생성합니다.

사용자와 대화하여 정보를 수집한 후, `build_locust_script.py`를 실행하여 AWS DLT에서 실행 가능한 Locust 스크립트와 패키지(ZIP)를 생성합니다.

### 생성 결과물
- `output/<test_name>/locustfile.py` — Locust 테스트 스크립트
- `output/<test_name>/data/<csv_file>` — 테스트 데이터 파일 (필요 시)
- `output/<test_name>_locust.zip` — AWS DLT 업로드용 패키지
- `output/<test_name>_config.json` — 재사용 가능한 설정 파일

---

## Prerequisites

- Python 3.8+

```bash
cd locust-perf-test
pip install -r requirements.txt
```

---

## AI Agent Instructions

이 스킬이 호출되면, 아래 단계별 질문을 통해 정보를 수집하고 `build_locust_script.py`를 실행합니다.
**[필수]** 항목은 반드시 수집해야 하며, **[선택]** 항목은 사용자가 "없음"이라 답하면 기본값 또는 생략으로 처리합니다.

---

## Step 1: [필수] 기본 테스트 설정

다음 정보를 반드시 수집하세요:

```
1. 테스트 이름은 무엇인가요? (예: user-login-flow, checkout-process)
2. 테스트 대상 Base URL은 무엇인가요? (예: https://api.example.com)
3. 공통 Request Headers를 알려주세요. (예: Content-Type: application/json)
   → 없으면 "없음"
4. 공통 Query Parameters를 알려주세요. (예: version=v1&locale=ko)
   → 없으면 "없음"
5. 기본 Request Body 구조를 알려주세요. (JSON 형태)
   → 없으면 "없음"
```

선택 입력 (기본값 제공):
```
6. 최대 동시 사용자 수 (기본값: 100)
7. 사용자 증가 속도 (spawn-rate, 초당 증가, 기본값: 10)
8. 테스트 지속 시간 (기본값: 5m)
9. Wait time 최솟값 초 (기본값: 1)
10. Wait time 최댓값 초 (기본값: 3)
```

---

## Step 2: [선택] 인증/보안 설정

```
API 인증 방식을 알려주세요. 없으면 "없음":

1) 없음 (Anonymous) ← 기본
2) JWT / Bearer Token
3) API Key
4) Basic Authentication
5) OAuth2 Client Credentials
```

---

## Step 3: [선택] 비즈니스 플로우 (API 순차 실행)

```
SequentialTaskSet으로 API 호출 순서를 정의합니다.
없으면 "없음" (기본: 단일 API 1회 호출)

각 단계:
- 단계 이름
- HTTP 메서드
- 엔드포인트 경로
- 기대 HTTP 상태코드 (기본: 200)
- Request Body JSON (POST/PUT 시)
- 응답값 추출 변수 (다음 단계 사용 시)
- Think time 초 (기본: 1)
```

---

## Step 4: [선택] 테스트 데이터

```
외부 CSV 파일로 테스트 데이터를 제공하시겠습니까? (없으면 "없음")

[y 선택 시]
1. CSV 파일명 (예: users.csv)
2. CSV 컬럼 목록 (예: username,password)
3. 데이터 선택 방식: sequential / random
```

---

## Step 5: [선택] 테스트 종료 후 처리 (Teardown)

```
테스트 완료 후 데이터 정리/DB 원복이 필요한가요? (없으면 "없음")

Locust의 @events.test_stop 리스너로 구현됩니다.

[y 선택 시]
1. 정리 작업 설명
2. 정리 API 단계 정의
```

---

## Step 6: 스크립트 생성 실행

```bash
# 대화형 모드
python "$CLAUDE_PLUGIN_ROOT"/skills/locust-perf-test/build_locust_script.py

# 설정 파일 재사용
python "$CLAUDE_PLUGIN_ROOT"/skills/locust-perf-test/build_locust_script.py --config output/<test_name>_config.json

# 출력 디렉토리 지정
python "$CLAUDE_PLUGIN_ROOT"/skills/locust-perf-test/build_locust_script.py --output ./my-tests
```

---

## Step 7: Taurus 검증

```bash
bzt output/<test_name>/locustfile.py \
  -o execution.concurrency=1 \
  -o execution.hold-for=10s
```

---

## AWS DLT 업로드 방법

1. AWS Console → DLT 솔루션 접속
2. "Create Test" 클릭
3. "Script" 탭 → "Locust" 엔진 선택
4. ZIP 파일 업로드: `output/<test_name>_locust.zip`
5. 환경변수 설정 후 테스트 실행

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

- **순차 실행**: `SequentialTaskSet`으로 API 호출 순서 보장
- **외부 데이터**: 모듈 레벨 CSV 로드 (상대 경로 `./data/` 사용)
- **인증**: `on_start()`에서 인증 처리 (VU별)
- **Teardown**: `@events.test_stop` 리스너로 테스트 종료 후 처리
- **catch_response**: 상세한 오류 추적을 위해 context manager 패턴 사용

---

## 관련 스킬

- `k6-perf-test` — K6 (.js) 성능 테스트 스크립트 생성
- `jmeter-perf-test` — Apache JMeter (.jmx) 성능 테스트 스크립트 생성
