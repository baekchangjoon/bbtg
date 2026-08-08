#!/usr/bin/env python3
"""
테스트 실패 분석 통합 스킬.

Jira 미분석 티켓 조회 → GitHub 아티팩트 다운로드 → 실패 데이터 수집 →
Jira 댓글 추가까지 테스트 실패 분석 전체 파이프라인을 수행합니다.
근본 원인 분석은 에이전트가 수집 데이터를 기반으로 수행합니다.

사용법:
  # 파이프라인 실행 (list-todo → download → collect 자동 수행)
  python3 ci_failure_triage.py analyze-all
  python3 ci_failure_triage.py analyze-all --issue-key CMIGTF-2015

  # 개별 커맨드
  python3 ci_failure_triage.py list-todo
  python3 ci_failure_triage.py download --repo owner/repo --run-id 12345
  python3 ci_failure_triage.py analyze .github/workflows/test-report-12345
  python3 ci_failure_triage.py update --issue-key CMIGTF-2015 --analysis-json /tmp/analysis.json
"""
from __future__ import annotations


import sys
import os
import json
import ssl
import xml.etree.ElementTree as ET
import glob
import re
import subprocess
import argparse
import urllib.request
import urllib.error
import urllib.parse
import base64
import zipfile
import io
from pathlib import Path
from collections import defaultdict


# ── 환경변수 로드 ─────────────────────────────────────────────────────────────

def _load_env() -> dict:
    path = Path(__file__).parent.parent / ".env"
    if not path.exists():
        return {}
    result = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        result[key.strip()] = value.strip().strip('"').strip("'")
    return result


_env = _load_env()

JIRA_BASE_URL = os.environ.get("JIRA_BASE_URL") or _env.get("JIRA_BASE_URL", "https://your-company.atlassian.net")
JIRA_EMAIL = os.environ.get("JIRA_EMAIL") or _env.get("JIRA_EMAIL", "")
JIRA_TOKEN = os.environ.get("JIRA_TOKEN") or _env.get("JIRA_TOKEN", "")
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN") or _env.get("GITHUB_TOKEN", "")

_SSL_CTX = ssl.create_default_context()
_SSL_CTX.check_hostname = False
_SSL_CTX.verify_mode = ssl.CERT_NONE


# ══════════════════════════════════════════════════════════════════════════════
# Jira API
# ══════════════════════════════════════════════════════════════════════════════

def jira_request(method: str, path: str, body: dict = None) -> dict:
    url = f"{JIRA_BASE_URL}/rest/api/3{path}"
    token = base64.b64encode(f"{JIRA_EMAIL}:{JIRA_TOKEN}".encode()).decode()
    headers = {
        "Authorization": f"Basic {token}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    data = json.dumps(body).encode("utf-8") if body else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, context=_SSL_CTX) as resp:
            resp_body = resp.read().decode("utf-8")
            return json.loads(resp_body) if resp_body.strip() else {}
    except urllib.error.HTTPError as e:
        error_body = e.read().decode("utf-8")
        print(f"[ERROR] Jira {e.code} {e.reason}", file=sys.stderr)
        print(error_body, file=sys.stderr)
        sys.exit(1)
    except urllib.error.URLError as e:
        print(f"[ERROR] Jira 네트워크 오류: {e.reason}", file=sys.stderr)
        sys.exit(1)


def jira_search(jql: str) -> list[dict]:
    result = jira_request("GET", f"/search/jql?jql={urllib.parse.quote(jql)}&fields=key,summary,description")
    return result.get("issues", [])


def transition_to_in_progress(issue_key: str):
    """이슈를 '분석 중' 상태로 전환합니다."""
    try:
        transitions = jira_request("GET", f"/issue/{issue_key}/transitions")
        target = None
        for t in transitions.get("transitions", []):
            if t.get("name", "").lower() in ("분석 중",):
                target = t
                break
        if target:
            jira_request("POST", f"/issue/{issue_key}/transitions",
                         {"transition": {"id": target["id"]}})
    except Exception:
        pass


# ══════════════════════════════════════════════════════════════════════════════
# GitHub API
# ══════════════════════════════════════════════════════════════════════════════

def github_api(path: str):
    url = f"https://api.github.com{path}"
    headers = {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, context=_SSL_CTX) as resp:
            content_type = resp.headers.get("Content-Type", "")
            body = resp.read()
            if "json" in content_type:
                return json.loads(body)
            return body
    except urllib.error.HTTPError as e:
        error_body = e.read().decode("utf-8")
        print(f"[ERROR] GitHub {e.code} {e.reason}: {error_body[:500]}", file=sys.stderr)
        sys.exit(1)


def github_download(url: str) -> bytes:
    """GitHub API에서 바이너리 다운로드 (redirect 수동 처리)."""
    headers = {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    opener = urllib.request.build_opener(
        NoRedirect, urllib.request.HTTPSHandler(context=_SSL_CTX))
    req = urllib.request.Request(url, headers=headers)
    try:
        opener.open(req)
    except urllib.error.HTTPError as e:
        if e.code in (301, 302, 303, 307, 308):
            redirect_url = e.headers.get("Location")
            if redirect_url:
                req2 = urllib.request.Request(redirect_url)
                with urllib.request.urlopen(req2, context=_SSL_CTX) as resp:
                    return resp.read()
        error_body = e.read().decode("utf-8")
        print(f"[ERROR] Download failed: {e.code} {e.reason}", file=sys.stderr)
        sys.exit(1)


def find_latest_run(repo: str, pr_number: str = None, status: str = None) -> dict:
    branch = None
    if pr_number:
        try:
            pr_data = github_api(f"/repos/{repo}/pulls/{pr_number}")
            if isinstance(pr_data, dict):
                branch = pr_data.get("head", {}).get("ref", "")
        except Exception:
            pass
    params = "per_page=10"
    if status:
        params += f"&status={status}"
    if branch:
        params += f"&branch={branch}"
    runs = github_api(f"/repos/{repo}/actions/runs?{params}")
    for run in runs.get("workflow_runs", []):
        if "integration" not in run.get("name", "").lower():
            continue
        return run
    return {}


def download_artifact(repo: str, run_id: str, output_dir: str) -> str:
    """특정 run의 test-report 아티팩트를 다운로드합니다."""
    artifacts = github_api(f"/repos/{repo}/actions/runs/{run_id}/artifacts")
    target = None
    for art in artifacts.get("artifacts", []):
        if art["name"].startswith("test-report"):
            target = art
            break
    if not target:
        print(f"[ERROR] test-report 아티팩트를 찾을 수 없습니다 (run_id: {run_id})", file=sys.stderr)
        sys.exit(1)

    artifact_id = target["id"]
    artifact_name = target["name"]
    print(f"[INFO] 다운로드: {artifact_name} (id: {artifact_id}, size: {target['size_in_bytes']} bytes)")

    download_url = f"https://api.github.com/repos/{repo}/actions/artifacts/{artifact_id}/zip"
    zip_data = github_download(download_url)

    dest = os.path.join(output_dir, artifact_name)
    os.makedirs(dest, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(zip_data)) as zf:
        zf.extractall(dest)

    print(f"[INFO] 저장 완료: {dest}")
    return dest


# ══════════════════════════════════════════════════════════════════════════════
# ADF 빌더 헬퍼
# ══════════════════════════════════════════════════════════════════════════════

def adf_heading(text: str, level: int = 3) -> dict:
    return {"type": "heading", "attrs": {"level": level},
            "content": [{"type": "text", "text": text}]}

def adf_rule() -> dict:
    return {"type": "rule"}

def adf_paragraph(text: str, bold: bool = False) -> dict:
    marks = [{"type": "strong"}] if bold else []
    return {"type": "paragraph",
            "content": [{"type": "text", "text": text, **({"marks": marks} if marks else {})}]}

def adf_paragraph_with_link(prefix: str, link_text: str, url: str, suffix: str = "") -> dict:
    content = []
    if prefix:
        content.append({"type": "text", "text": prefix})
    content.append({"type": "text", "text": link_text,
                     "marks": [{"type": "link", "attrs": {"href": url}}]})
    if suffix:
        content.append({"type": "text", "text": suffix})
    return {"type": "paragraph", "content": content}

def adf_code_block(code: str, language: str = "java") -> dict:
    return {"type": "codeBlock", "attrs": {"language": language},
            "content": [{"type": "text", "text": code}]}

def adf_table(headers: list[str], rows: list[list[str]]) -> dict:
    header_cells = [{"type": "tableHeader", "content": [adf_paragraph(h, bold=True)]} for h in headers]
    table_rows = [{"type": "tableRow", "content": header_cells}]
    for row in rows:
        cells = [{"type": "tableCell", "content": [adf_paragraph(cell)]} for cell in row]
        table_rows.append({"type": "tableRow", "content": cells})
    return {"type": "table", "attrs": {"isNumberColumnEnabled": False, "layout": "default"},
            "content": table_rows}

def adf_bullet_list(items: list[str]) -> dict:
    return {"type": "bulletList", "content": [
        {"type": "listItem", "content": [adf_paragraph(item)]} for item in items]}


# ══════════════════════════════════════════════════════════════════════════════
# ADF 파서 (Jira 티켓 description에서 메타데이터 추출)
# ══════════════════════════════════════════════════════════════════════════════

def extract_adf_text(node: dict) -> str:
    if node.get("type") == "text":
        return node.get("text", "")
    return "".join(extract_adf_text(c) for c in node.get("content", []))


def extract_adf_link(node: dict) -> str | None:
    if node.get("type") == "text":
        for mark in node.get("marks", []):
            if mark.get("type") == "link":
                return mark.get("attrs", {}).get("href")
        return None
    for child in node.get("content", []):
        link = extract_adf_link(child)
        if link:
            return link
    return None


def parse_adf_description(adf_doc: dict) -> dict:
    """Jira 티켓의 ADF description에서 CI 메타데이터를 추출합니다."""
    result = {}
    if not adf_doc or not isinstance(adf_doc, dict):
        return result
    for node in adf_doc.get("content", []):
        if node.get("type") != "table":
            continue
        for row in node.get("content", []):
            if row.get("type") != "tableRow":
                continue
            cells = row.get("content", [])
            if len(cells) < 2 or cells[0].get("type") == "tableHeader":
                continue
            key = extract_adf_text(cells[0]).strip()
            value = extract_adf_text(cells[1]).strip()
            link = extract_adf_link(cells[1])

            if "Actions Run" in key:
                result["run_url"] = link or value
                m = re.search(r"github\.com/(.+?)/actions/runs/(\d+)", link or value)
                if m:
                    result["repo"] = m.group(1)
                    result["run_id"] = m.group(2)
            elif key == "PR":
                result["pr_url"] = link or value
                m = re.search(r"/pull/(\d+)", link or value)
                if m:
                    result["pr_number"] = m.group(1)
            elif key == "Branch":
                result["branch"] = value
            elif key == "Error Hash":
                result["error_hash"] = value
            elif "테스트 케이스" in key:
                result["test_case"] = value
            elif "실패 위치" in key:
                result["failure_location"] = value
    return result


def build_rca_adf_section(analysis: dict) -> list[dict]:
    """root_cause_analysis를 ADF 노드 리스트로 변환합니다."""
    rca = analysis.get("root_cause_analysis", {})
    if not rca:
        return []

    nodes = [adf_heading("근본 원인 분석 (에이전트)", 2)]
    if rca.get("root_cause"):
        nodes.append(adf_paragraph(rca["root_cause"], bold=True))
    if rca.get("cause_type"):
        nodes.append(adf_paragraph(f"원인 유형: {rca['cause_type']}"))
    if rca.get("fix_target"):
        nodes.append(adf_paragraph(f"수정 대상: {rca['fix_target']}"))
    if rca.get("cause_commit"):
        repository = analysis.get("repository", "")
        cause_full_hash = rca.get("cause_full_hash", rca["cause_commit"])
        if repository:
            commit_url = f"https://github.com/{repository}/commit/{cause_full_hash}"
            nodes.append(adf_paragraph_with_link("원인 커밋: ", rca["cause_commit"], commit_url))
        else:
            nodes.append(adf_paragraph(f"원인 커밋: {rca['cause_commit']}"))
    if rca.get("cause_author"):
        nodes.append(adf_paragraph(f"변경자: {rca['cause_author']}"))
    if rca.get("cause_detail"):
        nodes.append(adf_rule())
        nodes.append(adf_heading("상세 분석", 3))
        for line in rca["cause_detail"].split("\n"):
            line = line.strip()
            if line:
                nodes.append(adf_paragraph(line))
    if rca.get("code_before") or rca.get("code_after"):
        nodes.append(adf_rule())
        nodes.append(adf_heading("코드 변경 비교", 3))
        if rca.get("code_before"):
            nodes.append(adf_paragraph("변경 전 (정상):"))
            nodes.append(adf_code_block(rca["code_before"], "java"))
        if rca.get("code_after"):
            nodes.append(adf_paragraph("변경 후 (현재 - 버그):"))
            nodes.append(adf_code_block(rca["code_after"], "java"))
    if rca.get("fix_suggestion"):
        nodes.append(adf_rule())
        nodes.append(adf_heading("수정 방법", 3))
        nodes.append(adf_code_block(rca["fix_suggestion"], "java"))
    if rca.get("impact"):
        nodes.append(adf_rule())
        nodes.append(adf_heading("변경 영향", 3))
        nodes.append(adf_bullet_list(rca["impact"]))
    return nodes


# ══════════════════════════════════════════════════════════════════════════════
# 실패 데이터 수집 (JUnit XML + 앱 로그 + Git diff)
# ══════════════════════════════════════════════════════════════════════════════

def parse_junit_xml(report_dir: str) -> dict:
    """JUnit XML 파일들을 파싱하여 전체 요약 + 실패 테스트 목록을 반환합니다."""
    xml_dir = os.path.join(report_dir, "test-results", "test")
    xml_files = sorted(glob.glob(os.path.join(xml_dir, "TEST-*.xml")))
    if not xml_files:
        return {"error": f"JUnit XML 파일을 찾을 수 없습니다: {xml_dir}"}

    total = passed = failed = errors = skipped = 0
    failures = []
    for xml_file in xml_files:
        try:
            root = ET.parse(xml_file).getroot()
        except ET.ParseError:
            continue
        t = int(root.get("tests", "0"))
        f = int(root.get("failures", "0"))
        e = int(root.get("errors", "0"))
        s = int(root.get("skipped", "0"))
        total += t; failed += f; errors += e; skipped += s
        passed += t - f - e - s

        for tc in root.findall("testcase"):
            fail_el = tc.find("failure")
            if fail_el is None:
                fail_el = tc.find("error")
            if fail_el is None:
                continue
            classname = tc.get("classname", "")
            short_class = classname.split(".")[-1]
            test_name = tc.get("name", "")
            message = fail_el.get("message", "") or ""
            stacktrace = (fail_el.text or "")[:2000]

            expected = actual = None
            m = re.search(r"Expected:\s*(.+?)(?:\n|$)", message)
            if m: expected = m.group(1).strip()
            m = re.search(r"Actual:\s*(.+?)(?:\n|$)", message)
            if m: actual = m.group(1).strip()

            loc_match = re.search(
                r"at\s+com\.example\.demo\.blackboxtest\.\w+\.(\w+)\((\w+\.java):(\d+)\)",
                stacktrace)
            source_location = None
            if loc_match:
                source_location = {"method": loc_match.group(1),
                                   "file": loc_match.group(2),
                                   "line": int(loc_match.group(3))}

            failures.append({
                "class": short_class, "classname": classname, "test": test_name,
                "message": message.strip()[:500], "expected": expected, "actual": actual,
                "source_location": source_location,
            })

    return {"summary": {"total": total, "passed": passed, "failed": failed,
                         "errors": errors, "skipped": skipped},
            "failures": failures}


def parse_app_log(report_dir: str, failure_classes: list[str]) -> list[str]:
    """app.log에서 ERROR/WARN 로그를 추출합니다."""
    log_path = os.path.join(report_dir, "app-logs", "app.log")
    if not os.path.exists(log_path):
        return []
    error_lines = []
    try:
        with open(log_path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if any(level in line for level in ["ERROR", "WARN ", "Exception", "Caused by"]):
                    error_lines.append(line.rstrip()[:500])
    except Exception:
        return []
    seen = set()
    unique = []
    for line in error_lines:
        key = line[:100]
        if key not in seen:
            seen.add(key)
            unique.append(line)
    return unique[:50]


def get_git_log(count: int = 10) -> list[dict]:
    try:
        result = subprocess.run(
            ["git", "log", f"-{count}", "--pretty=format:%H|%an|%ae|%ai|%s", "--name-only"],
            capture_output=True, text=True, timeout=10)
        if result.returncode != 0:
            return []
    except Exception:
        return []
    commits = []
    current = None
    for line in result.stdout.splitlines():
        if "|" in line and line.count("|") >= 4:
            parts = line.split("|", 4)
            current = {"hash": parts[0][:8], "author": parts[1], "email": parts[2],
                        "date": parts[3][:10], "message": parts[4], "files": []}
            commits.append(current)
        elif line.strip() and current is not None:
            current["files"].append(line.strip())
    return commits


def get_related_commits(commits: list[dict], failure_classes: list[str]) -> list[dict]:
    controller_names = set()
    for cls in failure_classes:
        name = cls.replace("BlackBoxTest", "").replace("Test", "")
        controller_names.add(name.lower())
    related = []
    for commit in commits:
        is_related = False
        related_files = []
        for f in commit.get("files", []):
            f_lower = f.lower()
            if any(name in f_lower for name in controller_names):
                is_related = True
                related_files.append(f)
            elif "blackboxtest" in f_lower:
                is_related = True
                related_files.append(f)
            elif f_lower.endswith((".sql", ".yml", ".yaml", ".xml", ".properties")):
                related_files.append(f)
        if is_related:
            commit_copy = {k: v for k, v in commit.items() if k != "files"}
            commit_copy["related_files"] = related_files
            related.append(commit_copy)
    return related


def find_source_commits_for_controllers(failure_classes: list[str], count: int = 5) -> list[dict]:
    controller_names = [cls.replace("BlackBoxTest", "").replace("Test", "") for cls in failure_classes]
    all_commits = []
    seen_hashes = set()
    for name in controller_names:
        try:
            import glob as g
            matches = g.glob(f"src/main/**/{name}.java", recursive=True)
            for filepath in matches:
                result = subprocess.run(
                    ["git", "log", f"-{count}", "--pretty=format:%H|%an|%ae|%ai|%s", "--name-only", "--", filepath],
                    capture_output=True, text=True, timeout=10)
                if result.returncode != 0:
                    continue
                current = None
                for line in result.stdout.splitlines():
                    if "|" in line and line.count("|") >= 4:
                        parts = line.split("|", 4)
                        h = parts[0][:8]
                        if h in seen_hashes:
                            current = None
                            continue
                        seen_hashes.add(h)
                        current = {"hash": h, "full_hash": parts[0], "author": parts[1],
                                    "email": parts[2], "date": parts[3][:10],
                                    "message": parts[4], "related_files": []}
                        all_commits.append(current)
                    elif line.strip() and current is not None:
                        current["related_files"].append(line.strip())
        except Exception:
            continue
    return all_commits


def get_commit_diff(commit_hash: str, related_files: list[str]) -> list[dict]:
    diffs = []
    for filepath in related_files:
        if not filepath.endswith((".java", ".xml", ".sql", ".yml", ".yaml", ".properties")):
            continue
        try:
            result = subprocess.run(
                ["git", "diff", f"{commit_hash}~1", commit_hash, "--", filepath],
                capture_output=True, text=True, timeout=10)
            if result.returncode != 0 or not result.stdout.strip():
                continue
            diffs.append({"file": filepath, "diff": result.stdout.strip()[:2000]})
        except Exception:
            continue
    return diffs


def enrich_commits_with_diffs(commits: list[dict]) -> list[dict]:
    for commit in commits:
        commit["diffs"] = get_commit_diff(commit["hash"], commit.get("related_files", []))
    return commits


def analyze(report_dir: str, git_log_count: int = 10) -> dict:
    """아티팩트를 종합 분석합니다."""
    test_result = parse_junit_xml(report_dir)
    if "error" in test_result:
        return test_result
    failures = test_result["failures"]
    if not failures:
        return {"summary": test_result["summary"], "status": "ALL_PASSED",
                "message": "모든 테스트가 통과했습니다."}

    failure_classes = list(set(f["class"] for f in failures))
    app_errors = parse_app_log(report_dir, failure_classes)
    commits = get_git_log(git_log_count)
    related_commits = get_related_commits(commits, failure_classes)
    source_commits = find_source_commits_for_controllers(failure_classes)
    enrich_commits_with_diffs(source_commits)
    run_id = os.path.basename(report_dir.rstrip("/")).replace("test-report-", "")

    return {
        "run_id": run_id, "report_dir": report_dir,
        "summary": test_result["summary"], "status": "FAILURES_DETECTED",
        "failure_count": len(failures), "affected_classes": failure_classes,
        "failures": failures, "app_errors": app_errors,
        "recent_commits": commits[:5], "related_commits": related_commits,
        "source_commits": source_commits,
    }


# ══════════════════════════════════════════════════════════════════════════════
# 커맨드
# ══════════════════════════════════════════════════════════════════════════════

def cmd_list_todo(args):
    """CMIGTF 프로젝트의 '할 일' 상태 + api-test + auto-generated 레이블 티켓을 조회합니다."""
    project = args.project or "CMIGTF"
    jql = (f'project = "{project}" AND status = "할 일" '
           f'AND labels = "api-test" AND labels = "auto-generated" '
           f'ORDER BY created DESC')
    encoded_jql = urllib.parse.quote(jql)
    result = jira_request(
        "GET",
        f"/search/jql?jql={encoded_jql}"
        f"&fields=key,summary,status,labels,description"
        f"&maxResults={args.max_results or 50}")
    issues = result.get("issues", [])
    if not issues:
        print("분석 대상 티켓이 없습니다.")
        return
    output = []
    for issue in issues:
        fields = issue.get("fields", {})
        parsed = parse_adf_description(fields.get("description", {}))
        output.append({
            "key": issue["key"],
            "summary": fields.get("summary", ""),
            "status": fields.get("status", {}).get("name", ""),
            "labels": fields.get("labels", []),
            "url": f"{JIRA_BASE_URL}/browse/{issue['key']}",
            "repo": parsed.get("repo"), "run_id": parsed.get("run_id"),
            "run_url": parsed.get("run_url"), "pr_number": parsed.get("pr_number"),
            "branch": parsed.get("branch"), "test_case": parsed.get("test_case"),
            "failure_location": parsed.get("failure_location"),
        })
    print(json.dumps(output, ensure_ascii=False, indent=2))


def cmd_download(args):
    """GitHub Actions 아티팩트를 다운로드합니다."""
    if not GITHUB_TOKEN:
        print("[ERROR] GITHUB_TOKEN이 설정되지 않았습니다. skills/.env에 추가해주세요.", file=sys.stderr)
        sys.exit(1)
    repo = args.repo
    output_dir = args.output_dir
    run_id = args.run_id
    if not run_id:
        run = find_latest_run(repo, pr_number=args.pr, status=args.status)
        if not run:
            print("[ERROR] 조건에 맞는 워크플로우 실행을 찾을 수 없습니다.", file=sys.stderr)
            sys.exit(1)
        run_id = str(run["id"])
        print(f"[INFO] 워크플로우 실행: #{run_id} ({run.get('head_branch', '')}) - {run.get('conclusion', 'running')}")
    dest = download_artifact(repo, run_id, output_dir)
    print(json.dumps({"run_id": run_id, "artifact_dir": dest, "repo": repo}, ensure_ascii=False, indent=2))


def cmd_analyze(args):
    """아티팩트 분석 실행."""
    report_dir = args.report_dir
    if not os.path.isdir(report_dir):
        print(f"[ERROR] 디렉토리가 존재하지 않습니다: {report_dir}", file=sys.stderr)
        sys.exit(1)
    result = analyze(report_dir, args.git_log_count)
    print(json.dumps(result, ensure_ascii=False, indent=2))


def cmd_update(args):
    """기존 티켓에 근본 원인 분석 결과를 댓글로 추가합니다."""
    if args.issue_key:
        issues = [jira_request("GET", f"/issue/{args.issue_key}?fields=key,summary,description")]
    elif args.run_id:
        jql = f'summary ~ "run#{args.run_id}" AND labels = "api-test" AND status = "할 일"'
        issues = jira_search(jql)
    elif args.pr_number:
        jql = f'summary ~ "PR #{args.pr_number}" AND labels = "api-test" AND status = "할 일"'
        issues = jira_search(jql)
    else:
        print("[ERROR] --run-id, --pr-number, --issue-key 중 하나를 지정하세요.", file=sys.stderr)
        sys.exit(1)

    if len(issues) == 0:
        print("[ERROR] 대상 티켓을 찾을 수 없습니다.", file=sys.stderr)
        sys.exit(1)
    if len(issues) > 1 and not args.issue_key:
        print("[ERROR] 2건 이상 검색됨. --issue-key로 지정하세요:", file=sys.stderr)
        for i in issues:
            print(f"  {i['key']}: {i['fields']['summary']}", file=sys.stderr)
        sys.exit(1)

    if not args.analysis_json or not os.path.isfile(args.analysis_json):
        print(f"[ERROR] 분석 JSON 파일이 필요합니다: {args.analysis_json}", file=sys.stderr)
        sys.exit(1)
    with open(args.analysis_json, "r", encoding="utf-8") as f:
        analysis_data = json.load(f)

    rca_nodes = build_rca_adf_section(analysis_data)
    if not rca_nodes:
        print("[WARN] root_cause_analysis가 비어있습니다.", file=sys.stderr)
        return

    issue = issues[0]
    issue_key = issue["key"]
    rca_nodes.append(adf_rule())
    rca_nodes.append(adf_paragraph("ℹ️ 이 분석은 BBTG에 의해 자동으로 수행되었습니다. 내용을 검토 후 활용해 주세요."))
    jira_request("POST", f"/issue/{issue_key}/comment",
                 {"body": {"type": "doc", "version": 1, "content": rca_nodes}})

    transition_to_in_progress(issue_key)
    jira_request("PUT", f"/issue/{issue_key}", {"fields": {"parent": {"key": "CMIGTF-1794"}}})

    print(json.dumps({"key": issue_key, "status": "comment_added_and_transitioned",
                       "url": f"{JIRA_BASE_URL}/browse/{issue_key}"}, ensure_ascii=False, indent=2))


def cmd_analyze_all(args):
    """파이프라인: list-todo → download → analyze를 한 번에 실행합니다."""
    if not GITHUB_TOKEN:
        print("[ERROR] GITHUB_TOKEN이 설정되지 않았습니다.", file=sys.stderr)
        sys.exit(1)

    # 1. 티켓 조회
    project = args.project or "CMIGTF"
    if args.issue_key:
        issue_data = jira_request("GET",
            f"/issue/{args.issue_key}?fields=key,summary,status,labels,description")
        issues = [issue_data]
    else:
        jql = (f'project = "{project}" AND status = "할 일" '
               f'AND labels = "api-test" AND labels = "auto-generated" '
               f'ORDER BY created DESC')
        encoded_jql = urllib.parse.quote(jql)
        result = jira_request("GET",
            f"/search/jql?jql={encoded_jql}"
            f"&fields=key,summary,status,labels,description"
            f"&maxResults={args.max_results or 50}")
        issues = result.get("issues", [])

    if not issues:
        print("분석 대상 티켓이 없습니다.")
        return

    # 2. 티켓별 메타데이터 파싱 + run_id 그룹핑
    tickets = []
    for issue in issues:
        fields = issue.get("fields", {})
        parsed = parse_adf_description(fields.get("description", {}))
        tickets.append({
            "key": issue["key"],
            "summary": fields.get("summary", ""),
            "repo": parsed.get("repo"),
            "run_id": parsed.get("run_id"),
            "run_url": parsed.get("run_url"),
            "pr_number": parsed.get("pr_number"),
            "branch": parsed.get("branch"),
            "test_case": parsed.get("test_case"),
            "failure_location": parsed.get("failure_location"),
        })

    # run_id별 그룹핑
    groups = defaultdict(list)
    for t in tickets:
        run_id = t.get("run_id")
        if run_id:
            groups[run_id].append(t)
        else:
            print(f"[WARN] {t['key']}: run_id를 파싱할 수 없습니다. 건너뜁니다.", file=sys.stderr)

    # 3. 그룹별 다운로드 + 분석
    output_dir = args.output_dir or ".github/workflows"
    all_results = []
    for run_id, group_tickets in groups.items():
        repo = group_tickets[0].get("repo")
        if not repo:
            print(f"[WARN] run_id={run_id}: repo를 파싱할 수 없습니다. 건너뜁니다.", file=sys.stderr)
            continue

        # 다운로드
        artifact_dir = os.path.join(output_dir, f"test-report-{run_id}")
        if not os.path.isdir(artifact_dir):
            print(f"[INFO] 아티팩트 다운로드: run_id={run_id}, repo={repo}")
            artifact_dir = download_artifact(repo, run_id, output_dir)
        else:
            print(f"[INFO] 아티팩트 이미 존재: {artifact_dir}")

        # 분석
        analysis_result = analyze(artifact_dir, args.git_log_count or 10)

        # 각 티켓에 분석 결과 연결
        for t in group_tickets:
            t["artifact_dir"] = artifact_dir
            t["analysis"] = analysis_result
            all_results.append(t)

    output = {"tickets": all_results}
    print(json.dumps(output, ensure_ascii=False, indent=2))


# ══════════════════════════════════════════════════════════════════════════════
# 메인
# ══════════════════════════════════════════════════════════════════════════════

def main():
    parser = argparse.ArgumentParser(description="테스트 실패 분석 통합 스킬")
    subparsers = parser.add_subparsers(dest="command")

    # list-todo: 미분석 티켓 조회
    p_todo = subparsers.add_parser("list-todo", help="분석 대상 티켓 조회 (할 일 + api-test + auto-generated)")
    p_todo.add_argument("--project", default="CMIGTF", help="프로젝트 키 (기본: CMIGTF)")
    p_todo.add_argument("--max-results", type=int, default=50, help="최대 조회 수 (기본: 50)")

    # download: 아티팩트 다운로드
    p_dl = subparsers.add_parser("download", help="GitHub Actions 아티팩트 다운로드")
    p_dl.add_argument("--repo", required=True, help="GitHub 레포지토리 (예: your-org/your-api-project)")
    p_dl.add_argument("--run-id", help="특정 워크플로우 실행 ID")
    p_dl.add_argument("--pr", help="PR 번호로 필터")
    p_dl.add_argument("--status", default="completed", help="워크플로우 상태 필터 (기본: completed)")
    p_dl.add_argument("--output-dir", default=".github/workflows", help="저장 디렉토리 (기본: .github/workflows)")

    # analyze: 아티팩트 분석 (기존 호환)
    p_analyze = subparsers.add_parser("analyze", help="아티팩트 분석 (JUnit XML + 앱 로그 + git diff)")
    p_analyze.add_argument("report_dir", help="테스트 리포트 디렉토리 경로")
    p_analyze.add_argument("--git-log-count", type=int, default=10, help="조회할 git 커밋 수 (기본: 10)")

    # update: Jira 댓글 추가
    p_update = subparsers.add_parser("update", help="기존 티켓에 근본 원인 분석 결과를 댓글로 추가")
    p_update.add_argument("--run-id", help="Actions Run ID로 티켓 검색")
    p_update.add_argument("--pr-number", help="PR 번호로 티켓 검색")
    p_update.add_argument("--issue-key", help="Jira 이슈 키 직접 지정")
    p_update.add_argument("--analysis-json", required=True, help="분석 결과 JSON 파일 경로")

    # analyze-all: 파이프라인 (list-todo → download → analyze)
    p_all = subparsers.add_parser("analyze-all", help="파이프라인: 티켓 조회 → 다운로드 → 분석")
    p_all.add_argument("--project", default="CMIGTF", help="프로젝트 키 (기본: CMIGTF)")
    p_all.add_argument("--max-results", type=int, default=50, help="최대 조회 수 (기본: 50)")
    p_all.add_argument("--issue-key", help="특정 이슈만 처리")
    p_all.add_argument("--output-dir", default=".github/workflows", help="아티팩트 저장 디렉토리")
    p_all.add_argument("--git-log-count", type=int, default=10, help="조회할 git 커밋 수 (기본: 10)")

    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        sys.exit(1)

    commands = {
        "list-todo": cmd_list_todo,
        "download": cmd_download,
        "analyze": cmd_analyze,
        "update": cmd_update,
        "analyze-all": cmd_analyze_all,
    }
    commands[args.command](args)


if __name__ == "__main__":
    main()
