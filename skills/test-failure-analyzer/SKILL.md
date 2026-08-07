---
name: test-failure-analyzer
description: Jira 미분석 티켓 조회 → GitHub 아티팩트 다운로드 → 실패 데이터 수집 → 근본 원인 분석 → Jira 댓글 추가까지 테스트 실패 분석 전체 파이프라인을 수행합니다.
---

# test-failure-analyzer 스킬

CI 파이프라인이 자동 생성한 Jira 티켓을 조회하고, GitHub Actions 아티팩트를 다운로드하여
실패 데이터를 수집한 뒤, 에이전트가 근본 원인을 분석하고 Jira 티켓에 댓글로 첨부하는 통합 스킬입니다.

스킬은 데이터 수집만 담당하고, 에이전트가 근본 원인을 판단합니다.

## 사용법

### 파이프라인 실행 (권장)

미분석 티켓 전체를 한 번에 처리합니다 (list-todo → download → collect 자동 수행).

```bash
# 미분석 티켓 전체 처리
python3 "$CLAUDE_PLUGIN_ROOT"/skills/test-failure-analyzer/test_failure_analyzer.py analyze-all

# 특정 이슈만 처리
python3 "$CLAUDE_PLUGIN_ROOT"/skills/test-failure-analyzer/test_failure_analyzer.py analyze-all --issue-key CMIGTF-2015

# 최대 조회 수 지정
python3 "$CLAUDE_PLUGIN_ROOT"/skills/test-failure-analyzer/test_failure_analyzer.py analyze-all --max-results 5
```

### 개별 커맨드

각 단계를 개별적으로 실행할 수도 있습니다.

```bash
# 1. 미분석 티켓 조회
python3 "$CLAUDE_PLUGIN_ROOT"/skills/test-failure-analyzer/test_failure_analyzer.py list-todo
python3 "$CLAUDE_PLUGIN_ROOT"/skills/test-failure-analyzer/test_failure_analyzer.py list-todo --max-results 10

# 2. 아티팩트 다운로드
python3 "$CLAUDE_PLUGIN_ROOT"/skills/test-failure-analyzer/test_failure_analyzer.py download --repo your-org/your-api-project --run-id 24874109760
python3 "$CLAUDE_PLUGIN_ROOT"/skills/test-failure-analyzer/test_failure_analyzer.py download --repo your-org/your-api-project  # 최신 실패 run
python3 "$CLAUDE_PLUGIN_ROOT"/skills/test-failure-analyzer/test_failure_analyzer.py download --repo your-org/your-api-project --pr 36

# 3. 실패 데이터 수집 (JUnit XML + 앱 로그 + git diff)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/test-failure-analyzer/test_failure_analyzer.py analyze .github/workflows/test-report-24874109760
python3 "$CLAUDE_PLUGIN_ROOT"/skills/test-failure-analyzer/test_failure_analyzer.py analyze .github/workflows/test-report-24874109760 --git-log-count 20

# 4. Jira 티켓에 분석 결과 댓글 추가
python3 "$CLAUDE_PLUGIN_ROOT"/skills/test-failure-analyzer/test_failure_analyzer.py update --issue-key CMIGTF-2015 --analysis-json /tmp/analysis-enriched.json
```

## 워크플로우

### 1. 데이터 수집 (스킬 — `analyze-all` 커맨드)

`analyze-all` 커맨드가 아래를 자동으로 수행합니다:

1. **Jira 미분석 티켓 조회**: CMIGTF 보드에서 CI가 자동 생성한 미분석 티켓을 검색
2. **description 파싱**: 각 티켓의 ADF description에서 repo, run_id, PR, branch 등을 자동 추출
3. **run_id별 그룹핑**: 동일한 run_id를 가진 티켓들을 그룹핑하여 아티팩트를 한 번만 다운로드
4. **아티팩트 다운로드**: GitHub API로 test-report 아티팩트를 다운로드하여 `.github/workflows/test-report-{run_id}`에 저장
5. **실패 데이터 수집**: JUnit XML 파싱, 앱 로그 분석, git diff 수집

**검색 조건 (JQL):**
```
project = CMIGTF AND status = "할 일" AND labels = "api-test" AND labels = "auto-generated"
```

**출력 JSON:**
```json
{
  "tickets": [
    {
      "key": "CMIGTF-2015",
      "summary": "[자동화테스트][your-api-project] VTC_sellComplete_cpnIdEmpty...",
      "repo": "your-org/your-api-project",
      "run_id": "24874109760",
      "pr_number": "36",
      "branch": "feature/framework",
      "artifact_dir": ".github/workflows/test-report-24874109760",
      "analysis": {
        "summary": {"total": 481, "passed": 480, "failed": 1, "errors": 0, "skipped": 0},
        "failures": [
          {
            "class": "CouponEnablerAPICallControllerBlackBoxTest",
            "test": "VTC_sellComplete_cpnIdEmpty",
            "message": "Expected status code <500> but was <200>.",
            "expected": "500",
            "actual": "200"
          }
        ],
        "app_errors": ["ERROR ...", "WARN ..."],
        "source_commits": [
          {
            "hash": "abc7e9f",
            "author": "홍길동",
            "message": "refactor: 검증 로직 변경",
            "related_files": ["src/main/.../Controller.java"],
            "diffs": [{"file": "...", "diff": "..."}]
          }
        ]
      }
    }
  ]
}
```

**수집 항목 상세:**
- `failures`: JUnit XML에서 추출한 실패 테스트 목록 (클래스, 테스트명, 에러 메시지, 기대값/실제값, 소스 위치)
- `app_errors`: app.log에서 추출한 ERROR/WARN/Exception 로그 (최대 50줄, 중복 제거)
- `source_commits`: 실패 컨트롤러를 변경한 최근 커밋 + 각 커밋의 파일별 diff (최대 2000자/파일)
- `recent_commits`: 최근 git 커밋 이력 (기본 10개)
- `related_commits`: 실패 테스트와 관련된 파일을 변경한 커밋

### 2. 근본 원인 분석 (에이전트)

에이전트는 1단계의 수집 데이터를 기반으로 근본 원인을 판단합니다.

#### 2-1. Git diff 기반 원인 커밋 탐색 (1차)

`source_commits`의 diff를 **최근 커밋부터** 순서대로 읽으면서:

1. 각 커밋의 diff에서 실패 테스트의 기대값/실제값 불일치를 설명할 수 있는 코드 변경을 찾는다
2. 단순 변수 선언 변경, 로그 추가 등은 원인이 아닐 가능성이 높다
3. 검증 로직 변경 (함수 호출 파라미터 변경, 조건문 삭제 등)이 진짜 원인이다
4. 여러 커밋이 연쇄적으로 관련된 경우, 최초로 문제를 일으킨 커밋을 원인으로 지목한다

#### 2-2. 소스/테스트 코드 직접 분석 (2차 — diff에서 원인을 못 찾은 경우)

diff에서 비즈니스 로직 변경이 없거나 원인 커밋을 특정할 수 없으면, 소스 코드와 테스트 코드를 직접 읽고 판단한다.

**소스 코드 문제인지 판단:**
1. 테스트가 기대하는 응답(status code, body)이 API 스펙/요구사항에 맞는지 확인
2. 소스 코드에서 예외 처리 누락(null 체크 없음, try-catch 없음)이 있는지 확인
3. 타입 변환 오류(예: double → int 파싱), 잘못된 SQL 쿼리, 외부 연동 설정 오류 등 확인
4. 소스 코드가 잘못된 경우 → 어떤 파일의 어떤 메서드를 어떻게 수정해야 하는지 구체적으로 제시

**테스트 코드 문제인지 판단:**
1. 테스트의 기대값이 실제 API 스펙과 다른지 확인 (예: 200을 기대하지만 스펙상 400이 맞는 경우)
2. 테스트 데이터(SQL setup, WireMock stub)가 누락되거나 잘못 설정되었는지 확인
3. 테스트 환경 의존성(HTTPS stub, 외부 연동 mock)이 CI에서 제대로 동작하는지 확인
4. 테스트 코드가 잘못된 경우 → 어떤 테스트 파일의 어떤 부분을 어떻게 수정해야 하는지 구체적으로 제시

**분석 결과 구성:**
- `원인 유형`: "소스 코드 버그" / "테스트 코드 오류" / "환경 설정 문제" / "기존 알려진 버그"
- `수정 대상`: 파일 경로 + 메서드명
- `수정 방법`: 구체적인 코드 변경 내용 (변경 전/후)
- `영향 범위`: 이 수정이 다른 테스트나 기능에 미치는 영향

**분석 결과 JSON:**
```json
{
  "root_cause_analysis": {
    "root_cause": "커밋 설명 (한 줄 요약)",
    "cause_type": "소스 코드 버그 / 테스트 코드 오류 / 환경 설정 문제 / 기존 알려진 버그",
    "fix_target": "파일 경로 + 메서드명",
    "cause_commit": "해시 (짧은 해시)",
    "cause_full_hash": "전체 커밋 해시 (링크 생성용)",
    "cause_author": "작성자",
    "cause_detail": "상세 설명 (여러 줄 가능)\n줄바꿈으로 구분",
    "code_before": "변경 전 코드",
    "code_after": "변경 후 코드",
    "fix_suggestion": "수정 방법 코드 (변경 후 코드가 어떻게 되어야 하는지)",
    "impact": ["영향 1", "영향 2"]
  }
}
```

### 3. Jira 티켓 댓글 추가 (스킬 — `update` 커맨드)

에이전트가 분석 결과 JSON을 `/tmp/analysis-enriched.json`에 저장한 뒤 `update` 커맨드를 실행합니다.

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/test-failure-analyzer/test_failure_analyzer.py update \
  --issue-key CMIGTF-2015 \
  --analysis-json /tmp/analysis-enriched.json
```

**댓글에 포함되는 내용:**
- 원인 요약 + 원인 유형 + 수정 대상
- 원인 커밋 링크 + 변경자
- 상세 분석 설명
- 변경 전/후 코드 블럭
- 수정 방법 코드
- 변경 영향 bullet list

**댓글 추가 후 자동 수행:**
- 티켓 상태를 "할 일" → "분석 중"으로 전환
- 에픽(CMIGTF-1794)에 연결

## 다건 처리

`list-todo` 또는 `analyze-all`이 여러 티켓을 반환하면, 동일한 `run_id`를 가진 티켓들을 그룹핑합니다.
같은 run_id의 아티팩트는 한 번만 다운로드하고, 각 티켓에 대해 분석 → 댓글 추가를 반복합니다.

## 아티팩트 구조

다운로드된 아티팩트 디렉토리의 예상 구조:
```
.github/workflows/test-report-{run_id}/
├── test-results/test/TEST-*.xml    ← JUnit XML 결과 파일
├── app-logs/app.log                ← 애플리케이션 로그 파일
└── metadata/metadata.json          ← CI 메타데이터 (PR, 브랜치, 커밋 등)
```

`metadata/metadata.json`이 포함되어 있으면 PR 번호, 브랜치, 커밋 등을 자동으로 반영합니다.

## 환경변수

`skills/.env`에 다음 값이 필요합니다:

| 변수 | 용도 |
|------|------|
| `JIRA_BASE_URL` | Jira 서버 URL (기본: https://your-company.atlassian.net) |
| `JIRA_EMAIL` | Jira 계정 이메일 |
| `JIRA_TOKEN` | Jira API 토큰 |
| `GITHUB_TOKEN` | GitHub Personal Access Token (아티팩트 다운로드용) |
