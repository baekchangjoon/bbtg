#!/usr/bin/env python3
"""
BBTG 스킬 검증 테스트 러너

samples/ 하위의 fixture 프로젝트에 대해 각 스킬을 실행하고,
exit code와 stdout의 핵심 키워드로 정상 동작을 검증합니다.

사용법:
    python3 samples/run_tests.py [--skills-dir skills/]
"""

import argparse
import atexit
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

TESTS = Path(__file__).resolve().parent
# 4d Task 23: inspect-batch 의 cron guard 판정(detect_quartz_plain._now)을 벽시계 대신 고정 시각으로 — 04:00 UTC 전후 골든 흔들림 방지.
# 12:00Z 는 fixture 의 모든 cron(03:00·03:30·04:00·06:00) guard 창(≈150초) 밖이다. 이미 지정돼 있으면 그 값을 쓴다.
os.environ.setdefault("BBTG_FIXED_NOW", "2026-01-01T12:00:00Z")


# ─────────────────────────────────────────────
# 테스트 정의
# ─────────────────────────────────────────────

FIXTURES = {
    "springboot-mybatis": {
        "build_system": "maven",
        "framework": "spring-boot",
        "orm": "mybatis",
        "controller": "src/main/java/com/example/order/controller/OrderController.java",
        "controller_method": "createOrder",
        "service": "src/main/java/com/example/order/service/OrderService.java",
        "service_method": "createOrder",
        "src_root": "src/main/java",
        "endpoint": "/order/create",
        "base_package": "com.example.order",
        # 기대값: inspect-stack
        "expected_java_version": "17",
        "expected_boot_version": "3.2.5",
        "expected_rdbms": "mysql",
        # 기대값: prepare-test-env — 실제 빌드 산출물 파일명 (${artifactId}-${version}.jar)
        "expected_artifact_file": "order-api-1.0.0-SNAPSHOT.jar",
        # 기대값: dependency-map
        "expected_di_services": ["OrderService", "PartnerService"],
        "expected_tables": ["ORDERS", "PARTNER", "API_CREDENTIAL", "ADMIN_ACCOUNT"],
        "expected_interceptor_class": "AuthInterceptor",
        "expected_static_calls": ["CacheUtil.get"],
        # 소문자 시작 수신자(지역변수/파라미터) 인스턴스 호출의 [Static] 오분류 회귀 방지
        "unexpected_static_calls": [
            "Request.getPartnerId", "Request.getPhone", "Client.requestPayment",
            "Result.getStatus", "Adapter.sendOrderConfirmation", "ResponseEntity.ok",
        ],
        # 기대값: find-external-calls
        "expected_external_calls": [
            {"type": "SmsAdapter", "pattern": "new_instance"},
        ],
        "expected_di_externals": ["PaymentClient"],
        # 기대값: inspect-auth
        "expected_headers": ["Api-Id", "Access-Key", "Service-Id"],
        "expected_interceptor_count": 1,
        "expected_throw_count_min": 4,
        "expected_state_checks_min": 3,
        # 기대값: plan-tests
        "expected_test_prefixes": ["errorPath"],
        "expected_test_count_min": 3,
        # 기대값: derive-test-data — DDL(db/init-schema.sql) 기반 타입/PK 확정
        "expected_column_types": {
            "orders": {
                "order_id": {"db_type": "BIGINT", "is_pk": True, "type_source": "ddl"},
                "gift_no": {"is_pk": False, "type_source": "ddl"},
                "amount": {"db_type": "INT", "type_source": "ddl"},
                "phone": {"db_type": "VARCHAR(12)", "type_source": "ddl"},
            },
        },
    },
    "springboot-jpa": {
        "build_system": "gradle",
        "framework": "spring-boot",
        "orm": "spring-data-jpa",
        "controller": "src/main/java/com/example/product/controller/ProductController.java",
        "controller_method": "registerProduct",
        "service": "src/main/java/com/example/product/service/ProductService.java",
        "service_method": "register",
        "src_root": "src/main/java",
        "endpoint": "/product/register",
        "base_package": "com.example.product",
        # 기대값: inspect-stack
        "expected_java_version": "17",
        "expected_boot_version": "3.2.5",
        "expected_rdbms": "postgresql",
        # 기대값: prepare-test-env — Gradle {name}-{version}.jar
        "expected_artifact_file": "springboot-jpa-1.0.0-SNAPSHOT.jar",
        # 기대값: dependency-map
        "expected_di_services": ["ProductService"],
        "expected_tables": [],
        "expected_interceptor_class": "AuthInterceptor",
        # 기대값: find-external-calls
        "expected_external_calls": [],
        "expected_di_externals": ["InventoryClient"],
        # 기대값: inspect-auth
        "expected_headers": ["X-Api-Key"],
        "expected_interceptor_count": 1,
        "expected_throw_count_min": 2,
        "expected_state_checks_min": 1,
        # 기대값: plan-tests
        "expected_test_prefixes": ["errorPath"],
        "expected_test_count_min": 2,
    },
    "spring-mybatis": {
        "build_system": "maven",
        "framework": "spring-framework",
        "orm": "mybatis",
        "controller": "src/main/java/com/example/legacy/controller/UserController.java",
        "controller_method": "registerUser",
        "service": "src/main/java/com/example/legacy/service/UserService.java",
        "service_method": "register",
        "src_root": "src/main/java",
        "endpoint": "/user/register",
        "base_package": "com.example.legacy",
        # 기대값: inspect-stack
        "expected_java_version": "11",
        "expected_boot_version": None,
        "expected_rdbms": "mysql",
        # 기대값: prepare-test-env — WAR 패키징 (${artifactId}-${version}.war)
        "expected_artifact_file": "user-api-1.0.0.war",
        # 기대값: dependency-map
        "expected_di_services": ["UserService"],
        "expected_tables": ["USERS", "SESSIONS"],
        "expected_interceptor_class": "AuthInterceptor",
        # 기대값: find-external-calls
        "expected_external_calls": [
            {"type": "LegacyApiClient", "pattern": "static_call"},
        ],
        "expected_di_externals": [],
        # 기대값: inspect-auth
        "expected_headers": ["Authorization"],
        "expected_interceptor_count": 1,
        "expected_throw_count_min": 2,
        "expected_state_checks_min": 1,
        # 기대값: plan-tests
        "expected_test_prefixes": ["errorPath"],
        "expected_test_count_min": 2,
    },
    "springboot-batch": {
        "build_system": "maven",
        "framework": "spring-boot",
        "orm": "mybatis",
        "src_root": "src/main/java",
        "base_package": "com.example.settle",
        # 배치 fixture 에는 Controller 가 없다 — inspect-auth 는 제외하고 나머지 6개만 (REQ-017/037)
        "skills": ["inspect-stack", "dependency-map", "plan-tests", "find-external-calls",
                   "prepare-test-env", "derive-test-data"],
        # 기존 체커가 쓰는 키 — 배치 모드용 값
        "controller": "src/main/java/com/example/settle/batch/SettlementProcessor.java",
        "controller_method": "process",
        "service": "src/main/java/com/example/settle/batch/SettlementProcessor.java",
        "service_method": "process",
        "batch_map": ".bbtg/artifacts/batch-map/settlementJob.json",
        "entry_kind": "batch",
        "expected_java_version": "17",
        "expected_boot_version": "3.2.5",
        "expected_rdbms": "mysql",
        "expected_artifact_file": "settle-batch-1.0.0-SNAPSHOT.jar",
        "expected_di_services": ["RateClient"],
        "expected_tables": ["ORDERS", "SETTLEMENT", "PARTNER"],
        "expected_interceptor_class": "",
        "expected_external_calls": [],
        "expected_di_externals": ["RateClient"],
        "expected_test_prefixes": ["happyPath", "invalidInput", "errorPath", "skipPath"],
        "expected_test_count_min": 4,
        "expected_column_types": {
            "orders": {"order_id": {"db_type": "VARCHAR(32)", "is_pk": True, "type_source": "ddl"}},
            "settlement": {"amount_krw": {"db_type": "DECIMAL(15,2)", "type_source": "ddl"}},
        },
        "expected_batch_present": True,
        "extra_cases": [],   # 아래 BATCH_EXTRA_CASES 로 채운다
    },
}


# ─────────────────────────────────────────────
# 유틸: JSON 파싱 (stdout에서 첫 번째 JSON 블록 추출)
# ─────────────────────────────────────────────

def _extract_json(output):
    """stdout에서 첫 번째 JSON 객체를 추출. 스킬 출력에 로그가 섞여있을 수 있음."""
    # { 로 시작하는 줄부터 매칭되는 } 까지 추출
    depth = 0
    start = -1
    for i, ch in enumerate(output):
        if ch == '{' and start == -1:
            start = i
            depth = 1
        elif ch == '{' and start != -1:
            depth += 1
        elif ch == '}' and start != -1:
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(output[start:i+1])
                except json.JSONDecodeError:
                    start = -1
    return None


# ─────────────────────────────────────────────
# 스킬별 커맨드 빌더 + 검증 함수
# ─────────────────────────────────────────────

def build_detect_dev_stack_cmd(skills_dir, project_dir, fixture):
    return [sys.executable, str(skills_dir / "inspect-stack" / "cli.py"), "--path", str(project_dir)]


def check_detect_dev_stack(output, fixture):
    """inspect-stack JSON 출력에서 구체적 필드값 검증"""
    errors = []
    data = _extract_json(output)
    if not data:
        return ["failed to parse JSON output"]

    # framework.core
    core = data.get("framework", {}).get("core", "")
    if core != fixture["framework"]:
        errors.append(f"framework.core: expected '{fixture['framework']}', got '{core}'")

    # build_system
    bs = data.get("project_info", {}).get("build_system", "")
    if bs != fixture["build_system"]:
        errors.append(f"build_system: expected '{fixture['build_system']}', got '{bs}'")

    # java version
    jv = data.get("project_info", {}).get("language", {}).get("version", "")
    if fixture.get("expected_java_version") and jv != fixture["expected_java_version"]:
        errors.append(f"java_version: expected '{fixture['expected_java_version']}', got '{jv}'")

    # ORM
    orm_list = [o.get("name", "") for o in data.get("database", {}).get("orm", [])]
    if fixture["orm"] not in orm_list:
        errors.append(f"orm: expected '{fixture['orm']}' in {orm_list}")

    # RDBMS
    if fixture.get("expected_rdbms"):
        rdbms_names = [r.get("artifact", "") + r.get("group", "") for r in data.get("database", {}).get("rdbms", [])]
        rdbms_str = " ".join(rdbms_names).lower()
        if fixture["expected_rdbms"] not in rdbms_str:
            errors.append(f"rdbms: expected '{fixture['expected_rdbms']}' in rdbms entries")

    return errors


def build_dependency_tree_cmd(skills_dir, project_dir, fixture):
    if fixture.get("entry_kind") == "batch":
        return [sys.executable, str(skills_dir / "dependency-map" / "cli.py"),
                "--entry-kind", "batch", "--batch-map", str(project_dir / fixture["batch_map"])]
    return [
        sys.executable, str(skills_dir / "dependency-map" / "cli.py"),
        "--file", str(project_dir / fixture["controller"]),
        "--method", fixture["controller_method"],
    ]


def check_dependency_tree(output, fixture):
    """dependency-map Markdown 출력에서 DI 서비스, 테이블, 인터셉터 검증"""
    errors = []

    # 메서드명
    if fixture["controller_method"] not in output:
        errors.append(f"method '{fixture['controller_method']}' not found")

    # DI 서비스
    for svc in fixture.get("expected_di_services", []):
        if svc not in output:
            errors.append(f"DI service '{svc}' not found")

    # 테이블 (MyBatis만)
    for tbl in fixture.get("expected_tables", []):
        if tbl not in output:
            errors.append(f"table '{tbl}' not found")

    # 인터셉터
    interceptor = fixture.get("expected_interceptor_class", "")
    if interceptor and interceptor not in output:
        errors.append(f"interceptor '{interceptor}' not found")

    # static 호출 (오분류 회귀 방지 포함)
    for stc in fixture.get("expected_static_calls", []):
        if f"[Static] {stc}" not in output:
            errors.append(f"static call '{stc}' not found")
    for stc in fixture.get("unexpected_static_calls", []):
        if f"[Static] {stc}" in output:
            errors.append(f"misclassified static call '{stc}' present")

    return errors


def build_generate_test_plan_cmd(skills_dir, project_dir, fixture):
    if fixture.get("entry_kind") == "batch":
        return [sys.executable, str(skills_dir / "plan-tests" / "cli.py"),
                "--entry-kind", "batch", "--batch-map", str(project_dir / fixture["batch_map"])]
    return [
        sys.executable, str(skills_dir / "plan-tests" / "cli.py"),
        "--file", str(project_dir / fixture["service"]),
        "--method", fixture["service_method"],
    ]


def check_generate_test_plan(output, fixture):
    """plan-tests JSON 출력에서 테스트 케이스 수와 접두사 검증"""
    errors = []
    data = _extract_json(output)
    if not data:
        return ["failed to parse JSON output"]

    test_cases = data.get("test_cases", [])
    min_count = fixture.get("expected_test_count_min", 1)
    if len(test_cases) < min_count:
        errors.append(f"test_cases count: expected >= {min_count}, got {len(test_cases)}")

    # 접두사 검증
    prefixes_found = set(tc.get("prefix", "") for tc in test_cases)
    for prefix in fixture.get("expected_test_prefixes", []):
        if prefix not in prefixes_found:
            errors.append(f"test prefix '{prefix}' not found in {prefixes_found}")

    # 배치 전용 검증 (REQ-012/013): expected.job_status, Skip Path step_counts, Bean Validation 미적용 경고
    if fixture.get("entry_kind") == "batch":
        for tc in test_cases:
            expected = tc.get("expected")
            if not isinstance(expected, dict) or not expected.get("job_status"):
                errors.append(f"batch case '{tc.get('id')}': expected.job_status missing")
            elif tc.get("prefix") == "skipPath" and "step_counts" not in expected:
                errors.append(f"batch case '{tc.get('id')}': expected.step_counts missing")
        if not any("Bean Validation 미적용" in str(w.get("message", ""))
                   for w in data.get("cross_check_warnings", [])):
            errors.append("cross_check_warnings: 'Bean Validation 미적용' not found")
        if data.get("summary", {}).get("skipPath", 0) < 1:
            errors.append("summary.skipPath: expected >= 1")

    return errors


def build_detect_external_calls_cmd(skills_dir, project_dir, fixture):
    return [
        sys.executable, str(skills_dir / "find-external-calls" / "cli.py"),
        "--file", str(project_dir / fixture["controller"]),
        "--method", fixture["controller_method"],
        "--include-di-analysis",
    ]


def check_detect_external_calls(output, fixture):
    """find-external-calls JSON 출력에서 외부 연동 타입/패턴 검증"""
    errors = []
    data = _extract_json(output)
    if not data:
        return ["failed to parse JSON output"]

    external_calls = data.get("external_calls", [])

    # 기대하는 외부 연동이 탐지되었는지
    for expected in fixture.get("expected_external_calls", []):
        found = False
        for call in external_calls:
            if call.get("type") == expected["type"] and call.get("pattern") == expected["pattern"]:
                found = True
                break
        if not found:
            errors.append(f"external call not found: type='{expected['type']}', pattern='{expected['pattern']}'")

    # DI 기반 외부 서비스 (--include-di-analysis 출력에서)
    # DI dependencies는 별도 JSON 블록으로 출력되므로 텍스트에서 확인
    for ext_di in fixture.get("expected_di_externals", []):
        if ext_di not in output:
            errors.append(f"DI external '{ext_di}' not found in output")

    return errors


def build_analyze_auth_flow_cmd(skills_dir, project_dir, fixture):
    return [
        sys.executable, str(skills_dir / "inspect-auth" / "cli.py"),
        "--src-root", str(project_dir / fixture["src_root"]),
        "--endpoint", fixture["endpoint"],
    ]


def check_analyze_auth_flow(output, fixture):
    """inspect-auth JSON 출력에서 헤더, 인터셉터, throw 분기, state checks 검증"""
    errors = []
    data = _extract_json(output)
    if not data:
        return ["failed to parse JSON output"]

    # 필수 헤더
    headers = [h.get("name", "") for h in data.get("required_headers", [])]
    for expected_header in fixture.get("expected_headers", []):
        if expected_header not in headers:
            errors.append(f"header '{expected_header}' not found in {headers}")

    # 인터셉터 수
    interceptors = data.get("interceptors", [])
    expected_count = fixture.get("expected_interceptor_count", 0)
    if len(interceptors) < expected_count:
        errors.append(f"interceptor count: expected >= {expected_count}, got {len(interceptors)}")

    # throw 분기 수
    throw_branches = data.get("throw_branches", [])
    min_throws = fixture.get("expected_throw_count_min", 0)
    if len(throw_branches) < min_throws:
        errors.append(f"throw_branches count: expected >= {min_throws}, got {len(throw_branches)}")

    # state_value_checks 수
    state_checks = data.get("state_value_checks", [])
    min_checks = fixture.get("expected_state_checks_min", 0)
    if len(state_checks) < min_checks:
        errors.append(f"state_value_checks count: expected >= {min_checks}, got {len(state_checks)}")

    return errors


# ─── prepare-test-env ───

def build_setup_test_env_cmd(skills_dir, project_dir, fixture):
    return [sys.executable, str(skills_dir / "prepare-test-env" / "cli.py"), "--path", str(project_dir)]


def check_setup_test_env(output, fixture):
    """prepare-test-env JSON 출력에서 서버 타입, DB, 빌드 시스템 검증"""
    errors = []
    data = _extract_json(output)
    if not data:
        return ["failed to parse JSON output"]

    # 프로젝트명
    name = data.get("project", {}).get("name", "")
    if not name:
        errors.append("project.name is empty")

    # 빌드 시스템
    bs = data.get("project", {}).get("build_system", "")
    if bs != fixture["build_system"]:
        errors.append(f"build_system: expected '{fixture['build_system']}', got '{bs}'")

    # 프레임워크
    fw = data.get("framework", {}).get("core", "")
    if fw != fixture["framework"]:
        errors.append(f"framework.core: expected '{fixture['framework']}', got '{fw}'")

    # 서버 타입
    server_type = data.get("server", {}).get("type", "")
    if fixture["framework"] == "spring-boot" and server_type != "spring-boot":
        errors.append(f"server.type: expected 'spring-boot', got '{server_type}'")
    if fixture["framework"] == "spring-framework" and server_type not in ("war", "custom-script"):
        errors.append(f"server.type: expected 'war' or 'custom-script', got '{server_type}'")

    # DB 타입
    db_type = data.get("database", {}).get("type", "")
    expected_db = fixture.get("expected_rdbms", "")
    if expected_db and db_type != expected_db:
        errors.append(f"database.type: expected '{expected_db}', got '{db_type}'")

    # 실제 빌드 산출물 파일명 (Maven 기본 finalName = ${artifactId}-${version})
    expected_artifact = fixture.get("expected_artifact_file")
    if expected_artifact:
        artifact_file = data.get("project", {}).get("artifact_file", "")
        if artifact_file != expected_artifact:
            errors.append(
                f"project.artifact_file: expected '{expected_artifact}', got '{artifact_file}'")

    if "expected_batch_present" in fixture:
        present = data.get("batch", {}).get("present")
        if present != fixture["expected_batch_present"]:
            errors.append(f"batch.present: expected {fixture['expected_batch_present']}, got {present}")
        if fixture["expected_batch_present"]:
            b = data.get("batch", {})
            if b.get("supported") is not True:
                errors.append("batch.supported != true")
            if b.get("compose_service") != "batch":
                errors.append(f"batch.compose_service: {b.get('compose_service')}")
            si = b.get("schema_init", {})
            if (si.get("effective") != "embedded" or si.get("provision_required") is not True
                    or si.get("schema_resource") != "schema-mysql.sql"):
                errors.append(f"batch.schema_init: {si}")

    return errors


# ─── derive-test-data ───

def build_analyze_test_data_cmd(skills_dir, project_dir, fixture):
    if fixture.get("entry_kind") == "batch":
        return [sys.executable, str(skills_dir / "derive-test-data" / "cli.py"),
                "--dependency-map", str(project_dir / ".bbtg/artifacts/dependency-map/settlementJob.md"),
                "--project-root", str(project_dir)]
    # --controller 모드: dependency-map 산출물을 참조하여 Mapper XML 자동 탐색
    return [
        sys.executable, str(skills_dir / "derive-test-data" / "cli.py"),
        "--controller", str(project_dir / fixture["controller"]),
        "--method", fixture["controller_method"],
        "--project-root", str(project_dir),
    ]


def check_analyze_test_data(output, fixture):
    """derive-test-data JSON 출력에서 테이블/컬럼 정보가 추출되었는지 검증"""
    errors = []
    data = _extract_json(output)

    # MyBatis 프로젝트: JSON의 tables_involved 배열 검증
    if fixture["orm"] in ("mybatis",) and data:
        tables = data.get("tables_involved", [])
        for tbl in fixture.get("expected_tables", []):
            if tbl not in tables:
                errors.append(f"table '{tbl}' not found in tables_involved: {tables}")

    # MyBatis 프로젝트: DDL 기반 컬럼 타입/PK 검증 (expected_column_types가 있는 fixture만)
    expected_types = fixture.get("expected_column_types", {})
    if expected_types and data:
        entities = {}
        for analysis in data.get("mapper_analyses", []):
            items = analysis if isinstance(analysis, list) else [analysis]
            for item in items:
                if isinstance(item, dict) and "table_name" in item:
                    entities.setdefault(item["table_name"].lower(), []).append(item)
        for tbl, cols in expected_types.items():
            found = entities.get(tbl.lower(), [])
            if not found:
                errors.append(f"entity for table '{tbl}' not found in mapper_analyses")
                continue
            actual_cols = {}
            for ent in found:
                for c in ent.get("columns", []):
                    actual_cols.setdefault(c.get("db_column", "").lower(), c)
            for col_name, expected_attrs in cols.items():
                actual = actual_cols.get(col_name.lower())
                if actual is None:
                    errors.append(f"column '{tbl}.{col_name}' not found")
                    continue
                for attr, expected_val in expected_attrs.items():
                    if actual.get(attr) != expected_val:
                        errors.append(
                            f"column '{tbl}.{col_name}' {attr}: "
                            f"expected {expected_val!r}, got {actual.get(attr)!r}")

    # JPA 프로젝트: exit code 0이면 통과 (Mapper XML이 없으므로 출력이 다름)
    # exit code 검증은 run_skill_test에서 처리

    return errors


SKILL_TESTS = [
    ("inspect-stack", build_detect_dev_stack_cmd, check_detect_dev_stack),
    ("dependency-map", build_dependency_tree_cmd, check_dependency_tree),
    ("plan-tests", build_generate_test_plan_cmd, check_generate_test_plan),
    ("find-external-calls", build_detect_external_calls_cmd, check_detect_external_calls),
    ("inspect-auth", build_analyze_auth_flow_cmd, check_analyze_auth_flow),
    ("prepare-test-env", build_setup_test_env_cmd, check_setup_test_env),
    ("derive-test-data", build_analyze_test_data_cmd, check_analyze_test_data),
]


# ─── inspect-batch (배치 fixture 전용 케이스) ───

def _ib(skills_dir, *args):
    return [sys.executable, str(skills_dir / "inspect-batch" / "cli.py")] + list(args)


def _chk_list(output, fixture):
    data = _extract_json(output)
    if not data:
        return ["failed to parse JSON output"]
    jobs = sorted(e["name"] for e in data.get("entry_points", []) if e.get("kind") == "batch_job")
    runners = sorted(e["name"] for e in data.get("entry_points", []) if e.get("kind") == "runner")
    errs = []
    if jobs != ["fullScanJob", "legacyJob", "settlementJob", "strictJob"]:
        errs.append(f"REQ-001 jobs: {jobs}")
    if runners != ["PurgeRunner"]:
        errs.append(f"REQ-001 runners: {runners}")
    return errs


def _chk_settlement(output, fixture):
    d = _extract_json(output)
    if not d:
        return ["failed to parse JSON output"]
    e = []
    s0 = (d.get("steps") or [{}])[0]
    if s0.get("type") != "chunk" or s0.get("chunk_size") != 100:
        e.append(f"REQ-002 step: {s0.get('type')}/{s0.get('chunk_size')}")
    rd = s0.get("reader", {})
    tbls = {t["name"]: set(t.get("where_columns", [])) for t in rd.get("input_tables", [])}
    if "ORDERS" not in tbls or not {"PARTNER_ID", "STATUS"} <= {c.upper() for c in tbls.get("ORDERS", set())}:
        e.append(f"REQ-002 reader tables: {tbls}")
    if not s0.get("processor", {}).get("class", "").endswith("SettlementProcessor"):
        e.append("REQ-002 processor class")
    if s0.get("writer", {}).get("output_tables") != ["SETTLEMENT"] or s0.get("writer", {}).get("write_mode") != "insert":
        e.append(f"REQ-002 writer: {s0.get('writer')}")
    ft = s0.get("fault_tolerance", {})
    if not any(x.endswith("RateUnavailableException") for x in ft.get("skip", [])) or ft.get("skip_limit") != 10:
        e.append(f"REQ-002 fault_tolerance: {ft}")
    pc = d.get("launch", {}).get("parameters_contract", {})
    if pc.get("required") != ["partnerId"] or pc.get("optional") != ["bbtg.tid"] or pc.get("rejects_unknown") is not True:
        e.append(f"REQ-003 contract: {pc}")
    if d.get("launch", {}).get("identity_param") != {"name": "bbtg.tid", "injected": True, "java_type": "String"}:
        e.append(f"REQ-004 identity: {d.get('launch', {}).get('identity_param')}")
    ps = d.get("parallel_safety", {})
    if ps.get("verdict") != "partitioned" or ps.get("partition_keys") != ["partnerId"]:
        e.append(f"REQ-005 verdict: {ps}")
    acc = {t["name"]: t["access"] for t in ps.get("tables", [])}
    if acc.get("ORDERS") != "read" or acc.get("SETTLEMENT") != "insert":
        e.append(f"REQ-005 tables: {acc}")
    if d.get("external_isolation", {}).get("mode") != "pending":
        e.append("REQ-007 pending expected without --external-calls")
    return e


def _chk_fullscan(output, fixture):
    d = _extract_json(output)
    if not d:
        return ["failed to parse JSON output"]
    e = []
    if d.get("launch", {}).get("parameters_contract", {}).get("rejects_unknown") is not False:
        e.append("REQ-003 rejects_unknown")
    if d.get("launch", {}).get("identity_param", {}).get("name") != "bbtg.tid":
        e.append("REQ-004 identity")
    ps = d.get("parallel_safety", {})
    if ps.get("verdict") != "shared_scan":
        e.append(f"REQ-005 verdict: {ps.get('verdict')}")
    if {t["name"]: t["access"] for t in ps.get("tables", [])}.get("ORDERS") != "read_write":
        e.append("REQ-005 ORDERS read_write")
    if d.get("external_isolation", {}).get("mode") not in ("pending",):
        e.append("REQ-007")
    return e


def _chk_strict(output, fixture):
    d = _extract_json(output)
    if not d:
        return ["failed to parse JSON output"]
    ip = d.get("launch", {}).get("identity_param", {})
    return [] if ip.get("name") == "asOfDate" and ip.get("injected") is False else [f"REQ-004 strict identity: {ip}"]


def _chk_legacy(output, fixture):
    d = _extract_json(output)
    if not d:
        return ["failed to parse JSON output"]
    ps = d.get("parallel_safety", {})
    e = []
    if ps.get("verdict") != "unknown":
        e.append(f"REQ-005 verdict: {ps.get('verdict')}")
    if not any("정적 추출 불가" in r for r in ps.get("reasons", [])):
        e.append("REQ-005 reasons")
    if {t["name"]: t["access"] for t in ps.get("tables", [])}.get("ORDERS") != "read_write":
        e.append("REQ-005 ORDERS")
    return e


def _chk_legacy_override(output, fixture):
    d = _extract_json(output)
    if not d:
        return ["failed to parse JSON output"]
    ps = d.get("parallel_safety", {})
    ok = (ps.get("verdict") == "shared_scan" and (ps.get("override") or {}).get("verdict") == "shared_scan"
          and any("unknown" in r for r in ps.get("reasons", [])))
    return [] if ok else [f"REQ-006 override: {ps}"]


def _chk_runner(output, fixture):
    d = _extract_json(output)
    if not d:
        return ["failed to parse JSON output"]
    e = []
    if d.get("kind") != "runner":
        e.append("REQ-008 kind")
    if not any(a.get("axis") == "program_arg" and a.get("name") == "--mode" for a in d.get("input_axes", [])):
        e.append("REQ-008 --mode axis")
    if d.get("exit_code", {}).get("generator") != "ExitCodeGenerator":
        e.append(f"REQ-008 generator: {d.get('exit_code')}")
    return e


def _chk_external(output, fixture):
    d = _extract_json(output)
    if not d:
        return ["failed to parse JSON output"]
    ei = d.get("external_isolation", {})
    ok = ei.get("mode") == "url_prefix" and "settlement.rate-url" in ei.get("url_properties", [])
    return [] if ok else [f"REQ-007: {ei}"]


def _chk_none(output, fixture):
    return [] if "배치 진입점 없음" in output else ["REQ-010 message missing"]


BATCH_PRE_CASES = [    # skills 루프보다 먼저 — batch-map 산출물을 만든다
    {"id": "inspect-batch(list)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--list"), "check": _chk_list},
    {"id": "inspect-batch(settlementJob)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--job", "settlementJob"), "check": _chk_settlement},
    {"id": "inspect-batch(fullScanJob)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--job", "fullScanJob"), "check": _chk_fullscan},
    {"id": "inspect-batch(strictJob)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--job", "strictJob"), "check": _chk_strict},
    {"id": "inspect-batch(legacyJob)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--job", "legacyJob"), "check": _chk_legacy},
    {"id": "inspect-batch(legacyJob-override)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--job", "legacyJob", "--parallel-override", "shared_scan"), "check": _chk_legacy_override},
    {"id": "inspect-batch(runner)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--runner", "com.example.settle.runner.PurgeRunner"), "check": _chk_runner},
]
BATCH_EXTRA_CASES = [  # skills 루프 뒤 — find-external-calls 산출물을 읽는다
    {"id": "inspect-batch(external-calls)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--job", "settlementJob", "--external-calls", str(p / ".bbtg/artifacts/find-external-calls/SettlementProcessor_process.json")), "check": _chk_external},
]
FIXTURES["springboot-batch"]["pre_cases"] = BATCH_PRE_CASES
FIXTURES["springboot-batch"]["extra_cases"] = BATCH_EXTRA_CASES
FIXTURES["springboot-mybatis"]["extra_cases"] = [
    {"id": "inspect-batch(none)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--list"), "check": _chk_none, "expect_exit_nonzero": True},
]


# ─── 스케줄 배치(2차) fixture: springboot-scheduled ───

def _chk_s_list(output, fixture):            # #1 REQ-101a, 109a
    d = _extract_json(output) or {}
    names = sorted(e["name"] for e in d.get("entry_points", []) if e.get("kind") == "scheduled_method")
    quartz = sorted(e["name"] for e in d.get("entry_points", []) if e.get("kind") == "quartz_job")
    errs = []
    if names != ["com.example.settle.schedule.CleanupScheduler#purgeExpired", "com.example.settle.schedule.RateRefresher#refresh",
                 "com.example.settle.schedule.ReportMailer#sendAsync", "com.example.settle.schedule.SettleScheduler#settleDaily"]:
        errs.append("REQ-101a scheduled: %s" % names)
    if quartz != ["health.ping", "settle.nightly"]:
        errs.append("REQ-101a quartz: %s" % quartz)
    if (d.get("kinds") or {}).get("scheduled_method") != 4 or (d.get("kinds") or {}).get("quartz_job") != 2:
        errs.append("REQ-109a kinds: %s" % d.get("kinds"))
    return errs


def _chk_s_settle(output, fixture):          # #2 REQ-102a, 103a, 108a, 110a, 164a
    d = _extract_json(output) or {}; t = d.get("trigger") or {}; e = []
    if t.get("kind") != "scheduled.externalized" or t.get("property") != "app.settle.cron": e.append("REQ-102a trigger: %s" % t)
    sl = d.get("shedlock") or {}
    if sl.get("name") != "settleDaily" or sl.get("provider") != "JdbcTemplateLockProvider" or sl.get("using_db_time") is not False: e.append("REQ-103a shedlock: %s" % sl)
    co = d.get("coexisting") or []
    if len(co) != 5 or {c["name"] for c in co} != {"com.example.settle.schedule.RateRefresher#refresh", "com.example.settle.schedule.CleanupScheduler#purgeExpired",
                                                    "com.example.settle.schedule.ReportMailer#sendAsync", "settle.nightly", "health.ping"}: e.append("REQ-108a coexisting: %s" % [c.get("name") for c in co])
    ps = d.get("parallel_safety") or {}
    if ps.get("verdict") != "shared_scan" or {x["name"] for x in ps.get("tables", [])} != {"ORDERS", "SETTLEMENT"}: e.append("REQ-110a safety: %s" % ps)
    ov = set(t.get("overrides") or [])
    for need in ("--app.settle.cron=${FIRE_CRON}", "--spring.batch.job.enabled=false", "--app.rate.delay=PT24H", "--app.rate.initial=PT24H", "--app.report.cron=-", "--spring.quartz.auto-startup=false"):
        if need not in ov: e.append("REQ-164a overrides 누락: %s" % need)
    return e


def _chk_s_purge(output, fixture):           # #3 REQ-102b
    t = (_extract_json(output) or {}).get("trigger") or {}
    return [] if t.get("kind") == "scheduled.hardcoded" and t.get("value") == "0 0 3 * * *" else ["REQ-102b trigger: %s" % t]


def _chk_s_refresh(output, fixture):         # #4 REQ-164b
    t = (_extract_json(output) or {}).get("trigger") or {}; ov = set(t.get("overrides") or [])
    return [] if {"--app.rate.delay=PT1H", "--app.rate.initial=${FIRE_INITIAL_DELAY}"} <= ov else ["REQ-164b overrides: %s" % sorted(ov)]


def _chk_s_quartz(output, fixture):          # #5 REQ-104a
    d = _extract_json(output) or {}; q = d.get("quartz") or {}; e = []
    if (d.get("trigger") or {}).get("kind") != "quartz.jdbc": e.append("REQ-104a kind")
    if not q.get("job_class", "").endswith("NightlyReportJob") or q.get("trigger_key") != "settle.nightlyTrigger" or q.get("cron_property") != "app.quartz.cron" or q.get("table_prefix") != "QRTZ_": e.append("REQ-104a quartz: %s" % q)
    if d.get("file_stem") != "settle-nightly" or d.get("pascal_name") != "SettleNightly": e.append("REQ-104a stem/pascal")
    return e


def _chk_s_env(output, fixture):             # #6 REQ-145a
    d = _extract_json(output) or {}; q = d.get("quartz") or {}; sl = d.get("shedlock") or {}; iso = (d.get("isolation") or {}).get("db_per_test") or {}; e = []
    if (q.get("job_store_type"), q.get("table_prefix"), q.get("clustered"), q.get("datasource")) != ("jdbc", "QRTZ_", False, "primary"): e.append("REQ-145a quartz: %s" % q)
    if (sl.get("present"), sl.get("provider"), sl.get("using_db_time"), sl.get("datasource")) != (True, "JdbcTemplateLockProvider", False, "primary"): e.append("REQ-145a shedlock: %s" % sl)
    if (iso.get("supported"), iso.get("ddl_strategy")) != (True, "files"): e.append("REQ-145a isolation: %s" % iso)
    if (d.get("scheduled") or {}).get("launcher_class") != "org.springframework.boot.loader.launch.PropertiesLauncher": e.append("REQ-145a launcher_class")
    return e


def _chk_s_plan(output, fixture):            # #7 REQ-143a
    d = _extract_json(output) or {}; ids = {tc["id"]: tc for tc in d.get("test_cases", [])}; e = []
    for need in ("happyPath_settleDaily_invoke", "happyPath_settleDaily_property", "noTarget_settleDaily", "lockHeld_settleDaily"):
        if need not in ids: e.append("REQ-143a missing %s" % need)
    if ids.get("lockHeld_settleDaily", {}).get("path") != "inject": e.append("REQ-143a lockHeld path")
    return e


def _chk_s_depmap(output, fixture):          # #8 REQ-144c
    d = Path(fixture["_project_dir"]) / ".bbtg/artifacts/dependency-map"
    files = sorted(d.glob("*.md"), key=lambda f: f.stat().st_mtime) if d.exists() else []
    text = files[-1].read_text(encoding="utf-8") if files else ""
    e = []
    if "SettleScheduler.settleDaily" not in text: e.append("REQ-144c root")
    if "[Table] ORDERS" not in text or "[Table] SETTLEMENT" not in text: e.append("REQ-144c tables")
    return e


def _chk_s_ctc_valid(output, fixture):       # #9 REQ-137, 142
    return [] if '"valid": true' in output else ["REQ-142 scheduled-valid 가 통과하지 않음: %s" % output[-400:]]


def _chk_s_ctc_invalid(output, fixture):     # #10 REQ-137
    need = ("[SB1]", "[SB2]", "[SB3]", "[SB4]", "[SB5]", "[SB6]", "[SB7]")
    missing = [n for n in need if n not in output]
    return [] if not missing else ["REQ-137 scheduled-invalid 누락 규칙: %s" % missing]


_SP = lambda s, n: [sys.executable, str(s / n / "cli.py")]
SCHED_PRE_CASES = [
    {"id": "inspect-batch(sched-list)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--list"), "check": _chk_s_list},
    {"id": "inspect-batch(settleDaily)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--scheduled", "com.example.settle.schedule.SettleScheduler#settleDaily"), "check": _chk_s_settle},
    {"id": "inspect-batch(purgeExpired)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--scheduled", "com.example.settle.schedule.CleanupScheduler#purgeExpired"), "check": _chk_s_purge},
    {"id": "inspect-batch(refresh)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--scheduled", "com.example.settle.schedule.RateRefresher#refresh"), "check": _chk_s_refresh},
    {"id": "inspect-batch(quartz-nightly)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--quartz", "settle.nightly"), "check": _chk_s_quartz},
    {"id": "prepare-test-env(scheduled)", "cmd": lambda s, p, f: _SP(s, "prepare-test-env") + ["--path", str(p)], "check": _chk_s_env},
    {"id": "plan-tests(scheduled)", "cmd": lambda s, p, f: _SP(s, "plan-tests") + ["--entry-kind", "scheduled", "--batch-map", str(p / f["batch_map"]), "--output", str(p / ".bbtg/artifacts/test-plan")], "check": _chk_s_plan},
    {"id": "dependency-map(scheduled)", "cmd": lambda s, p, f: _SP(s, "dependency-map") + ["--entry-kind", "scheduled", "--batch-map", str(p / f["batch_map"]), "--src-root", str(p / "src/main/java")], "check": _chk_s_depmap},
    {"id": "check-test-code(scheduled-valid)", "cmd": lambda s, p, f: _SP(s, "check-test-code") + ["--profile", "scheduled", "--batch-map", str(p / f["batch_map"]), "--java-file", str(TESTS / "validate-fixtures/scheduled-valid/SettleSchedulerSettleDailyScheduledBlackBoxTest.java"), "--internal-package", "com.example.settle"], "check": _chk_s_ctc_valid},
    {"id": "check-test-code(scheduled-invalid)", "cmd": lambda s, p, f: _SP(s, "check-test-code") + ["--profile", "scheduled", "--batch-map", str(p / f["batch_map"]), "--java-file", str(TESTS / "validate-fixtures/scheduled-invalid/BadScheduledBlackBoxTest.java"), "--internal-package", "com.example.settle"], "check": _chk_s_ctc_invalid, "expect_exit_nonzero": True},
]
FIXTURES["springboot-scheduled"] = {
    "build_system": "maven", "framework": "spring-boot", "orm": "mybatis", "src_root": "src/main/java",
    "base_package": "com.example.settle",
    "skills": [],                       # 기존 스킬 루프는 쓰지 않고 pre_cases 10건만 — 1차 체커의 Controller 전제가 맞지 않는다
    "controller": "src/main/java/com/example/settle/schedule/SettleScheduler.java", "controller_method": "settleDaily",
    "service": "src/main/java/com/example/settle/schedule/SettleScheduler.java", "service_method": "settleDaily",
    "batch_map": ".bbtg/artifacts/batch-map/settle-scheduler-settle-daily.json", "entry_kind": "scheduled",
    "expected_java_version": "17", "expected_boot_version": "3.2.5", "expected_rdbms": "mysql",
    "expected_artifact_file": "settle-scheduled-1.0.0-SNAPSHOT.jar",
    "pre_cases": SCHED_PRE_CASES, "extra_cases": [],
}


# ─── 메시지 리스너(3a차) fixture: springboot-listener ───
# 정본: 요구사항명세 부록 A #1~#10. 이 케이스들은 구현 전 CLI 계약(--listener, --entry-kind listener,
# --profile listener)에 맞춰 먼저 작성됐다(red 로 시작).

_L_PKG = "com.example.order.listener."


def _l_dig(data, *keys):
    cur = data
    for key in keys:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(key)
    return cur


def _chk_l_list(output, fixture):            # #1 REQ-201a, 202a, 215a
    d = _extract_json(output) or {}
    names = sorted(e["name"] for e in d.get("entry_points", []) if e.get("kind") == "message_listener")
    want = sorted(_L_PKG + n for n in (
        "OrderEventListener#onOrderCreated", "PaymentListener#onPayment", "StatsListener#onPageView",
        "AuditListener#onAudit", "CouponListener#onCoupon", "SlowListener#onSlow",
        "InventoryListener#onStock", "TallyListener#onTally", "SlowRabbitListener#onSlow"))
    errs = []
    if names != want:
        errs.append("REQ-201a/202a 리스너 행: %s" % names)
    index_path = Path(fixture["_project_dir"]) / ".bbtg/artifacts/batch-map/index.json"
    index = json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else {}
    kinds = index.get("kinds") or d.get("kinds") or {}
    if kinds.get("message_listener") != 9:
        errs.append("REQ-215a index.json kinds.message_listener: %s" % kinds)
    return errs


def _chk_l_order(output, fixture):           # #2 REQ-201c, 203a, 205a, 207a, 208, 216a
    d = _extract_json(output) or {}; e = []
    if _l_dig(d, "destination", "name") != "orders": e.append("destination.name: %s" % d.get("destination"))
    if _l_dig(d, "group", "id") != "order-svc": e.append("group.id: %s" % d.get("group"))
    if _l_dig(d, "correlation", "field") != "orderId": e.append("correlation.field: %s" % d.get("correlation"))
    if _l_dig(d, "isolation", "mode") != "shared_correlated": e.append("isolation.mode: %s" % d.get("isolation"))
    if _l_dig(d, "error_handling", "dlt", "topic") != "orders.DLT": e.append("error_handling.dlt.topic: %s" % d.get("error_handling"))
    if _l_dig(d, "serialization", "error_handling_deserializer") is not True: e.append("serialization: %s" % d.get("serialization"))
    co = [c.get("name", "") for c in d.get("coexisting") or []]
    if not any(n.endswith("OutboxPublisher#publishPending") for n in co): e.append("REQ-216a coexisting: %s" % co)
    return e


def _chk_l_payment(output, fixture):         # #3 REQ-203b, 206a
    d = _extract_json(output) or {}; e = []
    if _l_dig(d, "destination", "externalized") is not False: e.append("destination.externalized: %s" % d.get("destination"))
    if _l_dig(d, "reply", "destination") != "payment-results": e.append("reply.destination: %s" % d.get("reply"))
    return e


def _chk_l_stats(output, fixture):           # #4 REQ-208, 209
    d = _extract_json(output) or {}; e = []
    if _l_dig(d, "correlation", "mode") != "none": e.append("correlation.mode: %s" % d.get("correlation"))
    if _l_dig(d, "isolation", "mode") != "isolated_instance": e.append("isolation.mode: %s" % d.get("isolation"))
    return e


def _chk_l_inventory(output, fixture):       # #5 REQ-202b
    d = _extract_json(output) or {}; e = []
    if d.get("broker") != "rabbitmq": e.append("broker: %s" % d.get("broker"))
    if _l_dig(d, "rabbit", "routes", "input", "exchange") != "inventory": e.append("routes.input: %s" % _l_dig(d, "rabbit", "routes"))
    if _l_dig(d, "rabbit", "routes", "dlq", "queue") != "stock.dlq": e.append("routes.dlq: %s" % _l_dig(d, "rabbit", "routes"))
    return e


def _chk_l_depmap(output, fixture):          # #6 REQ-250a
    d = Path(fixture["_project_dir"]) / ".bbtg/artifacts/dependency-map"
    files = sorted(d.glob("*.md"), key=lambda f: f.stat().st_mtime) if d.exists() else []
    text = files[-1].read_text(encoding="utf-8") if files else ""
    return [] if "OrderLedgerMapper" in text else ["REQ-250a OrderLedgerMapper 호출에 도달하지 못함"]


def _chk_l_env(output, fixture):             # #7 REQ-217, 218
    d = _extract_json(output) or {}; e = []
    types = {b.get("type") for b in d.get("brokers") or []}
    if not {"kafka", "rabbitmq"} <= types: e.append("brokers[]: %s" % sorted(t for t in types if t))
    for need in ("apache/kafka:3.8.0", "rabbitmq:3.13-management"):
        if need not in output: e.append("compose 이미지 누락: %s" % need)
    # compose 서비스 키는 앵커 정규식으로 검사한다(이미지 태그의 `kafka:` 등과 구분). JSON 문자열에 박힌 \n 도 풀어서 본다.
    text = output + "\n" + output.replace("\\n", "\n")
    for service in ("kafka", "rabbitmq", "listener", "listener-isolated"):
        if not re.search(r"(?m)^\s{2}%s:\s*$" % re.escape(service), text):
            e.append("compose 서비스 키 누락: %s" % service)
    return e


def _chk_l_plan(output, fixture):            # #8 REQ-248a
    d = _extract_json(output) or {}; ids = sorted(tc["id"] for tc in d.get("test_cases", []))
    want = ["duplicateDelivery_onOrderCreated", "happyPath_onOrderCreated", "invalidPayload_onOrderCreated", "poisonMessage_onOrderCreated"]
    return [] if ids == want else ["REQ-248a 케이스: %s" % ids]


def _chk_l_ctc_valid(output, fixture):       # #9 REQ-240~247 (valid)
    return [] if '"valid": true' in output else ["listener-valid 가 통과하지 않음: %s" % output[-400:]]


def _chk_l_ctc_invalid(output, fixture):     # #10 REQ-240, 243, 244, 246 (invalid)
    missing = [n for n in ("[LB1]", "[LB4]", "[LB5]", "[LB7]") if n not in output]
    return [] if not missing else ["listener-invalid 누락 규칙: %s" % missing]


def _l_stage_startup(project_dir):
    """#4 입력: 커밋된 listener-startup.json 을 test-env 산출물 위치로 복사한다."""
    target = Path(project_dir) / ".bbtg/artifacts/test-env"
    target.mkdir(parents=True, exist_ok=True)
    shutil.copy(Path(project_dir) / ".bbtg-fixture/listener-startup.json", target / "listener-startup.json")


def _l_stats_cmd(skills_dir, project_dir, fixture):
    _l_stage_startup(project_dir)
    return _ib(skills_dir, "--path", str(project_dir), "--listener", _L_PKG + "StatsListener#onPageView")


LISTENER_PRE_CASES = [
    {"id": "inspect-batch(listener-list)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--list"), "check": _chk_l_list},
    {"id": "inspect-batch(onOrderCreated)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--listener", _L_PKG + "OrderEventListener#onOrderCreated"), "check": _chk_l_order},
    {"id": "inspect-batch(onPayment)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--listener", _L_PKG + "PaymentListener#onPayment"), "check": _chk_l_payment},
    {"id": "inspect-batch(onPageView)", "cmd": _l_stats_cmd, "check": _chk_l_stats},
    {"id": "inspect-batch(onStock)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--listener", _L_PKG + "InventoryListener#onStock"), "check": _chk_l_inventory},
    {"id": "dependency-map(listener)", "cmd": lambda s, p, f: _SP(s, "dependency-map") + ["--entry-kind", "listener", "--batch-map", str(p / f["batch_map"]), "--src-root", str(p / "src/main/java")], "check": _chk_l_depmap},
    {"id": "prepare-test-env(listener)", "cmd": lambda s, p, f: _SP(s, "prepare-test-env") + ["--path", str(p)], "check": _chk_l_env},
    {"id": "plan-tests(listener)", "cmd": lambda s, p, f: _SP(s, "plan-tests") + ["--entry-kind", "listener", "--batch-map", str(p / f["batch_map"]), "--output", str(p / ".bbtg/artifacts/test-plan")], "check": _chk_l_plan},
    {"id": "check-test-code(listener-valid)", "cmd": lambda s, p, f: _SP(s, "check-test-code") + ["--profile", "listener", "--batch-map", str(p / f["batch_map"]), "--java-file", str(TESTS / "validate-fixtures/listener-valid/OrderEventListenerOnOrderCreatedListenerBlackBoxTest.java"), "--internal-package", "com.example.order"], "check": _chk_l_ctc_valid},
    {"id": "check-test-code(listener-invalid)", "cmd": lambda s, p, f: _SP(s, "check-test-code") + ["--profile", "listener", "--batch-map", str(p / f["batch_map"]), "--java-file", str(TESTS / "validate-fixtures/listener-invalid/BadListenerBlackBoxTest.java"), "--internal-package", "com.example.order"], "check": _chk_l_ctc_invalid, "expect_exit_nonzero": True},
]
FIXTURES["springboot-listener"] = {
    "build_system": "maven", "framework": "spring-boot", "orm": "mybatis", "src_root": "src/main/java",
    "base_package": "com.example.order",
    "skills": [],                       # 기존 스킬 루프는 쓰지 않고 pre_cases 10건만 — Controller 전제가 맞지 않는다
    "controller": "src/main/java/com/example/order/listener/OrderEventListener.java", "controller_method": "onOrderCreated",
    "service": "src/main/java/com/example/order/listener/OrderEventListener.java", "service_method": "onOrderCreated",
    "batch_map": ".bbtg/artifacts/batch-map/order-event-listener-on-order-created.json", "entry_kind": "listener",
    "expected_java_version": "17", "expected_boot_version": "3.2.5", "expected_rdbms": "mysql",
    "expected_artifact_file": "order-listener-1.0.0-SNAPSHOT.jar",
    "pre_cases": LISTENER_PRE_CASES, "extra_cases": [],
}


# ─── DB 저장 잡(3b차) fixture: springboot-dbjob ───
# 정본: 요구사항명세 부록 A #1~#10. 이 케이스들은 구현 전 CLI 계약(--dbjob, --entry-kind dbjob,
# --profile dbjob)에 맞춰 먼저 작성됐다(red 로 시작).

_D = "jobrunr:"
_S = "dbscheduler:"
_D_NAMES = sorted((
    "jobrunr:settle-daily", "jobrunr:weekly-report", "jobrunr:chain-kickoff", "jobrunr:heartbeat",
    "dbscheduler:purge-expired", "dbscheduler:partner-sync", "dbscheduler:notify-user",
    "dbscheduler:send-mail", "dbscheduler:rebuild-cache"))


def _chk_d_list(output, fixture):            # #1 REQ-311a
    d = _extract_json(output) or {}
    names = sorted(e["name"] for e in d.get("entry_points", []) if e.get("kind") == "db_job")
    errs = []
    if names != _D_NAMES:
        errs.append("REQ-311a db_job 행: %s" % names)
    index_path = Path(fixture["_project_dir"]) / ".bbtg/artifacts/batch-map/index.json"
    index = json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else {}
    kinds = index.get("kinds") or d.get("kinds") or {}
    if kinds.get("db_job") != 9:
        errs.append("index.json kinds.db_job: %s" % kinds)
    return errs


def _chk_d_settle(output, fixture):          # #2 REQ-312a, 314a
    d = _extract_json(output) or {}; e = []
    if d.get("adapter") != "jobrunr_v9": e.append("adapter: %s" % d.get("adapter"))
    if _l_dig(d, "isolation", "mode") != "isolated_instance": e.append("isolation.mode: %s" % d.get("isolation"))
    if _l_dig(d, "trigger", "mode") != "nudge": e.append("trigger.mode: %s" % d.get("trigger"))
    overrides = _l_dig(d, "trigger", "overrides") or []
    if not any(o.endswith("enabled=true") for o in overrides): e.append("trigger.overrides 에 enabled=true 없음: %s" % overrides)
    if "--app.dbs.sync-schedule=-" not in overrides: e.append("trigger.overrides 에 --app.dbs.sync-schedule=- 없음: %s" % overrides)
    return e


def _chk_d_purge(output, fixture):           # #3 REQ-312a
    d = _extract_json(output) or {}; e = []
    if _l_dig(d, "trigger", "kind") != "dbscheduler.recurring": e.append("trigger.kind: %s" % d.get("trigger"))
    if _l_dig(d, "trigger", "mode") != "nudge": e.append("trigger.mode: %s" % d.get("trigger"))
    if _l_dig(d, "isolation", "mode") != "isolated_instance": e.append("isolation.mode: %s" % d.get("isolation"))
    return e


def _chk_d_notify(output, fixture):          # #4 REQ-314b
    d = _extract_json(output) or {}; e = []
    if _l_dig(d, "data", "encoding") != "java_builtin": e.append("data.encoding: %s" % d.get("data"))
    if _l_dig(d, "correlation", "mode") != "payload_field": e.append("correlation.mode: %s" % d.get("correlation"))
    if _l_dig(d, "isolation", "mode") != "shared_correlated": e.append("isolation.mode: %s" % d.get("isolation"))
    return e


def _chk_d_sendmail(output, fixture):        # #5 REQ-314b
    d = _extract_json(output) or {}; e = []
    if _l_dig(d, "data", "encoding") != "java_custom": e.append("data.encoding: %s" % d.get("data"))
    if _l_dig(d, "trigger", "path") != "inject": e.append("trigger.path: %s" % d.get("trigger"))
    return e


def _chk_d_depmap(output, fixture):          # #6 REQ-312a
    d = Path(fixture["_project_dir"]) / ".bbtg/artifacts/dependency-map"
    files = sorted(d.glob("*.md"), key=lambda f: f.stat().st_mtime) if d.exists() else []
    text = files[-1].read_text(encoding="utf-8") if files else ""
    return [] if "NotificationMapper" in text else ["NotificationMapper 호출에 도달하지 못함"]


def _chk_d_env(output, fixture):             # #7 REQ-312a
    d = _extract_json(output) or {}; e = []
    libs = sorted(x.get("lib") for x in _l_dig(d, "dbjob", "libs") or [] if isinstance(x, dict))
    if libs != ["dbscheduler", "jobrunr"]: e.append("dbjob.libs: %s" % libs)
    if not (_l_dig(d, "dbjob", "ddl", "strategy") or _l_dig(d, "ddl", "strategy")): e.append("ddl.strategy 기록 없음")
    text = output + "\n" + output.replace("\\n", "\n")
    for service in ("dbjob", "dbjob-isolated"):
        if not re.search(r"(?m)^\s{2}%s:\s*(?:#.*)?$" % re.escape(service), text):
            e.append("compose 서비스 키 누락: %s" % service)
    return e


def _chk_d_plan(output, fixture):            # #8 REQ-312a
    d = _extract_json(output) or {}; ids = [tc["id"] for tc in d.get("test_cases", [])]
    errs = ["%s_ 케이스 없음: %s" % (p, ids) for p in ("success", "failure", "dataVariant") if not any(i.startswith(p + "_") for i in ids)]
    return errs


def _chk_d_ctc_valid(output, fixture):       # #9 REQ-369d (valid)
    return [] if '"valid": true' in output else ["dbjob-valid 가 통과하지 않음: %s" % output[-400:]]


def _chk_d_ctc_invalid(output, fixture):     # #10 REQ-369d (invalid)
    missing = [n for n in ("[DB1]", "[DB2]", "[DB3]", "[DB4]", "[DB5]", "[DB6]", "[DB7]") if n not in output]
    return [] if not missing else ["dbjob-invalid 누락 규칙: %s" % missing]


def _d_stage_startup(project_dir):
    """#2·#5 입력: 커밋된 dbjob-startup.json 을 test-env 산출물 위치로 복사한다."""
    target = Path(project_dir) / ".bbtg/artifacts/test-env"
    target.mkdir(parents=True, exist_ok=True)
    shutil.copy(Path(project_dir) / ".bbtg-fixture/dbjob-startup.json", target / "dbjob-startup.json")


def _d_dbjob_cmd(name):
    def cmd(skills_dir, project_dir, fixture):
        _d_stage_startup(project_dir)
        return _ib(skills_dir, "--path", str(project_dir), "--dbjob", name)
    return cmd


_D_VALID = [("JobrunrSettleDailyDbJobBlackBoxTest.java", "jobrunr-settle-daily"),
            ("DbschedulerNotifyUserDbJobBlackBoxTest.java", "dbscheduler-notify-user"),
            ("DbschedulerSendMailDbJobBlackBoxTest.java", "dbscheduler-send-mail")]


def _d_ctc_valid_cmd(skills_dir, project_dir, fixture):
    """#9(#6): dbjob-valid 각 파일을 자기 batch-map 과 짝지어 3회 호출 — 셸 && 로 묶어 한 케이스로 집계한다."""
    parts = []
    for java, stem in _D_VALID:
        argv = _SP(skills_dir, "check-test-code") + ["--profile", "dbjob", "--batch-map", str(project_dir / (".bbtg/artifacts/batch-map/%s.json" % stem)),
               "--java-file", str(TESTS / "validate-fixtures/dbjob-valid" / java), "--internal-package", "com.example.dbjob"]
        parts.append(" ".join(shlex.quote(a) for a in argv))
    return ["bash", "-c", " && ".join(parts)]


DBJOB_PRE_CASES = [
    {"id": "inspect-batch(dbjob-list)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--list"), "check": _chk_d_list},
    {"id": "inspect-batch(settle-daily)", "cmd": _d_dbjob_cmd(_D + "settle-daily"), "check": _chk_d_settle},
    {"id": "inspect-batch(purge-expired)", "cmd": _d_dbjob_cmd(_S + "purge-expired"), "check": _chk_d_purge},
    {"id": "inspect-batch(notify-user)", "cmd": _d_dbjob_cmd(_S + "notify-user"), "check": _chk_d_notify},
    {"id": "inspect-batch(send-mail)", "cmd": _d_dbjob_cmd(_S + "send-mail"), "check": _chk_d_sendmail},
    {"id": "dependency-map(dbjob)", "cmd": lambda s, p, f: _SP(s, "dependency-map") + ["--entry-kind", "dbjob", "--batch-map", str(p / f["batch_map"]), "--src-root", str(p / "src/main/java")], "check": _chk_d_depmap},
    {"id": "prepare-test-env(dbjob)", "cmd": lambda s, p, f: _SP(s, "prepare-test-env") + ["--path", str(p)], "check": _chk_d_env},
    {"id": "plan-tests(dbjob)", "cmd": lambda s, p, f: _SP(s, "plan-tests") + ["--entry-kind", "dbjob", "--batch-map", str(p / f["batch_map"]), "--output", str(p / ".bbtg/artifacts/test-plan")], "check": _chk_d_plan},
    {"id": "check-test-code(dbjob-valid)", "cmd": _d_ctc_valid_cmd, "check": _chk_d_ctc_valid},
    {"id": "check-test-code(dbjob-invalid)", "cmd": lambda s, p, f: _SP(s, "check-test-code") + ["--profile", "dbjob", "--batch-map", str(p / f["batch_map"]), "--java-file", str(TESTS / "validate-fixtures/dbjob-invalid/BadDbJobBlackBoxTest.java"), "--internal-package", "com.example.dbjob"], "check": _chk_d_ctc_invalid, "expect_exit_nonzero": True},
]
FIXTURES["springboot-dbjob"] = {
    "build_system": "maven", "framework": "spring-boot", "orm": "mybatis", "src_root": "src/main/java",
    "base_package": "com.example.dbjob",
    "skills": [],                       # 기존 스킬 루프를 돌리지 않는다 — 빠지면 SKILL_TESTS 전체가 이 fixture 에 돌아 70/70 이 깨진다
    "controller": "src/main/java/com/example/dbjob/tasks/NotifyTaskConfig.java", "controller_method": "notifyUser",
    "service": "src/main/java/com/example/dbjob/service/NotifyService.java", "service_method": "notify",
    "batch_map": ".bbtg/artifacts/batch-map/dbscheduler-notify-user.json", "entry_kind": "dbjob",
    "expected_java_version": "17", "expected_boot_version": "3.5.16", "expected_rdbms": "mysql",
    "expected_artifact_file": "dbjob-app-1.0.0-SNAPSHOT.jar",
    "pre_cases": DBJOB_PRE_CASES, "extra_cases": [],
}

# ─── 배치 실행 형태 4a: 기존 4 fixture 골든 (REQ-594, REQ-526c) ───
def _chk_golden(output, fixture):
    return [] if "GOLDEN OK" in output else [output[-1200:]]


GOLDEN_PRE_CASES = [
    {"id": "inspect-batch(forms-golden)", "cmd": lambda s, p, f: [sys.executable, str(TESTS / "forms_golden.py"), "--compare", "inspect"], "check": _chk_golden},
    {"id": "prepare-test-env(forms-golden)", "cmd": lambda s, p, f: [sys.executable, str(TESTS / "forms_golden.py"), "--compare", "env"], "check": _chk_golden},
]
FIXTURES["golden"] = {
    "build_system": "-", "framework": "golden(4a 전후 비교)", "orm": "-", "src_root": "-",
    "skills": [], "pre_cases": GOLDEN_PRE_CASES, "extra_cases": [],
}


# ─── 배치 실행 형태 4a: spring-batch-plain (F2) — 구현 전 CLI 계약으로 먼저 작성(red) ───
_PL = "com.example.plain."
_CLJR = "org.springframework.batch.core.launch.support.CommandLineJobRunner"
_P_NAMES = ["archiveJob", "fixedMain", "legacyExport", "settle", "strictExport"]
_BATCH_KEYS = {"batch.db.url": "jvm_sysprop", "batch.db.user": "jvm_sysprop", "batch.db.password": "jvm_sysprop"}


def _vias(d):
    return {o.get("key"): o.get("via") for o in d.get("overrides") or []}


def _chk_p_list(output, fixture):            # REQ-501b, 502a·b, 505a, 510a·b
    d = _extract_json(output) or {}
    rows = {e["name"]: e for e in d.get("entry_points", [])}
    errs = [] if sorted(rows) == _P_NAMES else ["entries: %s" % sorted(rows)]
    for name in _P_NAMES:
        e = rows.get(name) or {}
        got = (e.get("runtime"), e.get("form"), e.get("kind"), e.get("lifecycle"))
        if got != ("spring", "F2", "batch_job", "terminating"):
            errs.append("%s: %s" % (name, got))
    if (rows.get("fixedMain") or {}).get("generation") != "unsupported":
        errs.append("fixedMain generation: %s" % (rows.get("fixedMain") or {}).get("generation"))
    return errs


def _chk_p_settle(output, fixture):          # REQ-510a·c, 504a, 521a
    d = _extract_json(output) or {}
    e = []
    rm = _l_dig(d, "launch", "runtime_main") or {}
    if rm != {"main": _PL + "SettleMain", "style": "annotation_context", "args_format": "<jobName> k=v...", "job_arg": "settle"}:
        e.append("runtime_main: %s" % rm)
    if _vias(d) != dict(_BATCH_KEYS, **{"partner.base-url": "jvm_sysprop"}):
        e.append("overrides: %s" % d.get("overrides"))
    if {(o.get("source") or {}).get("kind") for o in d.get("overrides") or []} != {"property_source"}:
        e.append("source kinds: %s" % d.get("overrides"))
    if "batchKey" not in (_l_dig(d, "launch", "job_parameters") or []):
        e.append("job_parameters: %s" % _l_dig(d, "launch", "job_parameters"))
    if (d.get("generation"), d.get("probe")) != ("supported", {"required": True, "verified": None}):
        e.append("generation/probe: %s %s" % (d.get("generation"), d.get("probe")))
    if _l_dig(d, "exit_code", "mapping") != {"COMPLETED": 0, "otherwise": 1}:
        e.append("exit_code: %s" % d.get("exit_code"))
    if (d.get("runtime"), d.get("form"), _l_dig(d, "launch", "identity_param", "name")) != ("spring", "F2", "bbtg.tid"):
        e.append("runtime/form/identity: %s %s %s" % (d.get("runtime"), d.get("form"), _l_dig(d, "launch", "identity_param")))
    return e


def _chk_p_archive(output, fixture):         # REQ-510b·c, 504b
    d = _extract_json(output) or {}
    e = []
    rm = _l_dig(d, "launch", "runtime_main") or {}
    if rm != {"main": _CLJR, "style": "command_line_job_runner", "args_format": "<xml> <jobId> k=v...", "job_arg": "archiveJob", "xml": "jobs/archive-job.xml"}:
        e.append("runtime_main: %s" % rm)
    if _vias(d) != _BATCH_KEYS or {(o.get("source") or {}).get("kind") for o in d.get("overrides") or []} != {"placeholder"}:
        e.append("overrides: %s" % d.get("overrides"))
    if _l_dig(d, "exit_code", "mapping") != {"COMPLETED": 0, "FAILED": 1, "JOB_NOT_PROVIDED": 2, "NO_SUCH_JOB": 2, "default": 1}:
        e.append("exit_code: %s" % d.get("exit_code"))
    if "batchKey" not in (_l_dig(d, "launch", "job_parameters") or []):
        e.append("job_parameters: %s" % _l_dig(d, "launch", "job_parameters"))
    if [s.get("name") for s in d.get("steps", [])] != ["archiveStep"]:
        e.append("steps: %s" % d.get("steps"))
    return e


def _chk_p_legacy(output, fixture):          # REQ-504d1, 521a(classpath 파일 → overlay_file)
    d = _extract_json(output) or {}
    e = []
    if _vias(d) != {"legacy.db.url": "overlay_file", "legacy.db.user": "overlay_file", "legacy.db.password": "overlay_file"}:
        e.append("overrides: %s" % d.get("overrides"))
    if {(o.get("source") or {}).get("file") for o in d.get("overrides") or []} != {"legacy-db.properties"}:
        e.append("source files: %s" % d.get("overrides"))
    if _l_dig(d, "launch", "runtime_main", "main") != _PL + "LegacyMain" or _l_dig(d, "launch", "runtime_main", "args_format") != "k=v...":
        e.append("runtime_main: %s" % _l_dig(d, "launch", "runtime_main"))
    return e


def _chk_p_strict(output, fixture):          # REQ-525d·521 (프로브 결과 소비 — 4b: overlay_file 폴백으로 verified, spec §8.3·§15)
    d = _extract_json(output) or {}
    e = []
    if _vias(d) != {"strict.db.url": "overlay_file", "strict.db.user": "overlay_file", "strict.db.password": "overlay_file"}:
        e.append("vias (expected overlay_file from probe fallback): %s" % d.get("overrides"))
    if {(o.get("source") or {}).get("file") for o in d.get("overrides") or []} != {"strict.properties"}:
        e.append("source files: %s" % d.get("overrides"))
    if d.get("generation") != "supported" or d.get("generation_reasons"):
        e.append("generation: %s %s" % (d.get("generation"), d.get("generation_reasons")))
    if d.get("probe") != {"required": True, "verified": True}:
        e.append("probe: %s" % d.get("probe"))
    return e


def _chk_p_fixed(output, fixture):           # REQ-510a(고정 키 → bbtg.tid 를 실을 수 없음)
    d = _extract_json(output) or {}
    ok = d.get("generation") == "unsupported" and any(r.startswith("trigger_unavailable:") for r in d.get("generation_reasons") or [])
    return [] if ok else ["fixedMain: %s %s" % (d.get("generation"), d.get("generation_reasons"))]


def _chk_p_env(output, fixture):             # REQ-526a·b·d
    d = _extract_json(output) or {}
    rt = d.get("runtime") or {}
    compose = (d.get("recipes") or {}).get("compose_batch_plain") or ""
    docker = (d.get("recipes") or {}).get("dockerfile_batch_plain") or ""
    e = []
    if (rt.get("runtime"), rt.get("adapter"), rt.get("strategy"), (rt.get("checks") or {}).get("resolved")) != ("spring", "spring6", "copy_dependencies", False):
        e.append("runtime: %s" % rt)
    if rt.get("container_db") != {"url": "jdbc:mysql://db:3306/plaindb?connectionTimeZone=UTC", "user": "plain_user", "password": "plain_pass"}:
        e.append("container_db: %s" % rt.get("container_db"))
    need = ['entrypoint: ["java", "-cp", "/bbtg-overlay:/app/app.jar:/app/lib/*"]', "    networks: [bbtg-sandbox]\n",
            "  bbtg-sandbox: { internal: true }", "JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}", "profiles: [batch]",
            '"./jacoco-agent:/jacoco"', '"./jacoco-output:/jacoco-output"']
    e += ["compose missing %r" % n for n in need if n not in compose]
    if compose.count("    networks: [default, bbtg-sandbox]\n") != 2:
        e.append("db/wiremock must join default + bbtg-sandbox")
    if any(t in compose for t in ("BOOT-INF", "-jar", "PropertiesLauncher")):
        e.append("Boot loader literal in non-Boot compose")
    if docker != "FROM eclipse-temurin:17-jre\nCOPY target/plain-batch-1.0.0-SNAPSHOT.jar /app/app.jar\nCOPY target/bbtg-lib /app/lib\n":
        e.append("Dockerfile: %r" % docker)
    return e


def _p_strict_cmd(skills_dir, project_dir, fixture):
    """커밋된 forms-probe.json 을 임시 사본의 test-env 로 복사해 판정한다 (fixture 디렉터리를 오염시키지 않는다)."""
    tmp_root = Path(tempfile.mkdtemp(prefix="rt-forms-"))
    atexit.register(shutil.rmtree, str(tmp_root), ignore_errors=True)   # 명령은 호출 뒤에 실행되므로 종료 시 정리
    tmp = tmp_root / "p"
    shutil.copytree(project_dir, tmp, ignore=shutil.ignore_patterns("target", ".bbtg"))
    (tmp / ".bbtg/artifacts/test-env").mkdir(parents=True)
    shutil.copy(project_dir / ".bbtg-fixture/forms-probe.json", tmp / ".bbtg/artifacts/test-env/forms-probe.json")
    return _ib(skills_dir, "--path", str(tmp), "--job", "strictExport", "--no-save")


PLAIN_PRE_CASES = [
    {"id": "inspect-batch(forms-plain-list)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--list"), "check": _chk_p_list},
    {"id": "inspect-batch(forms-settle)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--job", "settle"), "check": _chk_p_settle},
    {"id": "inspect-batch(forms-archive)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--job", "archiveJob"), "check": _chk_p_archive},
    {"id": "inspect-batch(forms-legacy)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--job", "legacyExport"), "check": _chk_p_legacy},
    {"id": "inspect-batch(forms-strict-probe)", "cmd": _p_strict_cmd, "check": _chk_p_strict},
    {"id": "inspect-batch(forms-fixed)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--job", "fixedMain"), "check": _chk_p_fixed},
    {"id": "prepare-test-env(forms-plain)", "cmd": lambda s, p, f: _SP(s, "prepare-test-env") + ["--path", str(p)], "check": _chk_p_env},
]
FIXTURES["spring-batch-plain"] = {
    "build_system": "maven", "framework": "spring-framework + spring-batch (F2)", "orm": "jdbc", "src_root": "src/main/java",
    "base_package": "com.example.plain", "skills": [], "pre_cases": PLAIN_PRE_CASES, "extra_cases": [],
}


# ─── 배치 실행 형태 4a: springboot-resident (F6a) — 구현 전 CLI 계약(--resident)으로 먼저 작성(red) ───
_RP = "com.example.resident.loop."
_R_LOOPS = [_RP + "HeartbeatRunner#run", _RP + "MetricsReporter#onReady", _RP + "OutboxPoller#start"]
_R_CLEANUP = "com.example.resident.schedule.CleanupScheduler#purge"


def _chk_r_list(output, fixture):            # REQ-501a, 502b, 505a, 513a·b
    d = _extract_json(output) or {}
    rows = {e["name"]: e for e in d.get("entry_points", [])}
    errs = [] if sorted(rows) == sorted(_R_LOOPS + [_R_CLEANUP]) else ["entries: %s" % sorted(rows)]
    for name in _R_LOOPS:
        e = rows.get(name) or {}
        if (e.get("runtime"), e.get("form"), e.get("kind"), e.get("lifecycle")) != ("boot", "F6a", "resident_loop", "resident"):
            errs.append("%s: %s" % (name, {k: e.get(k) for k in ("runtime", "form", "kind", "lifecycle")}))
    c = rows.get(_R_CLEANUP) or {}
    if (c.get("form"), c.get("lifecycle"), c.get("kind")) != ("F6b", "resident", "scheduled_method"):
        errs.append("cleanup: %s" % {k: c.get(k) for k in ("form", "lifecycle", "kind")})
    index_path = Path(fixture["_project_dir"]) / ".bbtg/artifacts/batch-map/index.json"
    kinds = (json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else d).get("kinds") or {}
    if kinds.get("resident_loop") != 3 or kinds.get("runner") != 0:
        errs.append("kinds: %s" % kinds)
    return errs


def _chk_r_heartbeat(output, fixture):       # REQ-513a·d·e, 542c
    d = _extract_json(output) or {}
    e = []
    if _l_dig(d, "observe", "target") != {"kind": "db_write", "table": "heartbeat", "access": "insert", "predicate": None}:
        e.append("target: %s" % _l_dig(d, "observe", "target"))
    if (_l_dig(d, "observe", "window_s"), _l_dig(d, "observe", "min_effects")) != (60, 1):
        e.append("observe: %s" % d.get("observe"))
    if (_l_dig(d, "loop", "hook"), _l_dig(d, "loop", "threading"), _l_dig(d, "loop", "period", "source", "key")) != ("runner", "threaded", "app.heartbeat.period-ms"):
        e.append("loop: %s" % d.get("loop"))
    if sorted(d.get("cohabitants_uncontrolled") or []) != [_RP + "MetricsReporter#onReady", _RP + "OutboxPoller#start"]:
        e.append("uncontrolled: %s" % d.get("cohabitants_uncontrolled"))
    cleanup = next((c for c in d.get("cohabitants") or [] if c.get("name") == _R_CLEANUP), {})
    if (cleanup.get("controllable"), cleanup.get("disable_args")) != (True, ["--app.cleanup.cron=-"]):
        e.append("cleanup cohabitant: %s" % cleanup)
    if "--app.cleanup.cron=-" not in (_l_dig(d, "trigger", "overrides") or []):
        e.append("trigger.overrides: %s" % _l_dig(d, "trigger", "overrides"))
    if (d.get("file_stem"), d.get("pascal_name"), d.get("generation"), _l_dig(d, "isolation", "mode")) != ("heartbeat-runner-run", "HeartbeatRunnerRun", "supported", "db_per_test"):
        e.append("stem/gen/iso: %s %s %s %s" % (d.get("file_stem"), d.get("pascal_name"), d.get("generation"), _l_dig(d, "isolation", "mode")))
    return e


def _chk_r_outbox(output, fixture):          # REQ-513e, 541a
    d = _extract_json(output) or {}
    e = []
    if _l_dig(d, "observe", "target") != {"kind": "db_write", "table": "outbox", "access": "update", "predicate": "status = 'SENT'"}:
        e.append("target: %s" % _l_dig(d, "observe", "target"))
    if _l_dig(d, "effects", "url_properties") != ["partner.base-url"] or _l_dig(d, "external_isolation", "mode") != "url_prefix":
        e.append("effects/external: %s %s" % (d.get("effects"), d.get("external_isolation")))
    if (_l_dig(d, "loop", "hook"), _l_dig(d, "loop", "threading")) != ("post_construct", "threaded"):
        e.append("loop: %s" % d.get("loop"))
    if _l_dig(d, "loop", "period", "literal_ms") != 2000:
        e.append("loop.period.literal_ms: %s" % _l_dig(d, "loop", "period", "literal_ms"))
    return e


def _chk_r_metrics(output, fixture):         # REQ-513a (Ready inline)
    d = _extract_json(output) or {}
    ok = (_l_dig(d, "loop", "hook"), _l_dig(d, "loop", "threading"), _l_dig(d, "observe", "target", "table"), d.get("generation")) == \
        ("ready", "inline", "metrics_snapshot", "supported")
    return [] if ok else ["metrics: %s %s %s" % (d.get("loop"), d.get("observe"), d.get("generation"))]


def _chk_r_plan(output, fixture):            # REQ-505b (주기 키 → 주기 축소 케이스)
    d = _extract_json(output) or {}
    ids = sorted(tc["id"] for tc in d.get("test_cases", []))
    return [] if ids == ["happyPath_run_observed", "periodShrink_run_twice"] else ["plan ids: %s" % ids]


def _chk_r_depmap(output, fixture):          # REQ-505b
    d = Path(fixture["_project_dir"]) / ".bbtg/artifacts/dependency-map"
    files = sorted(d.glob("*.md"), key=lambda f: f.stat().st_mtime) if d.exists() else []
    text = files[-1].read_text(encoding="utf-8") if files else ""
    return [] if "[Resident]" in text and "[Table] HEARTBEAT" in text else ["dependency-map: %s" % text[:300]]


def _chk_r_ctc_valid(output, fixture):       # REQ-552a (valid)
    return [] if '"valid": true' in output else ["resident-valid 가 통과하지 않음: %s" % output[-400:]]


def _chk_r_ctc_invalid(output, fixture):     # REQ-552a (invalid)
    return [] if "[R-F1]" in output and "[SB" not in output else ["R-F1 위반 미검출 또는 [SB 규칙 혼입: %s" % output[-400:]]


RESIDENT_PRE_CASES = [
    {"id": "inspect-batch(resident-list)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--list"), "check": _chk_r_list},
    {"id": "inspect-batch(resident-heartbeat)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--resident", _RP + "HeartbeatRunner#run"), "check": _chk_r_heartbeat},
    {"id": "inspect-batch(resident-outbox)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--resident", _RP + "OutboxPoller#start"), "check": _chk_r_outbox},
    {"id": "inspect-batch(resident-metrics)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--resident", _RP + "MetricsReporter#onReady"), "check": _chk_r_metrics},
    {"id": "plan-tests(resident)", "cmd": lambda s, p, f: _SP(s, "plan-tests") + ["--entry-kind", "scheduled", "--batch-map", str(p / f["batch_map"]), "--output", str(p / ".bbtg/artifacts/test-plan")], "check": _chk_r_plan},
    {"id": "dependency-map(resident)", "cmd": lambda s, p, f: _SP(s, "dependency-map") + ["--entry-kind", "scheduled", "--batch-map", str(p / f["batch_map"]), "--src-root", str(p / "src/main/java")], "check": _chk_r_depmap},
    {"id": "check-test-code(resident-valid)", "cmd": lambda s, p, f: _SP(s, "check-test-code") + ["--profile", "scheduled", "--batch-map", str(p / f["batch_map"]), "--java-file", str(TESTS / "validate-fixtures/resident-valid/HeartbeatRunnerRunScheduledBlackBoxTest.java"), "--internal-package", "com.example.resident"], "check": _chk_r_ctc_valid},
    {"id": "check-test-code(resident-invalid)", "cmd": lambda s, p, f: _SP(s, "check-test-code") + ["--profile", "scheduled", "--batch-map", str(p / f["batch_map"]), "--java-file", str(TESTS / "validate-fixtures/resident-invalid/BadResidentScheduledBlackBoxTest.java"), "--internal-package", "com.example.resident"], "check": _chk_r_ctc_invalid, "expect_exit_nonzero": True},
]
FIXTURES["springboot-resident"] = {
    "build_system": "maven", "framework": "spring-boot (F6a resident loops)", "orm": "jdbc", "src_root": "src/main/java",
    "base_package": "com.example.resident", "skills": [],
    "batch_map": ".bbtg/artifacts/batch-map/heartbeat-runner-run.json", "entry_kind": "scheduled",
    "pre_cases": RESIDENT_PRE_CASES, "extra_cases": [],
}


# ─── 배치 실행 형태 4b: spring-quartz-plain (F3)·java-quartz (F5) — 탐지 구현(Task 8·11) 전 CLI 계약으로 먼저 작성(red) ───
_SQ_SETTLE, _SQ_ARCHIVE, _SQ_PURGE = "settleScheduler/settle.settleJob", "archiveSched/archive.archiveJob", "purgeScheduler/purge.purgeJob"
_SQ_SCHED_A, _SQ_SCHED_B = "schedA/report.dailyReport", "schedB/report.dailyReport"
_SQ_MAIN = "com.example.sq.QuartzApp"
_SQ_DB_KEYS = ("db.url", "db.user", "db.password")
_SQ_TRIGGER_KIND = {_SQ_SETTLE: "quartz.ram", _SQ_ARCHIVE: "quartz.jdbc", _SQ_PURGE: "quartz.ram", _SQ_SCHED_A: "quartz.jdbc", _SQ_SCHED_B: "quartz.jdbc"}
_JQ_HB, _JQ_LEDGER = "QuartzScheduler/ram.heartbeatJob", "ledgerSched/jdbc.ledgerJob"
_JQ_MAIN = "com.example.jq.QuartzMain"
_JQ_DB_KEYS = ("org.quartz.dataSource.main.URL", "org.quartz.dataSource.main.user", "org.quartz.dataSource.main.password")
_QZ_LIST_ROW = lambda e: (e.get("runtime"), e.get("form"), e.get("kind"))


def _chk_q_list(output, fixture, runtime, form, trigger_kinds):    # REQ-501b·c, 502b, 505a, 511d
    d = _extract_json(output) or {}
    rows = {e["name"]: e for e in d.get("entry_points", [])}
    errs = [] if sorted(rows) == sorted(trigger_kinds) else ["entries: %s" % sorted(rows)]
    for name, tkind in trigger_kinds.items():
        e = rows.get(name) or {}
        if _QZ_LIST_ROW(e) != (runtime, form, "quartz_job"):
            errs.append("%s: %s" % (name, _QZ_LIST_ROW(e)))
        if e.get("trigger_kind") != tkind:
            errs.append("%s trigger_kind: %s (want %s)" % (name, e.get("trigger_kind"), tkind))
    return errs


def _chk_q_entry(output, runtime, form, main, sched, tkind, mode, readiness, stem, table, db_keys, via, key_vias=None):
    """진입점 batch-map 공통 단언. via 는 db_keys 의 기대 재정의 경로, key_vias 는 키별 예외(크론 값은 -D 로 못 보내 overlay_file, Task 12 Ruling)."""
    d = _extract_json(output) or {}
    e = []
    if (d.get("runtime"), d.get("form"), d.get("kind")) != (runtime, form, "quartz_job"):
        e.append("runtime/form/kind: %s %s %s" % (d.get("runtime"), d.get("form"), d.get("kind")))
    if _l_dig(d, "quartz", "sched_name") != sched:
        e.append("quartz.sched_name: %s (want %s)" % (_l_dig(d, "quartz", "sched_name"), sched))
    if _l_dig(d, "trigger", "kind") != tkind:
        e.append("trigger.kind: %s (want %s)" % (_l_dig(d, "trigger", "kind"), tkind))
    if _l_dig(d, "injection", "mode") != mode:
        e.append("injection.mode: %s (want %s)" % (_l_dig(d, "injection", "mode"), mode))
    if _l_dig(d, "readiness", "kind") != readiness:
        e.append("readiness.kind: %s (want %s)" % (_l_dig(d, "readiness", "kind"), readiness))
    if _l_dig(d, "launch", "runtime_main", "main") != main:
        e.append("launch.runtime_main.main: %s" % _l_dig(d, "launch", "runtime_main"))
    if d.get("file_stem") != stem:
        e.append("file_stem: %s (want %s)" % (d.get("file_stem"), stem))
    target = _l_dig(d, "observe", "target") or {}
    if (target.get("kind"), target.get("table")) != ("db_write", table):
        e.append("observe.target: %s (want db_write %s)" % (target, table))
    vias = _vias(d)
    for key in db_keys:
        want = (key_vias or {}).get(key, via)
        if vias.get(key) != want:
            e.append("override %s via=%s (want %s)" % (key, vias.get(key), want))
    # 대상 자신의 스케줄 재정의(role schedule)만 본다 — 동거 작업 무력화 키(role cohabitant_schedule, spec §8.1·§9.1)는 하드코딩 대상에도 있다
    own = sorted(o.get("key") for o in d.get("overrides") or [] if o.get("role") == "schedule")
    if not any("cron" in k for k in db_keys) and own:
        e.append("hardcoded entry must have no own schedule override: %s" % own)
    if any("cron" in k for k in db_keys) and not own:
        e.append("config-cron entry must have a role=schedule override: %s" % sorted(vias))
    return e, d


def _chk_sqp_settle(output, fixture):        # REQ-501b, 502b, 504d2, 505a, 520b(log_literal), 536a
    e, d = _chk_q_entry(output, "spring", "F3", _SQ_MAIN, "settleScheduler", "quartz.ram", "agent", "log_literal",
                        "settle-settle-job-settle-scheduler", "settle_result", _SQ_DB_KEYS + ("quartz.settle.cron",), "jvm_sysprop",
                        key_vias={"quartz.settle.cron": "overlay_file"})
    if "quartz app context started" not in json.dumps(d.get("readiness") or {}):
        e.append("readiness literal missing: %s" % d.get("readiness"))
    if _vias(d).get("partner.base-url") != "jvm_sysprop":
        e.append("partner.base-url via=%s" % _vias(d).get("partner.base-url"))
    if _l_dig(d, "effects", "url_properties") != ["partner.base-url"] or _l_dig(d, "external_isolation", "mode") != "url_prefix":
        e.append("effects/external: %s %s" % (d.get("effects"), d.get("external_isolation")))
    return e


def _chk_sqp_archive(output, fixture):       # REQ-511c, 512b(configLocation), 520b(db_write)
    e, d = _chk_q_entry(output, "spring", "F3", _SQ_MAIN, "archiveSched", "quartz.jdbc", "agent", "db_write",
                        "archive-archive-job-archive-sched", "archive_log", _SQ_DB_KEYS, "jvm_sysprop")
    if "0 0 2 * * ?" not in json.dumps(d.get("trigger") or {}):
        e.append("hardcoded cron missing in trigger: %s" % d.get("trigger"))
    return e


def _chk_sqp_purge(output, fixture):         # REQ-511d, 520b(agent_marker)
    e, d = _chk_q_entry(output, "spring", "F3", _SQ_MAIN, "purgeScheduler", "quartz.ram", "agent", "agent_marker",
                        "purge-purge-job-purge-scheduler", "purge_log", _SQ_DB_KEYS, "jvm_sysprop")
    if "0 0 3 * * ?" not in json.dumps(d.get("trigger") or {}):
        e.append("hardcoded cron missing in trigger: %s" % d.get("trigger"))
    return e


def _chk_sqp_sched(sched, stem, table):      # REQ-511d(같은 JobKey 두 스케줄러 → 파일 이름이 겹치지 않음)
    def check(output, fixture):
        e, d = _chk_q_entry(output, "spring", "F3", _SQ_MAIN, sched, "quartz.jdbc", "agent", "db_write", stem, table, _SQ_DB_KEYS, "jvm_sysprop")
        if "0 0 6 * * ?" not in json.dumps(d.get("trigger") or {}):
            e.append("hardcoded cron missing in trigger: %s" % d.get("trigger"))
        return e
    return check


def _chk_jq_heartbeat(output, fixture):      # REQ-512a(start() 먼저), 504d2, 520b(agent_marker)
    e, d = _chk_q_entry(output, "plain", "F5", _JQ_MAIN, "QuartzScheduler", "quartz.ram", "agent", "agent_marker",
                        "ram-heartbeat-job-quartz-scheduler", "hb_log", _JQ_DB_KEYS, "overlay_file")
    if "0 0 4 * * ?" not in json.dumps(d.get("trigger") or {}):
        e.append("hardcoded cron missing in trigger: %s" % d.get("trigger"))
    files = {(o.get("source") or {}).get("file") for o in d.get("overrides") or []}
    if files != {"quartz-jdbc.properties"}:
        e.append("override source files: %s" % files)
    return e


def _chk_jq_ledger(output, fixture):         # REQ-504d2, 512b, 521a(overlay_file), 531a
    e, d = _chk_q_entry(output, "plain", "F5", _JQ_MAIN, "ledgerSched", "quartz.jdbc", "agent", "db_write",
                        "jdbc-ledger-job-ledger-sched", "ledger_entry", _JQ_DB_KEYS + ("ledger.cron",), "overlay_file")
    files = {(o.get("source") or {}).get("file") for o in d.get("overrides") or []}
    if files != {"quartz-jdbc.properties"}:
        e.append("override source files: %s" % files)
    return e


def _service_block(compose, name):
    """compose 텍스트에서 최상위 서비스 `  <name>:` 블록(다음 2칸 들여쓰기 키 전까지)을 잘라낸다."""
    m = re.search(r"^  %s:\n((?:    .*\n|\n)*)" % re.escape(name), compose, re.M)
    return m.group(1) if m else None


def _chk_q_env(runtime):      # REQ-526a, 526d, 540a
    def check(output, fixture):
        d = _extract_json(output) or {}
        compose = (d.get("recipes") or {}).get("compose_scheduled_plain") or ""
        services = ((d.get("docker_compose") or {}).get("services") or {})
        ddl = ((d.get("isolation") or {}).get("db_per_test") or {}).get("ddl_files") or []
        e = []
        block = _service_block(compose, "scheduled")
        if block is None:
            e.append("no `scheduled` service block in recipes.compose_scheduled_plain")
        else:
            if "    networks: [bbtg-sandbox]\n" not in block:
                e.append("scheduled service networks must be exactly [bbtg-sandbox]: %r" % block[-200:])
            if 'entrypoint: ["java", "-cp", "/bbtg-overlay:' not in block:
                e.append("scheduled entrypoint is not java -cp /bbtg-overlay:...")
        if "  bbtg-sandbox: { internal: true }" not in compose:
            e.append("bbtg-sandbox must be internal: true")
        if "scheduled" not in services:
            e.append("docker_compose.services lacks scheduled: %s" % sorted(services))
        if "scheduled-inject" in compose or "scheduled-inject" in services:
            e.append("scheduled-inject must not exist for non-Boot")
        if any(t in compose for t in ("BOOT-INF", "PropertiesLauncher", "-jar")):
            e.append("Boot loader literal in non-Boot compose")
        rt = d.get("runtime") or {}
        if rt.get("runtime") != runtime:
            e.append("runtime.runtime: %s (want %s)" % (rt.get("runtime"), runtime))
        if "docker/init-db/03-quartz-mysql.sql" not in ddl:
            e.append("ddl_files lacks 03-quartz-mysql.sql: %s" % ddl)
        ddl_file = Path(fixture["_project_dir"]) / "docker/init-db/03-quartz-mysql.sql"
        if not ddl_file.exists() or "QRTZ_TRIGGERS" not in ddl_file.read_text(encoding="utf-8"):
            e.append("docker/init-db/03-quartz-mysql.sql not generated")
        return e
    return check


def _plan_ids_check(want_ids, extra=None):
    """plan-tests(4b) 출력: 케이스 id 목록(순서 포함)이 같고 extra(test_cases·by_id) 가 추가 위반을 돌려주지 않아야 한다 (spec §8.4·§8.6·§11.1)."""
    def check(output, fixture):
        d = _extract_json(output) or {}
        cases = d.get("test_cases") or []
        ids = [c.get("id") for c in cases]
        errs = [] if ids == list(want_ids) else ["case ids: %s (want %s) note=%s" % (ids, list(want_ids), d.get("note"))]
        by_id = {c.get("id"): c.get("expected") or {} for c in cases}
        for cid in want_ids:
            exp = by_id.get(cid) or {}
            miss = [k for k in ("trigger_path", "min_effects", "window_s", "override_args") if k not in exp]
            if exp.get("trigger_path") == "agent" and "agent_period_ms" not in exp:
                miss.append("agent_period_ms")
            if miss:
                errs.append("%s expected lacks %s" % (cid, miss))
        return errs + (extra(by_id) if extra and not errs else [])
    return check


def _plan_case(case_id, stem, want_ids, extra=None):
    return {"id": case_id, "cmd": lambda s, p, f: _SP(s, "plan-tests") + ["--entry-kind", "scheduled", "--batch-map", str(p / ".bbtg/artifacts/batch-map" / (stem + ".json")),
                                                                          "--output", str(p / ".bbtg/artifacts/test-plan")],
            "check": _plan_ids_check(want_ids, extra)}


def _want(by_id, cid, **kv):
    exp = by_id.get(cid) or {}
    return ["%s.%s=%r (want %r)" % (cid, k, exp.get(k), v) for k, v in kv.items() if exp.get(k) != v]


_SQ_PLAN_CASES = [   # REQ-505b·531a·531c·531e·536a (plan Task 10)
    _plan_case("plan-tests(sqp-settle)", "settle-settle-job-settle-scheduler", ["quartzProperty_settleJob", "jobFailure_settleJob"],
               lambda b: _want(b, "quartzProperty_settleJob", trigger_path="property", assert_fired_within=True)
               + ([] if any("${FIRE_CRON_QUARTZ}" in a for a in (b.get("quartzProperty_settleJob") or {}).get("override_args") or []) else ["no ${FIRE_CRON_QUARTZ} override"])
               + _want(b, "jobFailure_settleJob", input_table="settle_input", error_table="settle_error", target_unchanged="settle_result",
                       external_calls={"partner.base-url": 0})),
    _plan_case("plan-tests(sqp-archive)", "archive-archive-job-archive-sched", ["quartzNudge_archiveJob", "sharedStoreIsolation_archiveJob"],
               lambda b: _want(b, "quartzNudge_archiveJob", trigger_path="jdbc_nudge", sched_name="archiveSched", trigger_key="archive.archiveTrigger")),
    _plan_case("plan-tests(sqp-shared)", "report-daily-report-sched-a", ["quartzNudge_dailyReport", "sharedStoreIsolation_dailyReport"],
               lambda b: _want(b, "sharedStoreIsolation_dailyReport", sched_name="schedA", peer_schedulers=["archiveSched", "schedB"])
               + ([] if "report_b" in ((b.get("sharedStoreIsolation_dailyReport") or {}).get("peer_effect_zero") or []) else ["peer_effect_zero lacks report_b"])),
]
SQP_PRE_CASES = [
    {"id": "inspect-batch(sqp-list)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--list"),
     "check": lambda o, f: _chk_q_list(o, f, "spring", "F3", _SQ_TRIGGER_KIND)},
    {"id": "inspect-batch(sqp-settle)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--quartz", _SQ_SETTLE), "check": _chk_sqp_settle},   # 저장 — plan-tests 가 읽는다,
    {"id": "inspect-batch(sqp-archive)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--quartz", _SQ_ARCHIVE), "check": _chk_sqp_archive},   # 저장 — plan-tests 가 읽는다,
    {"id": "inspect-batch(sqp-purge)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--quartz", _SQ_PURGE, "--no-save"), "check": _chk_sqp_purge},
    {"id": "inspect-batch(sqp-schedA)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--quartz", _SQ_SCHED_A),   # 저장 — plan-tests 가 읽는다
     "check": _chk_sqp_sched("schedA", "report-daily-report-sched-a", "report_a")},
    {"id": "inspect-batch(sqp-schedB)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--quartz", _SQ_SCHED_B, "--no-save"),
     "check": _chk_sqp_sched("schedB", "report-daily-report-sched-b", "report_b")},
    {"id": "prepare-test-env(sqp)", "cmd": lambda s, p, f: _SP(s, "prepare-test-env") + ["--path", str(p)], "check": _chk_q_env("spring")},
] + _SQ_PLAN_CASES
FIXTURES["spring-quartz-plain"] = {
    "build_system": "maven", "framework": "spring-framework + quartz (F3)", "orm": "jdbc", "src_root": "src/main/java",
    "base_package": "com.example.sq", "skills": [], "pre_cases": SQP_PRE_CASES, "extra_cases": [],
}
JQ_PRE_CASES = [
    {"id": "inspect-batch(jq-list)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--list"),
     "check": lambda o, f: _chk_q_list(o, f, "plain", "F5", {_JQ_HB: "quartz.ram", _JQ_LEDGER: "quartz.jdbc"})},
    {"id": "inspect-batch(jq-heartbeat)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--quartz", _JQ_HB, "--no-save"), "check": _chk_jq_heartbeat},
    {"id": "inspect-batch(jq-ledger)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--quartz", _JQ_LEDGER), "check": _chk_jq_ledger},   # 저장 — plan-tests 가 읽는다,
    {"id": "prepare-test-env(jq)", "cmd": lambda s, p, f: _SP(s, "prepare-test-env") + ["--path", str(p)], "check": _chk_q_env("plain")},
    _plan_case("plan-tests(jq-ledger)", "jdbc-ledger-job-ledger-sched", ["quartzNudge_ledgerJob", "jobFailure_ledgerJob"],     # REQ-531a·536a (F5)
               lambda b: _want(b, "quartzNudge_ledgerJob", sched_name="ledgerSched") + _want(b, "jobFailure_ledgerJob", error_table="ledger_error")),
]
FIXTURES["java-quartz"] = {
    "build_system": "maven", "framework": "plain java + quartz (F5)", "orm": "jdbc", "src_root": "src/main/java",
    "base_package": "com.example.jq", "skills": [], "pre_cases": JQ_PRE_CASES, "extra_cases": [],
}


# ─── 배치 실행 형태 4b: springboot-executor (F7)·java-executor (F8)·forms-mixed — 탐지(Task 9)·하류(Task 10)·prepare-test-env(Task 11) 전 CLI 계약으로 먼저 작성(red) ───
_SBX = "com.example.exec."
_SBX_POLL, _SBX_AUDIT, _SBX_REPORT = _SBX + "PollService#start@1", _SBX + "AuditTimer#init@1", _SBX + "ReportScheduler#register@1"
_SBX_METRICS, _SBX_TICK = _SBX + "MetricsConfig#configureTasks@1", _SBX + "TickConfig#configureTasks@1"
_JXP = "com.example.jx."
_JX_MAIN = {k: _JXP + "Main#main@%d" % k for k in range(1, 8)}
_JX_IGNORE = _JXP + "IgnoreMain#main@1"
_JX_MAIN_LINES = {1: 27, 2: 30, 3: 38, 4: 39, 5: 41, 6: 43, 7: 44}   # 등록 메서드 이름 토큰의 줄(@3 은 체인 둘째 줄 `.scheduleAtFixedRate(`)
_JX_DB_KEYS = ("db.url", "db.user", "db.password")
_MIX = "com.example.mix."
_MIX_CLEANUP, _MIX_LEDGER, _MIX_STATS, _MIX_LOOP = _MIX + "CleanupJob#purge", _MIX + "LedgerPoller#start@1", _MIX + "StatsPoller#start@1", _MIX + "LedgerLoop#init"
_MIX_AUDIT = _MIX + "AuditPoller#start@1"          # fix wave B: 첫 지연 0초 F7 동거(음성 대조) — agent 가 없으면 동거 효과 0 단언이 실패한다
_WM_LOCK_KEY = "bbtg.wiremock.host:legacy-partner:8080"


def _x_rows(output):
    return {e["name"]: e for e in (_extract_json(output) or {}).get("entry_points", [])}


def _chk_x_list(output, fixture, runtime, form, expected_names, tkinds=None):    # REQ-501a·c, 502b, 505a, 515a
    rows = _x_rows(output)
    errs = [] if sorted(rows) == sorted(expected_names) else ["entries: %s" % sorted(rows)]
    for name in expected_names:
        e = rows.get(name) or {}
        if (e.get("runtime"), e.get("form"), e.get("kind")) != (runtime, form, "executor_task"):
            errs.append("%s: %s" % (name, (e.get("runtime"), e.get("form"), e.get("kind"))))
        if tkinds and name in tkinds and e.get("trigger_kind") != tkinds[name]:
            errs.append("%s trigger_kind: %s (want %s)" % (name, e.get("trigger_kind"), tkinds[name]))
    return errs


def _x_entry(output, runtime, form, tkind, mode, stem, pascal, table, site, sched_vias):
    """executor_task batch-map 공통 단언. site=(class, method, line, ordinal), sched_vias={key: via} (role schedule 의 키 전체)."""
    d = _extract_json(output) or {}
    e = []
    if (d.get("runtime"), d.get("form"), d.get("kind")) != (runtime, form, "executor_task"):
        e.append("runtime/form/kind: %s %s %s" % (d.get("runtime"), d.get("form"), d.get("kind")))
    if _l_dig(d, "trigger", "kind") != tkind:
        e.append("trigger.kind: %s (want %s)" % (_l_dig(d, "trigger", "kind"), tkind))
    if _l_dig(d, "injection", "mode") != mode:
        e.append("injection.mode: %s (want %s)" % (_l_dig(d, "injection", "mode"), mode))
    if (d.get("file_stem"), d.get("pascal_name")) != (stem, pascal):
        e.append("file_stem/pascal_name: %s %s (want %s %s)" % (d.get("file_stem"), d.get("pascal_name"), stem, pascal))
    got_site = _l_dig(d, "task", "site") or {}
    if (got_site.get("class"), got_site.get("method"), got_site.get("line"), got_site.get("ordinal")) != site:
        e.append("task.site: %s (want %s)" % (got_site, site))
    target = _l_dig(d, "observe", "target") or {}
    if (target.get("kind"), target.get("table")) != ("db_write", table):
        e.append("observe.target: %s (want db_write %s)" % (target, table))
    got = {o.get("key"): o.get("via") for o in d.get("overrides") or [] if o.get("role") == "schedule"}
    if got != sched_vias:
        e.append("schedule overrides: %s (want %s)" % (got, sched_vias))
    return e, d


def _chk_sbx_poll(output, fixture):          # REQ-514a·d(@Value 출처), 541a, 505a
    e, d = _x_entry(output, "boot", "F7", "executor.externalized", "agent", "poll-service-start", "PollServiceStart", "poll_log",
                    (_SBX + "PollService", "start", 39, 1), {"app.poll.initial-ms": "cli_arg", "app.poll.period-ms": "cli_arg"})
    if _l_dig(d, "effects", "url_properties") != ["partner.base-url"] or _l_dig(d, "external_isolation", "mode") != "url_prefix":
        e.append("effects/external: %s %s" % (d.get("effects"), d.get("external_isolation")))
    return e


def _chk_sbx_audit(output, fixture):         # REQ-514c(Timer 하드코딩), 533b
    e, d = _x_entry(output, "boot", "F7", "timer.hardcoded", "agent", "audit-timer-init", "AuditTimerInit", "audit_log",
                    (_SBX + "AuditTimer", "init", 25, 1), {})
    if "600000" not in json.dumps(d.get("task") or {}):
        e.append("hardcoded 600000 missing in task: %s" % d.get("task"))
    return e


def _chk_sbx_report(output, fixture):        # REQ-514c(TaskScheduler + CronTrigger)
    e, d = _x_entry(output, "boot", "F7", "task_scheduler.hardcoded", "agent", "report-scheduler-register", "ReportSchedulerRegister", "report_log",
                    (_SBX + "ReportScheduler", "register", 20, 1), {})
    if "0 0 2 * * *" not in json.dumps(d.get("task") or {}):
        e.append("hardcoded cron missing in task: %s" % d.get("task"))
    return e


def _chk_sbx_metrics(output, fixture):       # REQ-514d(Environment.getProperty 출처)
    e, _d = _x_entry(output, "boot", "F7", "configurer.externalized", "agent", "metrics-config-configure-tasks", "MetricsConfigConfigureTasks", "metrics_log",
                     (_SBX + "MetricsConfig", "configureTasks", 22, 1), {"metrics.rate-ms": "cli_arg"})
    return e


def _chk_sbx_tick(output, fixture):          # REQ-514c, 503a(하드코딩 SchedulingConfigurer → trigger_unavailable:)
    d = _extract_json(output) or {}
    e = []
    if d.get("generation") != "unsupported" or not any(r.startswith("trigger_unavailable:") for r in d.get("generation_reasons") or []):
        e.append("generation: %s %s" % (d.get("generation"), d.get("generation_reasons")))
    if (d.get("runtime"), d.get("form"), d.get("kind"), d.get("file_stem")) != ("boot", "F7", "executor_task", "tick-config-configure-tasks"):
        e.append("identity: %s %s %s %s" % (d.get("runtime"), d.get("form"), d.get("kind"), d.get("file_stem")))
    return e


def _chk_sbx_list(output, fixture):
    errs = _chk_x_list(output, fixture, "boot", "F7", [_SBX_POLL, _SBX_AUDIT, _SBX_REPORT, _SBX_METRICS, _SBX_TICK],
                       {_SBX_POLL: "executor.externalized", _SBX_AUDIT: "timer.hardcoded", _SBX_REPORT: "task_scheduler.hardcoded", _SBX_METRICS: "configurer.externalized"})
    tick = _x_rows(output).get(_SBX_TICK) or {}
    if tick.get("generation") != "unsupported" or not any(r.startswith("trigger_unavailable:") for r in tick.get("generation_reasons") or []):
        errs.append("TickConfig list row: %s %s" % (tick.get("generation"), tick.get("generation_reasons")))
    return errs


def _sbx_case(case_id, selector, check):
    return {"id": case_id, "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--executor", selector, "--no-save"), "check": check}


SBX_PRE_CASES = [
    {"id": "inspect-batch(sbx-list)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--list"), "check": _chk_sbx_list},
    _sbx_case("inspect-batch(sbx-poll)", _SBX_POLL, _chk_sbx_poll),
    _sbx_case("inspect-batch(sbx-audit)", _SBX_AUDIT, _chk_sbx_audit),
    _sbx_case("inspect-batch(sbx-report)", _SBX_REPORT, _chk_sbx_report),
    _sbx_case("inspect-batch(sbx-metrics)", _SBX_METRICS, _chk_sbx_metrics),
    _sbx_case("inspect-batch(sbx-tick)", _SBX_TICK, _chk_sbx_tick),
]
FIXTURES["springboot-executor"] = {
    "build_system": "maven", "framework": "spring-boot (F7 executor/timer/TaskScheduler)", "orm": "jdbc", "src_root": "src/main/java",
    "base_package": "com.example.exec", "skills": [], "pre_cases": SBX_PRE_CASES, "extra_cases": [],
}


def _chk_jx_list(output, fixture):           # REQ-502b, 505a, 515a(사이트 8개·file_stem 8개 서로 다름)
    names = list(_JX_MAIN.values()) + [_JX_IGNORE]
    errs = _chk_x_list(output, fixture, "plain", "F8", names)
    rows = _x_rows(output)
    stems = [(rows.get(n) or {}).get("file_stem") for n in names]
    if len(set(stems)) != 8 or None in stems:
        errs.append("file_stem not 8 distinct: %s" % stems)
    site3 = _l_dig(rows.get(_JX_MAIN[3]) or {}, "task", "site") or {}
    if site3.get("line") != _JX_MAIN_LINES[3]:
        errs.append("@3 site.line: %s (want %d = chained call 2nd line)" % (site3.get("line"), _JX_MAIN_LINES[3]))
    return errs


def _jx_entry(k, tkind, stem_k, table, sched_vias, readiness):
    def check(output, fixture):
        e, d = _x_entry(output, "plain", "F8", tkind, "agent", "main-main-%d" % stem_k, "MainMain%d" % stem_k, table,
                        (_JXP + "Main", "main", _JX_MAIN_LINES[k], k), sched_vias)
        if _l_dig(d, "readiness", "kind") != readiness:
            e.append("readiness.kind: %s (want %s)" % (_l_dig(d, "readiness", "kind"), readiness))
        vias = _vias(d)
        e += ["db override %s via=%s (want jvm_sysprop)" % (key, vias.get(key)) for key in _JX_DB_KEYS if vias.get(key) != "jvm_sysprop"]
        return e, d
    return check


def _chk_jx_main1(output, fixture):          # REQ-515b(sysprop 출처), 521a
    e, _d = _jx_entry(1, "executor.externalized", 1, "tick_log", {"tick.initial.ms": "jvm_sysprop", "tick.period.ms": "jvm_sysprop"}, "log_literal")(output, fixture)
    return e


def _chk_jx_main2(output, fixture):          # REQ-515b(env 출처), 541a(url_prefix, 키 PARTNER_URL)
    e, d = _jx_entry(2, "executor.externalized", 2, "sync_log", {"SYNC_INITIAL_MS": "env", "SYNC_PERIOD_MS": "env"}, "log_literal")(output, fixture)
    if _vias(d).get("PARTNER_URL") != "env" or _l_dig(d, "external_isolation", "mode") != "url_prefix":
        e.append("url_prefix: PARTNER_URL via=%s mode=%s" % (_vias(d).get("PARTNER_URL"), _l_dig(d, "external_isolation", "mode")))
    return e


def _chk_jx_main3(output, fixture):          # REQ-515b(classpath 파일 출처), 521a(overlay_file, file=app.properties)
    e, d = _jx_entry(3, "executor.externalized", 3, "export_log", {"export.initial.ms": "overlay_file", "export.period.ms": "overlay_file"}, "log_literal")(output, fixture)
    files = {(o.get("source") or {}).get("file") for o in d.get("overrides") or [] if o.get("role") == "schedule"}
    if files != {"app.properties"}:
        e.append("schedule override files: %s" % files)
    return e


def _chk_jx_main4(output, fixture):          # REQ-541b(하드코딩 외부 URL → lock)
    e, d = _jx_entry(4, "timer.hardcoded", 4, "cleanup_log", {}, "agent_marker")(output, fixture)
    iso = d.get("external_isolation") or {}
    hosts = iso.get("external_hosts", d.get("external_hosts"))
    lock_key = iso.get("lock_key", d.get("lock_key"))
    if hosts != ["http://legacy-partner:8080"] or iso.get("mode") != "lock" or lock_key != _WM_LOCK_KEY:
        e.append("external: hosts=%s mode=%s lock_key=%s" % (hosts, iso.get("mode"), lock_key))
    return e


def _chk_jx_main5(output, fixture):          # REQ-536b(실패 시나리오용 시도 기록 + 표식)
    e, _d = _jx_entry(5, "executor.hardcoded", 5, "fail_attempt", {}, "agent_marker")(output, fixture)
    return e


def _chk_jx_main6(output, fixture):          # REQ-536c(같은 Timer 의 작업 A)
    e, _d = _jx_entry(6, "timer.hardcoded", 6, "pair_attempt", {}, "agent_marker")(output, fixture)
    return e


def _chk_jx_main7(output, fixture):          # REQ-536c(같은 Timer 의 작업 B)
    e, _d = _jx_entry(7, "timer.hardcoded", 7, "timer_b_log", {}, "agent_marker")(output, fixture)
    return e


def _chk_jx_ignore(output, fixture):         # REQ-525b(정적으로 지원, 런타임 진단은 E2E)
    e, d = _x_entry(output, "plain", "F8", "executor.externalized", "none", "ignore-main-main", "IgnoreMainMain", "tick_log",
                    (_JXP + "IgnoreMain", "main", 17, 1), {"tick.initial.ms": "jvm_sysprop", "tick.period.ms": "jvm_sysprop"})
    if d.get("generation") != "supported":
        e.append("generation: %s %s" % (d.get("generation"), d.get("generation_reasons")))
    if _l_dig(d, "readiness", "kind") != "log_literal":
        e.append("readiness.kind: %s (want log_literal)" % _l_dig(d, "readiness", "kind"))
    vias = _vias(d)
    e += ["db override %s via=%s (want jvm_sysprop)" % (key, vias.get(key)) for key in _JX_DB_KEYS if vias.get(key) != "jvm_sysprop"]
    return e


def _chk_jx_depmap(output, fixture):         # REQ-515a(사이트 7개가 서로 다른 dependency-map: main-main-3)
    d = Path(fixture["_project_dir"]) / ".bbtg/artifacts/dependency-map"
    f = d / "main-main-3.md"
    text = f.read_text(encoding="utf-8") if f.exists() else ""
    names = sorted(p.name for p in d.glob("*.md")) if d.exists() else []
    errs = [] if "[Table] EXPORT_LOG" in text and "[Table] TICK_LOG" not in text else ["main-main-3.md: %s (files %s)" % (text[:300], names)]
    return errs


def _chk_jx_derive(output, fixture):         # REQ-515a(선택자 `executor …@3` → export_log 만)
    d = _extract_json(output) or {}
    blob = json.dumps(d).lower()
    return [] if "export_log" in blob and "tick_log" not in blob and "sync_log" not in blob else ["derive-test-data(jx-main3): %s" % output[-400:]]


def _chk_jx_env(output, fixture):            # REQ-526a, 541b(wiremock 별칭 legacy-partner), 540a
    d = _extract_json(output) or {}
    compose = (d.get("recipes") or {}).get("compose_scheduled_plain") or ""
    services = ((d.get("docker_compose") or {}).get("services") or {})
    e = []
    if "scheduled:" not in compose and "scheduled" not in services:
        e.append("no scheduled service: %s" % sorted(services))
    if "scheduled-inject" in compose or "scheduled-inject" in services:
        e.append("scheduled-inject must not exist for non-Boot")
    for need in ('entrypoint: ["java", "-cp", "/bbtg-overlay:', "networks: [bbtg-sandbox]"):
        if need not in compose:
            e.append("compose missing %r" % need)
    if any(t in compose for t in ("BOOT-INF", "PropertiesLauncher", "-jar")):
        e.append("Boot loader literal in non-Boot compose")
    if not re.search(r"aliases:\s*\[\"?legacy-partner\"?\]", compose):     # 별칭은 따옴표로 렌더링될 수 있다(출력 형식)
        e.append("wiremock sandbox alias legacy-partner missing")
    return e


JX_PRE_CASES = [
    {"id": "inspect-batch(jx-list)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--list"), "check": _chk_jx_list},
    {"id": "inspect-batch(jx-main1)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--executor", _JX_MAIN[1], "--no-save"), "check": _chk_jx_main1},
    {"id": "inspect-batch(jx-main2)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--executor", _JX_MAIN[2], "--no-save"), "check": _chk_jx_main2},
    {"id": "inspect-batch(jx-main3)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--executor", _JX_MAIN[3]), "check": _chk_jx_main3},   # 저장 — dependency-map·derive-test-data 가 읽는다
    {"id": "inspect-batch(jx-main4)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--executor", _JX_MAIN[4], "--no-save"), "check": _chk_jx_main4},
    {"id": "inspect-batch(jx-main5)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--executor", _JX_MAIN[5]), "check": _chk_jx_main5},   # 저장 — plan-tests 가 읽는다,
    {"id": "inspect-batch(jx-main6)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--executor", _JX_MAIN[6]), "check": _chk_jx_main6},   # 저장 — plan-tests 가 읽는다,
    {"id": "inspect-batch(jx-main7)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--executor", _JX_MAIN[7], "--no-save"), "check": _chk_jx_main7},
    {"id": "inspect-batch(jx-ignore)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--executor", _JX_IGNORE, "--no-save"), "check": _chk_jx_ignore},
    {"id": "dependency-map(jx-main3)", "cmd": lambda s, p, f: _SP(s, "dependency-map") + ["--entry-kind", "scheduled", "--batch-map", str(p / f["batch_map"]), "--src-root", str(p / "src/main/java")], "check": _chk_jx_depmap},
    {"id": "derive-test-data(jx-main3)", "cmd": lambda s, p, f: _SP(s, "derive-test-data") + ["--entry", "executor " + _JX_MAIN[3], "--project-root", str(p), "--format", "json"], "check": _chk_jx_derive},
    {"id": "prepare-test-env(jx)", "cmd": lambda s, p, f: _SP(s, "prepare-test-env") + ["--path", str(p)], "check": _chk_jx_env},
    # REQ-505b·533a·536b·536c (plan Task 10): 같은 main 의 사이트별 계획 — @3 은 기본 주기를 몰라 periodShrink 없음(4a E-3)
    _plan_case("plan-tests(jx-main3)", "main-main-3", ["executorProperty_export"],
               lambda b: _want(b, "executorProperty_export", trigger_path="property")
               + ([] if "--export.initial.ms=0" in (b.get("executorProperty_export") or {}).get("override_args", []) else ["no --export.initial.ms=0"])),
    _plan_case("plan-tests(jx-main5)", "main-main-5", ["executorAgent_runFailTask", "failureStops_runFailTask", "failureControl_runFailTask"],
               lambda b: _want(b, "failureStops_runFailTask", agent_period_ms=2000, marker_table="fail_marker", attempt_table="fail_attempt", marker_present=True)
               + _want(b, "failureControl_runFailTask", marker_present=False, min_effects=2)
               + ([] if "--bbtg.agent.period-ms=2000" in (b.get("failureStops_runFailTask") or {}).get("override_args", []) else ["no period token"])),
    _plan_case("plan-tests(jx-main6)", "main-main-6", ["executorAgent_run", "timerSiblingStopsOnFailure_run", "timerSiblingControl_run"],
               lambda b: _want(b, "timerSiblingStopsOnFailure_run", sibling=_JX_MAIN[7], sibling_effect="timer_b_log", sibling_increase=0)
               + ([] if "--bbtg.agent.fire=timer:Main#main:%d" % _JX_MAIN_LINES[7] in (b.get("timerSiblingControl_run") or {}).get("override_args", [])
                  else ["no --bbtg.agent.fire=<@7 site> token"])),
]
FIXTURES["java-executor"] = {
    "build_system": "maven", "framework": "plain java (F8 executor/timer)", "orm": "jdbc", "src_root": "src/main/java",
    "base_package": "com.example.jx", "skills": [], "batch_map": ".bbtg/artifacts/batch-map/main-main-3.json", "entry_kind": "scheduled",
    "pre_cases": JX_PRE_CASES, "extra_cases": [],
}


def _chk_mix_list(output, fixture):          # REQ-502b, 505a, 542b·c(동거 판정이 목록 행에 이미 실린다)
    rows = _x_rows(output)
    names = [_MIX_CLEANUP, _MIX_LEDGER, _MIX_STATS, _MIX_LOOP, _MIX_AUDIT]
    errs = [] if sorted(rows) == sorted(names) else ["entries: %s" % sorted(rows)]
    want = {_MIX_CLEANUP: ("F6c", "scheduled_method", "supported", None), _MIX_STATS: ("F7", "executor_task", "supported", None),
            _MIX_AUDIT: ("F7", "executor_task", "supported", None),
            _MIX_LEDGER: ("F7", "executor_task", "unsupported", "coexisting_conflict:"), _MIX_LOOP: ("F6a", "resident_loop", "unsupported", "coexisting_conflict:")}
    for name, (form, kind, generation, prefix) in want.items():
        r = rows.get(name) or {}
        if (r.get("runtime"), r.get("form"), r.get("kind"), r.get("generation")) != ("boot", form, kind, generation):
            errs.append("%s: %s" % (name, (r.get("runtime"), r.get("form"), r.get("kind"), r.get("generation"))))
        if r.get("lifecycle") != "resident":
            errs.append("%s lifecycle: %s (want resident)" % (name, r.get("lifecycle")))
        if prefix and not any(x.startswith(prefix) for x in r.get("generation_reasons") or []):
            errs.append("%s reasons: %s" % (name, r.get("generation_reasons")))
    for name in (_MIX_STATS, _MIX_AUDIT):                # F6c 동거 = 통제 불가(ruling, spec §9.1 실행 경로 제약)
        if (rows.get(name) or {}).get("cohabitants_uncontrolled") != [_MIX_CLEANUP, _MIX_LOOP]:
            errs.append("%s list cohabitants_uncontrolled: %s" % (name, (rows.get(name) or {}).get("cohabitants_uncontrolled")))
    return errs


def _chk_mix_stats(output, fixture):         # REQ-542b·c(겹치지 않는 F7 → agent 무력화 + 미통제 루프 기록)
    e, d = _x_entry(output, "boot", "F7", "executor.hardcoded", "agent", "stats-poller-start", "StatsPollerStart", "mix_stats",
                    (_MIX + "StatsPoller", "start", 23, 1), {})
    if d.get("cohabitants_uncontrolled") != [_MIX_CLEANUP, _MIX_LOOP]:
        e.append("cohabitants_uncontrolled: %s" % d.get("cohabitants_uncontrolled"))
    if d.get("generation") != "supported":
        e.append("generation: %s %s" % (d.get("generation"), d.get("generation_reasons")))
    return e


def _chk_mix_cleanup(output, fixture):       # REQ-542a·c, 533b(F6c 대상 + F7 동거 셋을 agent suppress 로 무력화, F6a 루프는 통제 불가 동거; injection 은 항목 batch-map 에만 있다, spec §4.4)
    d = _extract_json(output) or {}
    e = []
    if (d.get("runtime"), d.get("form"), d.get("kind")) != ("boot", "F6c", "scheduled_method"):
        e.append("runtime/form/kind: %s %s %s" % (d.get("runtime"), d.get("form"), d.get("kind")))
    if _l_dig(d, "injection", "mode") != "agent":
        e.append("injection.mode: %s (want agent)" % _l_dig(d, "injection", "mode"))
    sites = _l_dig(d, "agent", "sites") or []
    suppressed = {s.get("class"): s for s in sites if s.get("action") == "suppress"}
    for cls in (_MIX + "LedgerPoller", _MIX + "StatsPoller", _MIX + "AuditPoller"):
        site = suppressed.get(cls) or {}
        if (site.get("method"), site.get("role")) != ("start", "cohabitant"):
            e.append("%s suppress site: %s" % (cls, site))
    if len(sites) != len(suppressed):
        e.append("unexpected non-suppress sites: %s" % [s for s in sites if s.get("action") != "suppress"])
    if d.get("cohabitants_uncontrolled") != [_MIX_LOOP]:   # fix wave C: F6a 루프는 F6c 대상의 통제 불가 동거(효과 겹치지 않음)
        e.append("cohabitants_uncontrolled: %s (want [%s])" % (d.get("cohabitants_uncontrolled"), _MIX_LOOP))
    loop = next((c for c in d.get("cohabitants") or [] if c.get("name") == _MIX_LOOP), {})
    if (loop.get("form"), loop.get("controllable"), loop.get("via")) != ("F6a", False, "none"):
        e.append("LedgerLoop cohabitant: %s" % loop)
    return e


MIX_PRE_CASES = [
    {"id": "inspect-batch(mix-list)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--list"), "check": _chk_mix_list},
    {"id": "inspect-batch(mix-cleanup)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--scheduled", _MIX_CLEANUP, "--no-save"), "check": _chk_mix_cleanup},
    {"id": "inspect-batch(mix-stats)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--executor", _MIX_STATS, "--no-save"), "check": _chk_mix_stats},
]
FIXTURES["forms-mixed"] = {
    "build_system": "maven", "framework": "spring-boot (F6c + F7 + F6a mixed)", "orm": "jdbc", "src_root": "src/main/java",
    "base_package": "com.example.mix", "skills": [], "pre_cases": MIX_PRE_CASES, "extra_cases": [],
}


# ─── 배치 실행 형태 4a: forms-static (정적 음성 앱 10 + plain-java) + R-F2 ───
# 앱 → (대상 진입점 이름 또는 "*", 사유 접두, 반드시 포함돼야 할 진입점 이름 집합)
_STATIC_EXPECT = {
    "runtime-conflict": ("*", "runtime_unknown:", {"conflictJob"}),
    "remote-config": ("*", "config_source_dynamic:", {"remoteJob"}),
    "overlap-loops": ("*", "coexisting_conflict:", {"com.example.st.LedgerRunnerA#run", "com.example.st.LedgerRunnerB#run"}),   # 루프 Runner 는 resident_loop 행(FQN#method)으로 바뀐다 (REQ-505a)
    "runner-inline": ("com.example.st.TickerListener#onReady", "trigger_unavailable:", {"com.example.st.TickerListener#onReady"}),
    "postconstruct-inline": ("*", "trigger_unavailable:", {"com.example.st.BootLogger#init", "com.example.st.TickScheduler#tick"}),
    "ready-ready-unordered": ("*", "trigger_unavailable:", {"com.example.st.AlphaListener#onReady", "com.example.st.BetaListener#onReady"}),
    "job-operator": ("*", "form_unknown:", {"opJob"}),
    "hardcoded-jdbc": ("*", "jdbc_url_hardcoded:", {"hardJob"}),
    "fs-config": ("*", "config_source_dynamic:", {"fsJob"}),
    "read-only-loop": ("*", "trigger_unavailable:", {"com.example.st.WatchRunner#run"}),
    # 4b (spec §14.1 "forms-static 추가") — 감지는 Task 8·9, 그 전까지 red
    "quartz-clustered": ("*", "trigger_unavailable:", {"clusterScheduler/sync.syncJob"}),
    "quartz-ambiguous": ("*", "quartz_sched_ambiguous:", {"sharedSched/a.aJob"}),
    "quartz-dynamic-name": ("*", "quartz_sched_ambiguous:", {"dynScheduler/name.nameJob"}),
    "quartz-prefix": ("*", "trigger_unavailable:", {"prefixScheduler/prefix.prefixJob"}),
    "executor-no-signal": ("*", "readiness_unknown:", {"com.example.st.Main#main@1"}),
    "executor-https-hardcoded": ("*", "external_url_hardcoded:", {"com.example.st.Main#main@1"}),
    "executor-spring-runtime": ("*", "form_unknown:", {"com.example.st.SpringExecutorApp#main@1"}),
    "executor-lambda-register": ("*", "trigger_unavailable:", {"com.example.st.Main#main@1"}),
    "executor-no-debug": ("*", "trigger_unavailable:", {"com.example.st.Main#main@1"}),
}
# 사유가 아니라 필드 기대인 4b 앱 → (`--quartz` 선택자, 필드 경로 → 기대값). overrides 는 모든 항목의 `via` 와 `via_reason` 쌍을 본다.
_STATIC_FIELDS = {
    "quartz-default-file": ("DefaultQuartzScheduler/beat.beatJob", {"quartz.sched_name": "DefaultQuartzScheduler", "trigger.kind": "quartz.ram"}),
    "quartz-local-override": ("localScheduler/local.localJob", {"overrides.via_reason": ("overlay_file", "local_override")}),
}
# 참고(Task 9): postconstruct-inline 의 ${app.delay} 미정의로 unresolved_property: 가 함께 나와도 @PostConstruct 차단 사유(trigger_unavailable:)는 붙어야 한다.


def _static_cmd(skills_dir, project_dir, fixture):
    """앱마다 `--list --no-save` 를 차례로 실행 — 구분선 `@@APP <name> rc=<rc>` 앞이 그 앱의 출력이다."""
    parts = []
    for app in sorted(_STATIC_EXPECT) + ["plain-java"]:
        argv = _ib(skills_dir, "--path", str(project_dir / app), "--list", "--no-save")
        parts.append("%s 2>&1; echo \"@@APP %s rc=$?\"" % (" ".join(shlex.quote(a) for a in argv), app))
    return ["bash", "-c", "; ".join(parts)]


def _static_fields_cmd(skills_dir, project_dir, fixture):
    """필드 기대 앱마다 `--quartz <선택자> --no-save` 를 실행 — 구분선 `@@APP <name> rc=<rc>` 앞이 그 앱의 출력이다."""
    parts = []
    for app, (selector, _want) in sorted(_STATIC_FIELDS.items()):
        argv = _ib(skills_dir, "--path", str(project_dir / app), "--quartz", selector, "--no-save")
        parts.append("%s 2>&1; echo \"@@APP %s rc=$?\"" % (" ".join(shlex.quote(a) for a in argv), app))
    return ["bash", "-c", "; ".join(parts)]


def _chk_static_fields(output, fixture):     # REQ-512b, 521 (필드 기대: DefaultQuartzScheduler/ram, local_override)
    errs, seg, start = [], {}, 0
    for m in re.finditer(r"@@APP (\S+) rc=(\d+)", output):
        seg[m.group(1)] = (int(m.group(2)), output[start:m.start()])
        start = m.end()
    for app, (_selector, want) in _STATIC_FIELDS.items():
        rc, text = seg.get(app, (None, ""))
        d = _extract_json(text) or {}
        if rc != 0 or not d:
            errs.append("%s rc=%s: %s" % (app, rc, text[-200:]))
            continue
        for path, expected in want.items():
            if path == "overrides.via_reason":
                got = [(o.get("via"), o.get("via_reason")) for o in d.get("overrides") or [] if isinstance(o, dict)]
                if expected not in got:
                    errs.append("%s overrides (via, via_reason)=%s, want %s 포함" % (app, got, expected))
            elif _l_dig(d, *path.split(".")) != expected:
                errs.append("%s %s=%r, want %r" % (app, path, _l_dig(d, *path.split(".")), expected))
    return errs


def _chk_static(output, fixture):            # REQ-501c·d, 502c, 503a, 504c, 510d, 540c, 542b
    errs, seg, start = [], {}, 0
    for m in re.finditer(r"@@APP (\S+) rc=(\d+)", output):
        seg[m.group(1)] = (int(m.group(2)), output[start:m.start()])
        start = m.end()
    for app, (target, prefix, names) in _STATIC_EXPECT.items():
        rc, text = seg.get(app, (None, ""))
        rows = (_extract_json(text) or {}).get("entry_points", [])
        pick = rows if target == "*" else [r for r in rows if r.get("name") == target]
        if rc != 0 or not pick or not names <= {r.get("name") for r in pick} or any(r.get("generation") != "unsupported"
                                     or not any(x.startswith(prefix) for x in r.get("generation_reasons") or []) for r in pick):
            errs.append("%s rc=%s: %s" % (app, rc, [(r.get("name"), r.get("generation_reasons")) for r in rows]))
    rc, text = seg.get("plain-java", (None, ""))
    if rc != 2 or "runtime=plain" not in text:
        errs.append("plain-java rc=%s: %s" % (rc, text[-200:]))
    return errs


def _chk_fb_valid(output, fixture):          # REQ-552b (valid)
    return [] if '"valid": true' in output else ["forms-batch-valid 가 통과하지 않음: %s" % output[-400:]]


def _chk_fb_invalid(output, fixture):        # REQ-552b (invalid)
    return [] if "[R-F2]" in output and "[BB" not in output and "[SB" not in output else ["R-F2 위반 미검출 또는 다른 규칙 혼입: %s" % output[-400:]]


_FBV, _FBI = TESTS / "validate-fixtures/forms-batch-valid", TESTS / "validate-fixtures/forms-batch-invalid"
STATIC_PRE_CASES = [
    {"id": "inspect-batch(forms-static)", "cmd": _static_cmd, "check": _chk_static},
    {"id": "inspect-batch(forms-static-fields)", "cmd": _static_fields_cmd, "check": _chk_static_fields},
    {"id": "check-test-code(forms-batch-valid)", "cmd": lambda s, p, f: _SP(s, "check-test-code") + ["--profile", "batch", "--batch-map", str(_FBV / "batch-map.json"), "--java-file", str(_FBV / "LegacyExportBatchBlackBoxTest.java"), "--internal-package", "com.example.plain"], "check": _chk_fb_valid},
    {"id": "check-test-code(forms-batch-invalid)", "cmd": lambda s, p, f: _SP(s, "check-test-code") + ["--profile", "batch", "--batch-map", str(_FBI / "batch-map.json"), "--java-file", str(_FBI / "BadOverlayBatchBlackBoxTest.java"), "--internal-package", "com.example.plain"], "check": _chk_fb_invalid, "expect_exit_nonzero": True},
]
def _chk_rf_valid(rule):
    def check(output, fixture):
        return [] if '"valid": true' in output else ["%s 양성이 통과하지 않음: %s" % (rule, output[-400:])]
    return check


def _chk_rf_invalid(rule):
    def check(output, fixture):
        return [] if "[%s]" % rule in output and "[SB" not in output and "[R-F" not in output.replace("[%s]" % rule, "") \
            else ["%s 위반 미검출 또는 다른 규칙 혼입: %s" % (rule, output[-400:])]
    return check


def _rf_ctc(case, rule, valid, java_file="PollServiceStartScheduledBlackBoxTest.java", internal_pkg="com.example.exec"):
    d = TESTS / "validate-fixtures" / case
    return {"id": "check-test-code(%s)" % case,
            "cmd": lambda s, p, f: _SP(s, "check-test-code") + ["--profile", "scheduled", "--batch-map", str(d / "batch-map.json"), "--java-file",
                                                                 str(d / java_file), "--internal-package", internal_pkg],
            "check": (_chk_rf_valid if valid else _chk_rf_invalid)(rule), **({} if valid else {"expect_exit_nonzero": True})}


STATIC_PRE_CASES += [   # 4b R-F3·R-F4 (REQ-541b, 552b) — 규칙은 Task 15, 그 전까지 음성 케이스가 red
    _rf_ctc("rf3-valid", "R-F3", True), _rf_ctc("rf3-invalid", "R-F3", False),
    _rf_ctc("rf4-valid", "R-F4", True), _rf_ctc("rf4-invalid", "R-F4", False),
]
FIXTURES["forms-static"] = {
    "build_system": "maven", "framework": "static negative apps (4a)", "orm": "-", "src_root": "-",
    "skills": [], "pre_cases": STATIC_PRE_CASES, "extra_cases": [],
}


# ─── 배치 실행 형태 4c: java-cron-main (F9, 하위 앱 7개) — 탐지(Task 6·7)·하류(Task 13·14·15) 전 CLI 계약으로 먼저 작성(red) ───
# 엔트리 이름 <main FQN>#<작업 메서드>@<k> (k = 같은 main 안 등록 순서, PF-1: ReportMain report@0·audit@1·settle@2). 선택자 --cron-main / "cron <name>".
JCM_APPS = ("cron-utils", "cron4j", "hand-rolled", "hand-rolled-config", "one-shot", "cron-expression", "cron-unsupported")
_CU = "com.example.cu.ReportMain"
_CU_REPORT, _CU_AUDIT, _CU_SETTLE = _CU + "#report@0", _CU + "#audit@1", _CU + "#settle@2"
_C4J = "com.example.c4j.Cron4jMain"
_C4J_ARCHIVE, _C4J_PURGE, _C4J_AUDIT = _C4J + "#execute@0", _C4J + "#run@1", _C4J + "#run@2"
_HR_CLOSE, _HRC_CLOSE, _OS_EXPORT = "com.example.hr.HrMain#close@0", "com.example.hrc.HrcMain#close@0", "com.example.os.ExportMain#export@0"
_CE_REASON = "form_unknown: spring CronExpression self-scheduling loop"
_CX_VENDOR_REASON = "trigger_unavailable: clock read outside app scope (com.vendor.timeutil.WallClock)"
_JCM_BM = ".bbtg/artifacts/batch-map"


def _line_of(path, token, nth=1):
    """소스 파일에서 token 이 nth 번째로 나오는 줄 번호(1부터) — 하네스 기대 줄을 하드코딩하지 않는다. 없으면 None."""
    seen = 0
    for i, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if token in line:
            seen += 1
            if seen == nth:
                return i
    return None


_CU_SRC = TESTS / "java-cron-main/cron-utils/src/main/java/com/example/cu/ReportMain.java"
_C4J_SRC = TESTS / "java-cron-main/cron4j/src/main/java/com/example/c4j/Cron4jMain.java"


def _jcm_cmd(app, *args):
    return lambda s, p, f: _ib(s, "--path", str(p / app), *args)


def _jcm_row_errs(rows, names, scheduler, lifecycle):
    errs = [] if sorted(rows) == sorted(names) else ["entries: %s (want %s)" % (sorted(rows), sorted(names))]
    for n in names:
        r = rows.get(n) or {}
        got = (r.get("runtime"), r.get("form"), r.get("kind"), r.get("scheduler"), r.get("lifecycle"))
        if got != ("plain", "F9", "cron_main", scheduler, lifecycle):
            errs.append("%s: %s" % (n, got))
    return errs


def _chk_jcm_list(names, scheduler, lifecycle="resident"):     # REQ-505a, 516a·b·c·d (목록 행 + kinds 요약)
    def check(output, fixture):
        d = _extract_json(output) or {}
        errs = _jcm_row_errs(_x_rows(output), names, scheduler, lifecycle)
        kinds = d.get("kinds") or {}
        if kinds.get("cron_main") != len(names):
            errs.append("kinds.cron_main: %s (want %d)" % (kinds.get("cron_main"), len(names)))
        base = {k: kinds.get(k) for k in ("batch_job", "runner", "scheduled_method", "quartz_job")}
        if base != {"batch_job": 0, "runner": 0, "scheduled_method": 0, "quartz_job": 0}:      # LIST_BASE_KINDS 4키는 0 으로 그대로
            errs.append("LIST_BASE_KINDS: %s" % base)
        stems = [(_x_rows(output).get(n) or {}).get("file_stem") for n in names]
        if len(set(stems)) != len(names) or None in stems:
            errs.append("file_stem not distinct: %s" % stems)
        return errs
    return check


def _jcm_entry(d, scheduler, tkind, mode, lifecycle="resident"):
    """cron_main batch-map 공통: runtime/form/kind/scheduler/lifecycle, trigger.kind, injection.mode, generation supported + 사유 없음."""
    e = []
    got = (d.get("runtime"), d.get("form"), d.get("kind"), d.get("scheduler"), d.get("lifecycle"))
    if got != ("plain", "F9", "cron_main", scheduler, lifecycle):
        e.append("runtime/form/kind/scheduler/lifecycle: %s" % (got,))
    if _l_dig(d, "trigger", "kind") != tkind:
        e.append("trigger.kind: %s (want %s)" % (_l_dig(d, "trigger", "kind"), tkind))
    if _l_dig(d, "injection", "mode") != mode:
        e.append("injection.mode: %s (want %s)" % (_l_dig(d, "injection", "mode"), mode))
    if d.get("generation") != "supported" or d.get("generation_reasons"):
        e.append("generation: %s %s" % (d.get("generation"), d.get("generation_reasons")))
    return e


def _sites(d, **kv):
    return [s for s in _l_dig(d, "agent", "sites") or [] if all(s.get(k) == v for k, v in kv.items())]


def _chk_jcm_cu_report(output, fixture):     # REQ-534a(설정 크론 → 재정의), 516a(방언), 542a(동거 suppress), 534a(분 단위 창 30 + 90)
    d = _extract_json(output) or {}
    e = _jcm_entry(d, "cron-utils", "cronutils.externalized", "agent")
    cron = d.get("cron") or {}
    if (cron.get("dialect"), cron.get("expr"), (cron.get("source") or {}).get("kind"), (cron.get("source") or {}).get("key")) != \
            ("unix", "0 4 * * *", "classpath_file", "report.cron"):
        e.append("cron: %s" % cron)
    if "--report.cron=${FIRE_CRON_UNIX}" not in (_l_dig(d, "trigger", "overrides") or []):
        e.append("trigger.overrides lacks --report.cron=${FIRE_CRON_UNIX}: %s" % _l_dig(d, "trigger", "overrides"))
    if _vias(d).get("report.cron") != "overlay_file":
        e.append("report.cron via=%s (want overlay_file)" % _vias(d).get("report.cron"))
    sup = _sites(d, role="cohabitant", action="cronutils_suppress")
    want = {(_CU, "settleLoop", "0 2 * * *"), (_CU, "auditLoop", "* * * * *")}
    if {(s.get("class"), s.get("method"), s.get("expr")) for s in sup} != want or len(sup) != 2:
        e.append("cohabitant cronutils_suppress sites: %s (want %s)" % ([(s.get("method"), s.get("expr")) for s in sup], sorted(want)))
    if _sites(d, role="target"):
        e.append("externalized entry must not have an agent target site: %s" % _sites(d, role="target"))
    if _l_dig(d, "job", "exception_handling") != "caught":
        e.append("job.exception_handling: %s (want caught)" % _l_dig(d, "job", "exception_handling"))
    if _l_dig(d, "observe", "window_s") != 120:
        e.append("observe.window_s: %s (want 120 = fire_lead 30 + 90)" % _l_dig(d, "observe", "window_s"))
    if _l_dig(d, "readiness", "kind") != "log_literal":
        e.append("readiness.kind: %s (want log_literal)" % _l_dig(d, "readiness", "kind"))
    return e


def _chk_jcm_cu_settle(output, fixture):     # REQ-534b(cronutils_fire), 536d(propagates), 520b(agent_marker), 505a(이름 규칙)
    d = _extract_json(output) or {}
    e = _jcm_entry(d, "cron-utils", "cronutils.hardcoded", "agent")
    line = _line_of(_CU_SRC, "et.timeToNextExecution(", 2)          # settleLoop 의 대기 직전 ttn 호출 (reportLoop·settleLoop·auditLoop 순)
    tgt = _sites(d, role="target", action="cronutils_fire")
    if len(tgt) != 1 or (tgt[0].get("class"), tgt[0].get("method"), tgt[0].get("line"), tgt[0].get("expr")) != (_CU, "settleLoop", line, "0 2 * * *"):
        e.append("target cronutils_fire site: %s (want %s#settleLoop:%s expr '0 2 * * *')" % (tgt, _CU, line))
    if _l_dig(d, "job", "exception_handling") != "propagates":
        e.append("job.exception_handling: %s (want propagates)" % _l_dig(d, "job", "exception_handling"))
    if _l_dig(d, "readiness", "kind") != "agent_marker":
        e.append("readiness.kind: %s (want agent_marker)" % _l_dig(d, "readiness", "kind"))
    if (d.get("file_stem"), d.get("pascal_name")) != ("report-main-settle", "ReportMainSettle"):
        e.append("file_stem/pascal_name: %s/%s" % (d.get("file_stem"), d.get("pascal_name")))
    return e


def _chk_jcm_c4j_list(output, fixture):      # REQ-516b, 505a(cron4j-main-execute / -run-1 / -run-2)
    errs = _chk_jcm_list([_C4J_ARCHIVE, _C4J_PURGE, _C4J_AUDIT], "cron4j")(output, fixture)
    rows = _x_rows(output)
    stems = [(rows.get(n) or {}).get("file_stem") for n in (_C4J_ARCHIVE, _C4J_PURGE, _C4J_AUDIT)]
    if stems != ["cron4j-main-execute", "cron4j-main-run-1", "cron4j-main-run-2"]:
        errs.append("file_stems: %s" % stems)
    return errs


def _chk_jcm_c4j_archive(output, fixture):   # REQ-534b(cron4j_fire), 542a(동거 둘 다 cron4j_suppress — 출처와 무관, spec §10)
    d = _extract_json(output) or {}
    e = _jcm_entry(d, "cron4j", "cron4j.hardcoded", "agent")
    tgt = _sites(d, role="target", action="cron4j_fire")
    want_line = _line_of(_C4J_SRC, 's.schedule("0 3 * * *"')
    if len(tgt) != 1 or (tgt[0].get("class"), tgt[0].get("line")) != (_C4J, want_line):
        e.append("target cron4j_fire site: %s (want %s line %s)" % (tgt, _C4J, want_line))
    sup = _sites(d, role="cohabitant", action="cron4j_suppress")
    want_lines = {_line_of(_C4J_SRC, "s.schedule(Optional"), _line_of(_C4J_SRC, 's.schedule("* * * * *"')}
    if {s.get("line") for s in sup} != want_lines or len(sup) != 2:
        e.append("cohabitant cron4j_suppress sites: %s (want lines %s)" % ([(s.get("of"), s.get("line")) for s in sup], sorted(want_lines)))
    cohab = {c.get("name"): c for c in d.get("cohabitants") or []}
    for n in (_C4J_PURGE, _C4J_AUDIT):
        if (cohab.get(n) or {}).get("neutralized_by") != "agent":
            e.append("cohabitant %s neutralized_by: %s (want agent)" % (n, (cohab.get(n) or {}).get("neutralized_by")))
    if _l_dig(d, "job", "exception_handling") != "caught":
        e.append("job.exception_handling: %s (want caught — cron4j catches)" % _l_dig(d, "job", "exception_handling"))
    if d.get("file_stem") != "cron4j-main-execute":
        e.append("file_stem: %s" % d.get("file_stem"))
    return e


def _chk_jcm_c4j_purge(output, fixture):     # REQ-534a(env PURGE_CRON 재정의 — 크론 값은 env/overlay_file 만)
    d = _extract_json(output) or {}
    e = _jcm_entry(d, "cron4j", "cron4j.externalized", "agent")
    if _vias(d).get("PURGE_CRON") != "env":
        e.append("PURGE_CRON via=%s (want env)" % _vias(d).get("PURGE_CRON"))
    ovs = _l_dig(d, "trigger", "overrides") or []
    if "--PURGE_CRON=${FIRE_CRON_UNIX}" not in ovs:      # 4b env via 형식(java-executor "--SYNC_INITIAL_MS=…")과 같은 "--<ENV>=<값>" 한 형식 (fix round 1 Ruling)
        e.append("trigger.overrides lacks --PURGE_CRON=${FIRE_CRON_UNIX} (4b env form): %s" % ovs)
    if _l_dig(d, "job", "exception_handling") != "caught":
        e.append("job.exception_handling: %s (want caught)" % _l_dig(d, "job", "exception_handling"))
    if d.get("file_stem") != "cron4j-main-run-1":
        e.append("file_stem: %s" % d.get("file_stem"))
    return e


def _chk_jcm_hr_close(output, fixture):      # REQ-537a(시계 이동 계획), 516c(비교 방식·폴링 간격), 520b(agent_marker 아님)
    d = _extract_json(output) or {}
    e = _jcm_entry(d, "hand_rolled", "clock.hardcoded", "agent")
    clock = d.get("clock") or {}
    want = {"target": "02:00", "granularity": "minute", "compare": "equals", "zone": "UTC", "scope": ["com.example.hr"], "loop_sleep_ms": 1000}
    got = {k: clock.get(k) for k in want}
    if got != want or (clock.get("source") or {}).get("kind") != "literal":
        e.append("clock: %s" % clock)
    if _l_dig(d, "agent", "clock") != {"scope": ["com.example.hr"], "target": "02:00", "zone": "UTC", "lead_ms": 30000}:
        e.append("agent.clock: %s" % _l_dig(d, "agent", "clock"))
    if _l_dig(d, "agent", "sites") != []:
        e.append("agent.sites: %s (want [] — clock only)" % _l_dig(d, "agent", "sites"))
    rk = _l_dig(d, "readiness", "kind")
    if rk not in ("db_write", "log_literal"):
        e.append("readiness.kind: %s (want db_write|log_literal, not agent_marker)" % rk)
    return e


def _chk_jcm_hrc_close(output, fixture):     # REQ-534c(설정 시각 재정의), 534a(분 단위 창)
    d = _extract_json(output) or {}
    e = _jcm_entry(d, "hand_rolled", "clock.externalized", "none")
    if _vias(d).get("close.time") != "overlay_file":
        e.append("close.time via=%s (want overlay_file)" % _vias(d).get("close.time"))
    if "--close.time=${FIRE_TIME}" not in (_l_dig(d, "trigger", "overrides") or []):
        e.append("trigger.overrides lacks --close.time=${FIRE_TIME}: %s" % _l_dig(d, "trigger", "overrides"))
    if _l_dig(d, "observe", "window_s") != 120:
        e.append("observe.window_s: %s (want 120)" % _l_dig(d, "observe", "window_s"))
    return e


_OS_EXIT = {"0": "success", "2": "System.exit(2)", "3": "System.exit(3)", "1": "uncaught exception"}   # Global Constraints 표기 + Ruling(exit 3 경로 유지)


def _chk_jcm_os_list(output, fixture):       # REQ-516d, 534d(terminating)
    return _chk_jcm_list([_OS_EXPORT], "one_shot", "terminating")(output, fixture)


def _chk_jcm_os_export(output, fixture):     # REQ-534d(1회 실행 + 종료 코드), 540a(db_per_test 역전파), 525a(프로브 필요)
    d = _extract_json(output) or {}
    e = _jcm_entry(d, "one_shot", "oneshot", "none", "terminating")
    ec = d.get("exit_code") or {}
    if ec.get("mapping") != _OS_EXIT:
        e.append("exit_code.mapping: %s (want %s)" % (ec.get("mapping"), _OS_EXIT))
    if "generator" in ec:
        e.append("exit_code must not carry generator: %s" % ec)
    if _l_dig(d, "isolation", "mode") != "db_per_test":
        e.append("isolation.mode: %s (want db_per_test)" % _l_dig(d, "isolation", "mode"))
    vias = _vias(d)
    e += ["%s via=%s (want overlay_file)" % (k, vias.get(k)) for k in ("db.url", "db.user", "db.password", "partner.base-url") if vias.get(k) != "overlay_file"]
    if d.get("probe") != {"required": True, "verified": None}:
        e.append("probe: %s (want {required: true, verified: null})" % d.get("probe"))
    if (d.get("file_stem"), d.get("pascal_name")) != ("export-main-export", "ExportMainExport"):
        e.append("file_stem/pascal_name: %s/%s" % (d.get("file_stem"), d.get("pascal_name")))
    return e


def _chk_jcm_ce_list(output, fixture):       # REQ-502c(form unknown) — rc 0
    rows = list(_x_rows(output).values())
    if len(rows) != 1:
        return ["rows: %s (want 1)" % [r.get("name") for r in rows]]
    r = rows[0]
    e = [] if (r.get("runtime"), r.get("form")) == ("spring", "unknown") else ["runtime/form: %s/%s" % (r.get("runtime"), r.get("form"))]
    if r.get("generation") != "unsupported" or _CE_REASON not in (r.get("generation_reasons") or []):
        e.append("generation/reasons: %s %s" % (r.get("generation"), r.get("generation_reasons")))
    return e


def _chk_jcm_cx_list(output, fixture):       # REQ-534e(trigger_unavailable 2행)
    rows = _x_rows(output)
    e = [] if len(rows) == 2 else ["rows: %s (want 2)" % sorted(rows)]
    by_cls = {n.split("#")[0]: r for n, r in rows.items()}
    for cls, prefix in (("com.example.cx.FileCronMain", "trigger_unavailable:"), ("com.example.cx.VendorClockMain", _CX_VENDOR_REASON)):
        r = by_cls.get(cls) or {}
        if r.get("generation") != "unsupported" or not any(x.startswith(prefix) for x in r.get("generation_reasons") or []):
            e.append("%s: %s %s (want %r)" % (cls, r.get("generation"), r.get("generation_reasons"), prefix))
    return e


def _chk_jcm_env(service):                   # REQ-526a·d, 534d(1회 실행형은 batch 서비스) — 서비스 렌더링은 탐지 결과로 (spec §3.1)
    other = "batch" if service == "scheduled" else "scheduled"
    def check(output, fixture):
        d = _extract_json(output) or {}
        recipes = d.get("recipes") or {}
        compose = recipes.get("compose_%s_plain" % service) or ""
        e = []
        block = _service_block(compose, service)
        if block is None:
            e.append("no `%s` service block in recipes.compose_%s_plain (recipes=%s)" % (service, service, sorted(recipes)))
        elif "    networks: [bbtg-sandbox]\n" not in block:
            e.append("%s service networks must be exactly [bbtg-sandbox]: %r" % (service, block[-200:]))
        if _service_block(compose, other) is not None or "compose_%s_plain" % other in recipes:
            e.append("unexpected %s service/recipe" % other)
        rt = d.get("runtime") or {}
        if rt.get("services") != [service]:
            e.append("runtime.services: %s (want [%s])" % (rt.get("services"), service))
        return e
    return check


_CU_EXTERNALIZED_NOTE = "failure continuation not observable for externalized cron-utils entry (fires once)"   # R-6 문구 (Global Constraints)


def _jcm_plan(case_id, app, stem, want_ids, extra=None, mode="scheduled", notes=None):
    """plan-tests(4c): 케이스 id 목록(순서 포함) + extra(by_id) 위반. (4b _plan_ids_check 의 공통 키 요구는 cron_main 케이스에 맞지 않아 쓰지 않는다 — spec §11)"""
    def check(output, fixture):
        d = _extract_json(output) or {}
        cases = d.get("test_cases") or []
        ids = [c.get("id") for c in cases]
        errs = [] if ids == list(want_ids) else ["case ids: %s (want %s) notes=%s" % (ids, list(want_ids), d.get("notes"))]
        by_id = {c.get("id"): c.get("expected") or {} for c in cases}
        if notes is not None:
            text = " ".join(d.get("notes")) if isinstance(d.get("notes"), list) else str(d.get("notes") or "")
            errs += [] if notes in text else ["plan notes lack %r: %r" % (notes, d.get("notes"))]
        return errs + (extra(by_id) if extra and not errs else [])
    return {"id": case_id, "cmd": lambda s, p, f: _SP(s, "plan-tests") + ["--entry-kind", mode, "--batch-map", str(p / app / _JCM_BM / (stem + ".json")),
                                                                          "--output", str(p / app / ".bbtg/artifacts/test-plan")],
            "check": check}


def _chk_jcm_mode_mismatch(output, fixture):     # spec §11: 모드·lifecycle 불일치 → exit 2 + 문구
    return [] if "cron_main lifecycle terminating not plannable with --entry-kind scheduled" in output else ["no mismatch message: %s" % output[-400:]]


def _chk_jcm_depmap(output, fixture):         # REQ-505a(1회 실행형 batch 모드)
    d = Path(fixture["_project_dir"]) / "one-shot" / ".bbtg/artifacts/dependency-map"
    blob = (output + "\n".join(p.read_text(encoding="utf-8") for p in sorted(d.glob("*.md")))).lower() if d.exists() else output.lower()
    return [] if "export_input" in blob and "export_result" in blob else ["dependency-map(one-shot): %s" % output[-400:]]


def _chk_jcm_derive(output, fixture):         # REQ-505a(선택자 `cron …#settle@2` → settle 테이블만)
    blob = json.dumps(_extract_json(output) or {}).lower()
    miss = [t for t in ("settle_attempt", "settle_marker", "settle_result") if t not in blob]
    extra = [t for t in ("audit_log", "report_log") if t in blob]
    return [] if not miss and not extra else ["derive-test-data(cu-settle): missing %s, other entry tables %s: %s" % (miss, extra, output[-300:])]


JCM_PRE_CASES = [
    {"id": "inspect-batch(jcm-cu-list)", "cmd": _jcm_cmd("cron-utils", "--list"), "check": _chk_jcm_list([_CU_REPORT, _CU_AUDIT, _CU_SETTLE], "cron-utils")},
    {"id": "inspect-batch(jcm-cu-report)", "cmd": _jcm_cmd("cron-utils", "--cron-main", _CU_REPORT), "check": _chk_jcm_cu_report},   # 저장 — plan-tests(jcm-cu-report)
    {"id": "inspect-batch(jcm-cu-settle)", "cmd": _jcm_cmd("cron-utils", "--cron-main", _CU_SETTLE), "check": _chk_jcm_cu_settle},   # 저장 — plan-tests 가 읽는다
    {"id": "inspect-batch(jcm-c4j-list)", "cmd": _jcm_cmd("cron4j", "--list"), "check": _chk_jcm_c4j_list},
    {"id": "inspect-batch(jcm-c4j-archive)", "cmd": _jcm_cmd("cron4j", "--cron-main", _C4J_ARCHIVE), "check": _chk_jcm_c4j_archive},   # 저장
    {"id": "inspect-batch(jcm-c4j-purge)", "cmd": _jcm_cmd("cron4j", "--cron-main", _C4J_PURGE, "--no-save"), "check": _chk_jcm_c4j_purge},
    {"id": "inspect-batch(jcm-hr-list)", "cmd": _jcm_cmd("hand-rolled", "--list"), "check": _chk_jcm_list([_HR_CLOSE], "hand_rolled")},
    {"id": "inspect-batch(jcm-hr-close)", "cmd": _jcm_cmd("hand-rolled", "--cron-main", _HR_CLOSE), "check": _chk_jcm_hr_close},   # 저장
    {"id": "inspect-batch(jcm-hrc-close)", "cmd": _jcm_cmd("hand-rolled-config", "--cron-main", _HRC_CLOSE, "--no-save"), "check": _chk_jcm_hrc_close},
    {"id": "inspect-batch(jcm-os-list)", "cmd": _jcm_cmd("one-shot", "--list"), "check": _chk_jcm_os_list},
    {"id": "inspect-batch(jcm-os-export)", "cmd": _jcm_cmd("one-shot", "--cron-main", _OS_EXPORT), "check": _chk_jcm_os_export},   # 저장 — plan-tests·dependency-map 이 읽는다
    {"id": "inspect-batch(jcm-ce-list)", "cmd": _jcm_cmd("cron-expression", "--list", "--no-save"), "check": _chk_jcm_ce_list},
    {"id": "inspect-batch(jcm-cx-list)", "cmd": _jcm_cmd("cron-unsupported", "--list", "--no-save"), "check": _chk_jcm_cx_list},
    {"id": "prepare-test-env(jcm-cu)", "cmd": lambda s, p, f: _SP(s, "prepare-test-env") + ["--path", str(p / "cron-utils")], "check": _chk_jcm_env("scheduled")},
    {"id": "prepare-test-env(jcm-hr)", "cmd": lambda s, p, f: _SP(s, "prepare-test-env") + ["--path", str(p / "hand-rolled")], "check": _chk_jcm_env("scheduled")},
    {"id": "prepare-test-env(jcm-hrc)", "cmd": lambda s, p, f: _SP(s, "prepare-test-env") + ["--path", str(p / "hand-rolled-config")], "check": _chk_jcm_env("scheduled")},
    {"id": "prepare-test-env(jcm-os)", "cmd": lambda s, p, f: _SP(s, "prepare-test-env") + ["--path", str(p / "one-shot")], "check": _chk_jcm_env("batch")},
    # REQ-536d·533c·537a·534d (plan Task 14): 상주형은 scheduled 모드, 1회 실행형은 batch 모드
    _jcm_plan("plan-tests(jcm-cu-settle)", "cron-utils", "report-main-settle", ["cronAgent_settle", "failureStops_settle", "failureControl_settle"],
              lambda b: [] if "--bbtg.agent.period-ms=2000" in ((b.get("failureStops_settle") or {}).get("override_args") or [])
              else ["failureStops_settle.override_args lacks --bbtg.agent.period-ms=2000: %s" % (b.get("failureStops_settle") or {}).get("override_args")]),
    _jcm_plan("plan-tests(jcm-cu-report)", "cron-utils", "report-main-report", ["cronProperty_report"],      # R-6: externalized → 실패 케이스 없음 + notes 사유 (조용한 누락 방지)
              lambda b: [], notes=_CU_EXTERNALIZED_NOTE),
    _jcm_plan("plan-tests(jcm-c4j-archive)", "cron4j", "cron4j-main-execute", ["cronAgent_execute", "failureContinues_execute", "failureControl_execute"]),
    _jcm_plan("plan-tests(jcm-hr-close)", "hand-rolled", "hr-main-close", ["clockShift_close", "failureStops_close", "failureControl_close"],
              lambda b: [] if (b.get("clockShift_close") or {}).get("clock") == {"target": "02:00", "scope": ["com.example.hr"], "lead_eff": 30000}
              else ["clockShift_close.clock: %s" % (b.get("clockShift_close") or {}).get("clock")]),
    _jcm_plan("plan-tests(jcm-os-export)", "one-shot", "export-main-export", ["oneShot_export", "oneShotFailure_export"],
              lambda b: _want(b, "oneShot_export", isolation="db_per_test") + _want(b, "oneShotFailure_export", isolation="db_per_test")
              + ([] if str((b.get("oneShot_export") or {}).get("exit_code")) == "0" else ["oneShot_export.exit_code: %r (want 0)" % (b.get("oneShot_export") or {}).get("exit_code")])
              + ([] if str((b.get("oneShotFailure_export") or {}).get("exit_code")) == "2" else ["oneShotFailure_export.exit_code: %r (want 2)" % (b.get("oneShotFailure_export") or {}).get("exit_code")]),
              mode="batch"),
    {"id": "plan-tests(jcm-os-mode-mismatch)", "cmd": lambda s, p, f: _SP(s, "plan-tests") + ["--entry-kind", "scheduled", "--batch-map", str(p / "one-shot" / _JCM_BM / "export-main-export.json"),
                                                                                             "--output", str(p / "one-shot/.bbtg/artifacts/test-plan")],
     "check": _chk_jcm_mode_mismatch, "expect_exit_nonzero": True, "expect_exit_code": 2},
    {"id": "dependency-map(jcm-os-export)", "cmd": lambda s, p, f: _SP(s, "dependency-map") + ["--entry-kind", "batch", "--batch-map", str(p / "one-shot" / _JCM_BM / "export-main-export.json"),
                                                                                               "--src-root", str(p / "one-shot/src/main/java"), "--output", str(p / "one-shot/.bbtg/artifacts/dependency-map")],
     "check": _chk_jcm_depmap},
    {"id": "derive-test-data(jcm-cu-settle)", "cmd": lambda s, p, f: _SP(s, "derive-test-data") + ["--entry", "cron " + _CU_SETTLE, "--project-root", str(p / "cron-utils"), "--format", "json"],
     "check": _chk_jcm_derive},
    _rf_ctc("rf4-clock-valid", "R-F4", True, java_file="HrMainCloseScheduledBlackBoxTest.java", internal_pkg="com.example.hr"),     # REQ-552b(시계 이동 설정은 launcher 만)
    _rf_ctc("rf4-clock-invalid", "R-F4", False, java_file="HrMainCloseScheduledBlackBoxTest.java", internal_pkg="com.example.hr"),
]
FIXTURES["java-cron-main"] = {
    "build_system": "maven", "framework": "plain java (F9 main cron, 7 apps)", "orm": "jdbc", "src_root": "<app>/src/main/java",
    "base_package": "com.example", "skills": [], "pre_cases": JCM_PRE_CASES, "extra_cases": [],
    "subprojects": list(JCM_APPS),        # 하위 앱마다 .bbtg/artifacts/batch-map 을 초기화한다 (낡은 batch-map 으로 하류 케이스가 통과하지 않게)
}


# ─── 4d: tests/variants (10) 정적 케이스 + expected_java_release (Task 2 — 기능 전 red, tests/expected_red.py 의 XFAIL) ───
# variant 케이스는 원본이 아니라 스크래치(materialize: base 복사 + drop + fixture 덮기 + lib.txt → lib/)에서 돈다 (REQ-535).
# 명령 앞에 `env` 로 variant 의 jdk.build/jdk.tool(JAVA_HOME·PATH·BBTG_BUILD_JAVA_HOME·BBTG_TOOL_JAVA_HOME)을 둔다 — 호스트 기본 java 와 무관.
import expected_java_release as EJR   # noqa: E402
import expected_red as RED            # noqa: E402
import variant_profile as VP          # noqa: E402

_V_TMP = []
atexit.register(lambda: [shutil.rmtree(d, ignore_errors=True) for d in _V_TMP])


def _v_tmp(prefix):
    d = Path(tempfile.mkdtemp(prefix=prefix))
    _V_TMP.append(d)
    return d


_V = {v.name: v for v in VP.all_variants()}
_V_SRC_ROOT = {"legacy-ant": "src", "legacy-eclipse": "src", "multimodule": "batch-app/src/java", "multimodule-gradle": "batch-app/src/java"}
_V_NAMES = {   # --list 에 반드시 있어야 할 엔트리 이름 (기준 fixture 와 같은 잡·같은 기대값)
    "springboot2-batch": {"settlementJob", "fullScanJob", "strictJob", "legacyJob", "PurgeRunner"},
    "springboot2-scheduled": {"com.example.settle.schedule.CleanupScheduler#purgeExpired", "com.example.settle.schedule.RateRefresher#refresh",
                              "com.example.settle.schedule.ReportMailer#sendAsync", "com.example.settle.schedule.SettleScheduler#settleDaily",
                              "settle.nightly", "health.ping"},
    "spring5-batch-plain": {"archiveJob", "fixedMain", "legacyExport", "settle", "strictExport"},
    "spring5-quartz-plain": {"purgeScheduler/purge.purgeJob", "schedA/report.dailyReport", "schedB/report.dailyReport",
                             "settleScheduler/settle.settleJob", "archiveSched/archive.archiveJob"},
    "gradle-batch-plain": {"archiveJob", "fixedMain", "legacyExport", "settle", "strictExport"},
    "gradle-java-executor": {"com.example.jx.Main#main@%d" % k for k in range(1, 8)} | {"com.example.jx.IgnoreMain#main@1"},
    "legacy-eclipse": {"exportJob"},
}
_V_BLOCKING = ("build_unsupported:", "java_level_unknown:", "java_level_unsupported:", "runtime_unknown:")


def _venv(v):
    return ["env"] + ["%s=%s" % kv for kv in VP.jdk_env(v).items()]


def _v_list_rows(output):
    data = _extract_json(output)
    return None if not data else (data.get("entry_points") or [])


def _chk_v_inspect(name):     # REQ-586a·d, 585a, 587a, 589a·b, 597a, 598a, 603b — runtime·adapter·form·module (단일 모듈 "." — Task 15)
    v = _V[name]

    def chk(output, fixture):
        rows = _v_list_rows(output)
        if rows is None:
            return ["failed to parse JSON output"]
        if not rows:
            return ["no entry_points"]
        errs = []
        module_adapters = v.expect.get("module_adapters") or {}
        module_runtimes = v.expect.get("module_runtimes") or {}
        for e in rows:
            mod = e.get("module")
            adapter = (e.get("runtime_evidence") or {}).get("adapter") if isinstance(e.get("runtime_evidence"), dict) else None
            want_rt = module_runtimes.get(mod) if v.runtime is None else v.runtime
            want_ad = module_adapters.get(mod) if v.adapter is None else v.adapter
            if v.runtime is not None and mod != ".":
                errs.append("%s module=%r (want '.')" % (e.get("name"), mod))
            if e.get("runtime") != want_rt or adapter != want_ad:
                errs.append("%s runtime/adapter=%s/%s (want %s/%s)" % (e.get("name"), e.get("runtime"), adapter, want_rt, want_ad))
            blk = [r for r in e.get("generation_reasons") or [] if str(r).startswith(_V_BLOCKING)]
            if blk:
                errs.append("%s blocked: %s" % (e.get("name"), blk[:2]))
        forms = sorted({str(e.get("form")) for e in rows})
        if forms != sorted(v.forms):
            errs.append("forms=%s (want %s)" % (forms, sorted(v.forms)))
        names = {e.get("name") for e in rows}
        miss = sorted(_V_NAMES.get(name, set()) - names)
        if miss:
            errs.append("missing entries %s" % miss)
        if v.expect.get("entries"):
            mods = {e.get("module") for e in rows}
            want_mods = set(v.expect["entries"])
            if mods != want_mods:
                errs.append("modules=%s (want %s; no 'common', no aggregate)" % (sorted(map(str, mods)), sorted(want_mods)))
            got = {(e.get("module"), e.get("name")) for e in rows}
            miss = sorted((m, n) for m, ns in v.expect["entries"].items() for n in ns if (m, n) not in got)
            if miss:
                errs.append("missing module entries %s" % miss)
        warn = [w for w in (_extract_json(output) or {}).get("warnings") or [] if "JobBuilderFactory" in str(w)]
        if warn:
            errs.append("JobBuilderFactory warning still present (REQ-603b): %s" % warn[:1])
        return errs
    return chk


def _chk_v_eclipse_var(output, fixture):     # REQ-598c
    rows = _v_list_rows(output)
    if rows is None:
        return ["failed to parse JSON output"]
    reasons = sorted({str(r) for e in rows for r in e.get("generation_reasons") or []})
    return [] if rows and "build_unsupported: eclipse classpath variable MYLIB" in reasons else ["reasons=%s" % reasons[:5]]


def _v_var_cmd(skills_dir, project_dir, fixture):
    d = _v_tmp("bbtg-v-var-") / "legacy-eclipse"
    shutil.copytree(project_dir, d, ignore=shutil.ignore_patterns(".bbtg", "target"))
    cp = d / ".classpath"
    cp.write_text(cp.read_text(encoding="utf-8").replace('\t<classpathentry kind="output" path="bin"/>',
                                                          '\t<classpathentry kind="var" path="MYLIB/extra.jar"/>\n\t<classpathentry kind="output" path="bin"/>'), encoding="utf-8")
    return _venv(_V["legacy-eclipse"]) + _ib(skills_dir, "--path", str(d), "--list", "--no-save")


def _v_lib_dir(v):
    return v.expect.get("lib_dir") or {"gradle": "build/bbtg-lib", "ant": ".bbtg/build/lib", "eclipse": ".bbtg/build/lib"}.get(v.build, "target/bbtg-lib")


def _chk_v_env(name, module=None):     # REQ-600a, 587a, 597a, 598a, 589a·b, 604b — runtime 섹션 신규 필드 (R-18) / Boot project 2종
    v = _V[name]

    def chk(output, fixture):
        data = _extract_json(output)
        if not data:
            return ["failed to parse JSON output"]
        if v.runtime == "boot":
            proj = data.get("project") or {}
            got = (proj.get("java_release"), proj.get("runtime_image"))
            return [] if got == (v.java_release, v.runtime_image) else ["project java_release/runtime_image=%s (want %s)" % (got, (v.java_release, v.runtime_image))]
        rt = data.get("runtime")
        if not isinstance(rt, dict):
            return ["no runtime section"]
        want = {"build": v.build, "java_release": v.java_release, "runtime_image": v.runtime_image}
        if module is None:
            want.update({"adapter": v.adapter, "runtime": v.runtime, "module": "."})
            if v.build == "eclipse":
                want.update({"strategy": "classes_dir", "app_artifact": ".bbtg/build/classes", "lib_dir": ".bbtg/build/lib"})
            else:
                want.update({"strategy": "copy_dependencies", "lib_dir": _v_lib_dir(v)})
        else:
            want.update({"module": module, "adapter": v.expect["module_adapters"][module], "runtime": v.expect["module_runtimes"][module]})
        errs = ["%s=%r (want %r)" % (k, rt.get(k), w) for k, w in want.items() if rt.get(k) != w]
        paths = [m.get("path") for m in rt.get("modules") or [] if isinstance(m, dict)]
        want_paths = v.expect.get("modules") or ["."]
        if sorted(map(str, paths)) != sorted(want_paths):
            errs.append("modules[*].path=%s (want %s)" % (paths, want_paths))
        if rt.get("unsupported"):
            errs.append("unsupported=%s" % rt.get("unsupported"))
        return errs
    return chk


def _chk_v_no_module(output, fixture):     # REQ-604a: 후보 모듈 2개 이상 + --module 없음 → exit 2 + 후보 목록
    return [] if "multiple modules contain batch entry points: batch-app, cron-app" in output else ["stderr lacks candidate list: %s" % output.strip()[-300:]]


def _v_pte(*extra):
    return lambda s, p, f: _venv(_V[f["variant"]]) + _SP(s, "prepare-test-env") + ["--path", str(p)] + list(extra)


def _v_layout_cmd(tool_name):     # REQ-589c (Task 22): multimodule batch-app 의 src/java 엔트리를 --layout 으로 찾는다
    def cmd(skills_dir, project_dir, fixture):
        v = _V[fixture["variant"]]
        layout = str(project_dir / ".bbtg/artifacts/test-env/runtime.json")
        bm = str(project_dir / ".bbtg/artifacts/batch-map/settleJob.json")
        pre = [_ib(skills_dir, "--path", str(project_dir), "--job", "settleJob", "--module", "batch-app")]
        if tool_name == "derive-test-data":
            pre.append(_SP(skills_dir, "dependency-map") + ["--entry-kind", "batch", "--batch-map", bm])
            main = _SP(skills_dir, "derive-test-data") + ["--entry", "batch settleJob", "--project-root", str(project_dir), "--layout", layout]
        else:
            main = _SP(skills_dir, "plan-tests") + ["--entry-kind", "batch", "--batch-map", bm, "--layout", layout]
        env = " ".join(shlex.quote(x) for x in _venv(v))
        script = "; ".join("%s %s >/dev/null 2>&1" % (env, " ".join(shlex.quote(str(a)) for a in c)) for c in pre)
        return ["bash", "-c", script + "; " + env + " " + " ".join(shlex.quote(str(a)) for a in main)]
    return cmd


def _chk_v_layout(tool_name):
    """plan-tests: 레이아웃 사용 줄(stderr)에 모듈 소스 루트 batch-app/src/java 가 있어야 한다.
    derive-test-data: 출력 JSON 의 layout.source_roots·mapper_dirs 가 모듈 루트 기준(batch-app/src/java, batch-app/src/res/mapper)이어야 한다.
    이름(SettleMain·settleJob)은 args·batch-map 이 그대로 되풀이하므로 증거가 아니다."""
    def chk(output, fixture):
        data = _extract_json(output)
        if not data:
            return ["failed to parse JSON output"]
        if tool_name == "plan-tests":
            return [] if re.search(r"\[plan-tests\] layout 사용: modules=batch-app source_roots=\S*batch-app/src/java\b", output) else \
                ["no '[plan-tests] layout 사용: … batch-app/src/java' line — --layout was not used"]
        lay = data.get("layout") or {}
        roots = [str(x).replace("\\", "/") for x in lay.get("source_roots", [])]
        maps = [str(x).replace("\\", "/") for x in lay.get("mapper_dirs", [])]
        errs = []
        if not any(x.endswith("/batch-app/src/java") for x in roots):
            errs.append("layout.source_roots=%s (want …/batch-app/src/java)" % roots)
        if not any(x.endswith("/batch-app/src/res/mapper") for x in maps):
            errs.append("layout.mapper_dirs=%s (want …/batch-app/src/res/mapper — <resource_root>/mapper)" % maps)
        return errs
    return chk


_V_SCAN_TEST = "bbtg-test/java/com/example/eclipse/ExportJobBatchBlackBoxTest.java"


def _v_scan_cmd(skills_dir, project_dir, fixture):     # REQ-589c (Task 22): legacy-eclipse 의 테스트 루트 bbtg-test/java 를 --layout 으로
    v = _V["legacy-eclipse"]                           # runtime.json 은 inspect-batch(저장) → prepare-test-env 가 쓴다 — 그 다음 --layout 으로 스캔
    test_file = Path(project_dir) / _V_SCAN_TEST
    test_file.parent.mkdir(parents=True, exist_ok=True)
    test_file.write_text("package com.example.eclipse;\nimport org.junit.jupiter.api.Test;\n"
                         "public class ExportJobBatchBlackBoxTest {\n  @Test void happy() { }\n}\n", encoding="utf-8")
    env = " ".join(shlex.quote(x) for x in _venv(v))
    pre = [_ib(skills_dir, "--path", str(project_dir), "--job", "exportJob"), _SP(skills_dir, "prepare-test-env") + ["--path", str(project_dir)]]
    script = "; ".join("%s %s >/dev/null 2>&1" % (env, " ".join(shlex.quote(str(a)) for a in c)) for c in pre)
    main = _SP(skills_dir, "scan-test-assets") + ["--path", str(project_dir), "--layout", str(project_dir / ".bbtg/artifacts/test-env/runtime.json"),
                                                 "--entry", "batch exportJob", "--no-save"]
    return ["bash", "-c", script + "; " + env + " " + " ".join(shlex.quote(str(a)) for a in main)]


def _chk_v_scan(output, fixture):
    data = _extract_json(output)
    if not data:
        return ["failed to parse JSON output"]
    names = [t.get("name") for t in data.get("test_classes", [])]
    errs = []
    if data.get("test_roots") != ["bbtg-test/java"]:
        errs.append("test_roots=%s (want ['bbtg-test/java'] — the layout test_source_root)" % data.get("test_roots"))
    if names != ["ExportJobBatchBlackBoxTest"]:
        errs.append("test_classes=%s (the class under bbtg-test/java was not scanned)" % names)
    if data.get("base_package") != "com.example.eclipse":
        errs.append("base_package=%r (want com.example.eclipse — found under the layout source root src, not src/main/java)" % data.get("base_package"))
    return errs


# expected_java_release(<key>) — runtime 섹션이 있으면 runtime.java_release·runtime_image(None → runtime.unsupported 에 java_level_unknown:),
# 없으면(Boot·배치 없는 앱) java_level.parse_release(project.java_version)·runtime_image (Task 5).
def _jr_cmd(key):
    def cmd(skills_dir, project_dir, fixture):
        src = project_dir if key.startswith("variants/") else (TESTS / key)
        d = _v_tmp("bbtg-jr-") / Path(key).name
        shutil.copytree(src, d, ignore=shutil.ignore_patterns("target", ".bbtg"))
        extra = ["--module", "batch-app"] if key in ("variants/multimodule", "variants/multimodule-gradle") else []
        pre = _venv(_V[key.split("/", 1)[1]]) if key.startswith("variants/") else []
        return pre + _SP(skills_dir, "prepare-test-env") + ["--path", str(d)] + extra
    return cmd


def _chk_jr(key):
    exp = EJR.EXPECTED[key]

    def chk(output, fixture):
        data = _extract_json(output)
        if not data:
            return ["failed to parse JSON output"]
        rt = data.get("runtime")
        if isinstance(rt, dict):
            if exp is None:
                return [] if any(str(r).startswith("java_level_unknown:") for r in rt.get("unsupported") or []) else \
                    ["runtime.unsupported lacks java_level_unknown: (%s)" % rt.get("unsupported")]
            got = (rt.get("java_release"), rt.get("runtime_image"))
            return [] if got == exp else ["runtime java_release/runtime_image=%s (want %s)" % (got, exp)]
        try:
            sys.path.insert(0, str(TESTS.parent / "skills"))
            from common_lib import java_level      # Task 5
        except ImportError as exc:
            return ["common_lib.java_level unavailable (%s)" % exc]
        jv = (data.get("project") or {}).get("java_version")
        rel = java_level.parse_release(jv)
        if exp is None:
            return [] if rel is None else ["parse_release(%r)=%r (want None — no Java level declared)" % (jv, rel)]
        return [] if (rel, java_level.runtime_image(rel) if rel else None) == exp else ["parse_release(%r)=%r (want %s)" % (jv, rel, exp)]
    return chk


def _jr_case(key):
    return {"id": "expected_java_release(%s)" % key, "cmd": _jr_cmd(key), "check": _chk_jr(key)}


for _name, _v in sorted(_V.items()):
    _pre = [{"id": "inspect-batch(variants/%s)" % _name, "cmd": (lambda n: lambda s, p, f: _venv(_V[n]) + _ib(s, "--path", str(p), "--list", "--no-save"))(_name),
             "check": _chk_v_inspect(_name)}]
    if _name == "legacy-eclipse":
        _pre.append({"id": "inspect-batch(variants/legacy-eclipse var)", "cmd": _v_var_cmd, "check": _chk_v_eclipse_var})
    if _v.expect.get("module_adapters"):
        _pre += [{"id": "prepare-test-env(variants/%s)" % _name, "cmd": _v_pte(), "check": _chk_v_no_module, "expect_exit_nonzero": True, "expect_exit_code": 2},
                 {"id": "prepare-test-env(variants/%s --module cron-app)" % _name, "cmd": _v_pte("--module", "cron-app"), "check": _chk_v_env(_name, "cron-app")},
                 {"id": "prepare-test-env(variants/%s --module batch-app)" % _name, "cmd": _v_pte("--module", "batch-app"), "check": _chk_v_env(_name, "batch-app")}]
    else:
        _pre.append({"id": "prepare-test-env(variants/%s)" % _name, "cmd": _v_pte(), "check": _chk_v_env(_name)})
    if _name == "multimodule":
        _pre += [{"id": "plan-tests(variants/multimodule)", "cmd": _v_layout_cmd("plan-tests"), "check": _chk_v_layout("plan-tests")},
                 {"id": "derive-test-data(variants/multimodule)", "cmd": _v_layout_cmd("derive-test-data"), "check": _chk_v_layout("derive-test-data")}]
    if _name == "legacy-eclipse":
        _pre.append({"id": "scan-test-assets(variants/legacy-eclipse)", "cmd": _v_scan_cmd, "check": _chk_v_scan})
    FIXTURES["variants/" + _name] = {
        "build_system": _v.build, "framework": "4d variant %s/%s Java %s" % (_v.runtime or "multi", _v.adapter or "per-module", _v.java_release),
        "orm": "-", "src_root": _V_SRC_ROOT.get(_name, "src/main/java"), "base_package": _v.base_package, "skills": [],
        "pre_cases": _pre, "extra_cases": [_jr_case("variants/" + _name)], "variant": _name, "materialize": True,
    }

for _key in EJR.EXPECTED:
    if _key.startswith("variants/"):
        continue
    _owner_fixture = _key.split("/", 1)[0]
    FIXTURES[_owner_fixture].setdefault("extra_cases", []).append(_jr_case(_key))


# ─────────────────────────────────────────────
# 테스트 러너
# ─────────────────────────────────────────────

def run_skill_test(skill_name, cmd_builder, checker, skills_dir, project_dir, fixture,
                   expect_exit_nonzero=False, expect_exit_code=None):
    """단일 스킬 테스트 실행"""
    cmd = cmd_builder(skills_dir, project_dir, fixture)

    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=120,
            cwd=str(project_dir),
        )
    except subprocess.TimeoutExpired:
        return False, ["TIMEOUT (120s)"]
    except Exception as e:
        return False, [f"EXECUTION ERROR: {e}"]

    output = result.stdout + result.stderr

    # exit code 검증
    if expect_exit_code is not None and result.returncode != expect_exit_code:
        return False, ["expected exit %d, got %d" % (expect_exit_code, result.returncode)] + output.strip().split("\n")[-5:]
    if expect_exit_nonzero:
        if result.returncode == 0:
            return False, ["expected non-zero exit, got 0"]
    elif result.returncode != 0:
        # 일부 스킬은 stderr에 경고를 출력하지만 정상 종료할 수 있음
        last_lines = output.strip().split("\n")[-10:]
        return False, [f"exit code {result.returncode}"] + last_lines

    # 내용 검증
    errors = checker(output, fixture)
    if errors:
        return False, errors

    return True, []


def main():
    parser = argparse.ArgumentParser(description="BBTG 스킬 검증 테스트")
    parser.add_argument("--skills-dir", default=None,
                        help="스킬 디렉토리 경로 (기본: 자동 탐지)")
    parser.add_argument("--fixture", default=None,
                        help="특정 fixture만 실행 (예: springboot-mybatis)")
    parser.add_argument("--skill", default=None,
                        help="특정 스킬만 실행 (예: inspect-stack)")
    parser.add_argument("--output-md", default=None,
                        help="마크다운 결과 파일 경로 (GitHub Actions Job Summary용)")
    args = parser.parse_args()

    # 경로 설정
    samples_dir = Path(__file__).parent.resolve()
    repo_root = samples_dir.parent

    if args.skills_dir:
        skills_dir = Path(args.skills_dir).resolve()
    else:
        skills_dir = repo_root / "skills"

    if not skills_dir.exists():
        print(f"❌ 스킬 디렉토리 없음: {skills_dir}")
        sys.exit(1)

    # 테스트 대상 필터링
    fixtures = FIXTURES
    if args.fixture:
        if args.fixture not in fixtures:
            print(f"❌ 알 수 없는 fixture: {args.fixture}")
            print(f"   사용 가능: {', '.join(fixtures.keys())}")
            sys.exit(1)
        fixtures = {args.fixture: fixtures[args.fixture]}

    skill_tests = SKILL_TESTS
    if args.skill:
        case_ids = [c["id"] for fx in FIXTURES.values()
                    for key in ("pre_cases", "extra_cases") for c in fx.get(key, [])]
        skill_tests = [(n, b, c) for n, b, c in SKILL_TESTS if n == args.skill]
        if not skill_tests and not any(cid.startswith(args.skill) for cid in case_ids):
            print(f"❌ 알 수 없는 스킬: {args.skill}")
            print(f"   사용 가능: {', '.join(n for n, _, _ in SKILL_TESTS)}")
            sys.exit(1)

    # 실행
    total = 0
    passed = 0
    failed = 0
    xfailed = []          # 4d R-19: tests/expected_red.py 에 든 실패 케이스 — total·passed·failed 어디에도 세지 않는다
    results = []

    print("=" * 70)
    print("  BBTG Skill Verification Tests")
    print("=" * 70)

    for fixture_name, fixture in fixtures.items():
        project_dir = samples_dir / fixture_name

        if not project_dir.exists():
            print(f"\n⚠️  fixture 디렉토리 없음: {project_dir}")
            continue
        if fixture.get("materialize"):        # 4d variants: 원본 대신 스크래치 (base 복사 + drop + fixture 덮기 + lib.txt → lib/)
            vv = _V[fixture["variant"]]
            try:
                project_dir = VP.materialize(vv, _v_tmp("bbtg-variant-") / vv.name, frozen=False)
                VP.fill_lib(project_dir, vv)
            except (OSError, RuntimeError, subprocess.SubprocessError, ValueError, KeyError) as exc:   # mvn 부재·dependency:copy 실패·lib.txt/variant.json 형식 — 스위트를 멈추지 않는다
                reason = "variant scratch setup failed (materialize/fill_lib): %s: %s" % (type(exc).__name__, exc)
                print(f"\n📁 {fixture_name} ({fixture['framework']} + {fixture['orm']} + {fixture['build_system']})")
                print("-" * 60)
                for case in fixture.get("pre_cases", []) + fixture.get("extra_cases", []):   # SKIP 이 아니라 실패로 센다 (XFAIL 도 아님)
                    if args.skill and not case["id"].startswith(args.skill):
                        continue
                    total += 1
                    failed += 1
                    print(f"  ❌ {case['id']}")
                    print(f"     {reason}")
                    results.append({"fixture": fixture_name, "skill": case["id"], "passed": False, "errors": [reason]})
                continue

        print(f"\n📁 {fixture_name} ({fixture['framework']} + {fixture['orm']} + {fixture['build_system']})")
        print("-" * 60)

        def run_cases(cases, fixture_name=fixture_name, fixture=fixture, project_dir=project_dir,
                      prerequisite=False):
            """fixture 의 pre_cases/extra_cases 실행 (id 접두사로 --skill 필터).
            prerequisite=True 이면 필터와 무관하게 실행하되, 불일치 케이스는 집계·출력에서 제외한다."""
            nonlocal total, passed, failed
            for case in cases:
                counted = not (args.skill and not case["id"].startswith(args.skill))
                if not counted and not prerequisite:
                    continue
                if not counted:
                    run_skill_test(
                        case["id"], case["cmd"], case["check"],
                        skills_dir, project_dir, fixture,
                        expect_exit_nonzero=case.get("expect_exit_nonzero", False),
                        expect_exit_code=case.get("expect_exit_code"),
                    )
                    continue
                ok, errors = run_skill_test(
                    case["id"], case["cmd"], case["check"],
                    skills_dir, project_dir, fixture,
                    expect_exit_nonzero=case.get("expect_exit_nonzero", False),
                    expect_exit_code=case.get("expect_exit_code"),
                )
                if RED.is_expected_red(case["id"]) and not ok:      # 기대 red (R-19) — 집계 밖
                    xfailed.append(case["id"])
                    print(f"  ⚠️ XFAIL {case['id']} (owner Task {RED.owner(case['id'])})")
                    for err in errors[:2]:
                        print(f"     {err}")
                    results.append({"fixture": fixture_name, "skill": case["id"], "passed": None, "errors": errors})
                    continue
                total += 1
                if RED.is_expected_red(case["id"]):                 # 기대 red 인데 통과 — 매니페스트에서 지워야 한다
                    ok, errors = False, ["unexpected pass — remove from tests/expected_red.py"]
                    failed += 1
                    print(f"  ❌ {case['id']}: unexpected pass — remove from tests/expected_red.py")
                elif ok:
                    passed += 1
                    print(f"  ✅ {case['id']}")
                else:
                    failed += 1
                    print(f"  ❌ {case['id']}")
                    for err in errors[:5]:
                        print(f"     {err}")
                results.append({
                    "fixture": fixture_name,
                    "skill": case["id"],
                    "passed": ok,
                    "errors": errors,
                })

        allow = fixture.get("skills")
        fixture["_project_dir"] = str(project_dir)   # 체커가 산출물을 읽을 수 있게

        if fixture.get("pre_cases"):
            shutil.rmtree(project_dir / ".bbtg" / "artifacts" / "batch-map", ignore_errors=True)
            for sub in fixture.get("subprojects", []):      # 4c java-cron-main: 하위 앱별 산출물
                shutil.rmtree(project_dir / sub / ".bbtg" / "artifacts" / "batch-map", ignore_errors=True)
            print("  ↺ batch-map 산출물 초기화 (Fast-path 상태 제거)")
        if fixture.get("pre_cases") and args.skill and not any(
                c["id"].startswith(args.skill) for c in fixture["pre_cases"]):
            print("  ↺ pre_cases 실행 (전제 산출물 생성, 집계 제외)")
        run_cases(fixture.get("pre_cases", []), prerequisite=True)   # 산출물 선행 생성 (inspect-batch → batch-map)

        for skill_name, cmd_builder, checker in skill_tests:
            if allow is not None and skill_name not in allow:
                continue
            total += 1
            ok, errors = run_skill_test(
                skill_name, cmd_builder, checker,
                skills_dir, project_dir, fixture,
            )

            if ok:
                passed += 1
                print(f"  ✅ {skill_name}")
            else:
                failed += 1
                print(f"  ❌ {skill_name}")
                for err in errors[:5]:
                    print(f"     {err}")

            results.append({
                "fixture": fixture_name,
                "skill": skill_name,
                "passed": ok,
                "errors": errors,
            })

        run_cases(fixture.get("extra_cases", []))

    # ─── check-test-code 별도 테스트 ───
    if not args.skill or args.skill == "check-test-code":
        print(f"\n📁 check-test-code (fixture 독립)")
        print("-" * 60)

        validate_skill = skills_dir / "check-test-code" / "cli.py"

        # 올바른 테스트 파일 → 통과해야 함
        total += 1
        valid_java = samples_dir / "validate-fixtures" / "valid-test" / "OrderBlackBoxTest.java"
        valid_sql = samples_dir / "validate-fixtures" / "valid-test" / "sql"
        cmd = [sys.executable, str(validate_skill),
               "--java-file", str(valid_java),
               "--sql-dir", str(valid_sql),
               "--internal-package", "com.example.order"]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            if r.returncode == 0:
                passed += 1
                print(f"  ✅ check-test-code (valid → PASS)")
            else:
                failed += 1
                print(f"  ❌ check-test-code (valid → expected PASS, got FAIL)")
                print(f"     {r.stdout[:200]}")
        except Exception as e:
            failed += 1
            print(f"  ❌ check-test-code (valid): {e}")
        results.append({"fixture": "validate-fixtures", "skill": "check-test-code (valid)", "passed": r.returncode == 0, "errors": []})

        # 위반 테스트 파일 → 실패해야 함 + 구체적 위반 항목 검증
        total += 1
        invalid_java = samples_dir / "validate-fixtures" / "invalid-test" / "BadBlackBoxTest.java"
        cmd = [sys.executable, str(validate_skill),
               "--java-file", str(invalid_java),
               "--internal-package", "com.example.order"]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            if r.returncode != 0:
                # 구체적 위반 항목 검증
                expected_violations = ["@Mock", "@SpringBootTest", "@Autowired", "내부 클래스 import"]
                missing = [v for v in expected_violations if v not in r.stdout]
                if missing:
                    failed += 1
                    print(f"  ❌ check-test-code (invalid → FAIL but missing violations: {missing})")
                    ok = False
                else:
                    passed += 1
                    print(f"  ✅ check-test-code (invalid → FAIL as expected, 5 violations)")
                    ok = True
            else:
                failed += 1
                print(f"  ❌ check-test-code (invalid → expected FAIL, got PASS)")
                ok = False
        except Exception as e:
            failed += 1
            print(f"  ❌ check-test-code (invalid): {e}")
            ok = False
        results.append({"fixture": "validate-fixtures", "skill": "check-test-code (invalid)", "passed": ok, "errors": []})

        # 배치 프로파일: valid → PASS
        total += 1
        bv = samples_dir / "validate-fixtures" / "batch-valid"
        r = subprocess.run([sys.executable, str(validate_skill), "--profile", "batch", "--batch-map", str(bv / "batch-map.json"),
                            "--java-file", str(bv / "SettlementJobBatchBlackBoxTest.java"), "--wiremock-dir", str(bv / "wiremock"),
                            "--sql-dir", str(bv / "sql"), "--internal-package", "com.example.settle"], capture_output=True, text=True, timeout=30)
        ok = r.returncode == 0
        passed += ok; failed += (not ok)
        print(f"  {'✅' if ok else '❌'} check-test-code(batch-valid)")
        results.append({"fixture": "validate-fixtures", "skill": "check-test-code(batch-valid)", "passed": ok, "errors": [] if ok else [r.stdout[-500:]]})
        # 배치 프로파일: invalid → FAIL + BB1~BB5 각 ≥1 + BB6/BB7 경고
        total += 1
        bi = samples_dir / "validate-fixtures" / "batch-invalid"
        r = subprocess.run([sys.executable, str(validate_skill), "--profile", "batch", "--batch-map", str(bi / "batch-map.json"),
                            "--java-file", str(bi / "BadBatchBlackBoxTest.java"), "--wiremock-dir", str(bi / "wiremock"),
                            "--internal-package", "com.example.settle"], capture_output=True, text=True, timeout=30)
        data = _extract_json(r.stdout) or {}
        vio = " ".join(data.get("violations", [])); warn = " ".join(data.get("warnings", []))
        errs = [f"[{k}] missing" for k in ("BB1", "BB2", "BB3", "BB4", "BB5") if f"[{k}]" not in vio] + [f"[{k}] warning missing" for k in ("BB6", "BB7") if f"[{k}]" not in warn]
        ok = r.returncode != 0 and not errs
        passed += ok; failed += (not ok)
        print(f"  {'✅' if ok else '❌'} check-test-code(batch-invalid)")
        for e in errs[:5]: print(f"     {e}")
        results.append({"fixture": "validate-fixtures", "skill": "check-test-code(batch-invalid)", "passed": ok, "errors": errs})

    # 요약
    print("\n" + "=" * 70)
    print(f"  Results: {passed}/{total} passed, {len(xfailed)} xfail")
    if failed:
        print(f"  ❌ {failed} failed")
    if xfailed:
        print("  " + RED.xfail_summary(xfailed))
    print("=" * 70)

    # 마크다운 출력 (GitHub Actions Job Summary)
    if args.output_md:
        md_lines = [
            "## BBTG Skill Verification Tests",
            "",
            f"**{passed}/{total}** passed, **{len(xfailed)}** xfail, **{failed}** failed",
            "",
            "| Fixture | Skill | Result |",
            "|---------|-------|--------|",
        ]
        for r in results:
            status = "⚠️ XFAIL" if r["passed"] is None else ("✅" if r["passed"] else "❌")
            err_text = f" — {r['errors'][0]}" if r["errors"] else ""
            md_lines.append(f"| {r['fixture']} | {r['skill']} | {status}{err_text} |")

        md_content = "\n".join(md_lines) + "\n"
        with open(args.output_md, "w") as f:
            f.write(md_content)

    sys.exit(0 if failed == 0 else 1)


if __name__ == "__main__":
    main()
