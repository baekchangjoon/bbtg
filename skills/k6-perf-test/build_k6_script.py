#!/usr/bin/env python3
"""
K6 Load Test Script Generator for AWS Distributed Load Testing (DLT)

Usage:
    python build_k6_script.py                              # Interactive mode
    python build_k6_script.py --config config.json         # Config file mode
    python build_k6_script.py --output ./my-tests          # Custom output directory
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

TEMPLATE_DIR = Path(__file__).parent / "templates"
DEFAULT_OUTPUT_DIR = Path("./output")


# ---------------------------------------------------------------------------
# Input helpers
# ---------------------------------------------------------------------------

def ask(prompt: str, default=None, required: bool = True) -> str:
    display = prompt
    if default is not None:
        display += f" [기본값: {default}]"
    display += ": "
    while True:
        val = input(display).strip()
        if val:
            return val
        if default is not None:
            return str(default)
        if not required:
            return ""
        print("  ※ 필수 항목입니다. 값을 입력해주세요.")


def ask_yn(prompt: str, default: bool = False) -> bool:
    suffix = " (y/n) [기본값: {}]: ".format("y" if default else "n")
    val = input(prompt + suffix).strip().lower()
    if not val:
        return default
    return val.startswith("y")


def parse_headers(raw: str) -> dict:
    """Parse 'Key: Value\nKey2: Value2' into dict."""
    headers = {}
    for line in raw.splitlines():
        line = line.strip()
        if ":" in line:
            k, _, v = line.partition(":")
            headers[k.strip()] = v.strip()
    return headers


def parse_query_params(raw: str) -> dict:
    """Parse 'key=value&key2=value2' or 'key=value\nkey2=value2' into dict."""
    params = {}
    raw = raw.replace("&", "\n")
    for line in raw.splitlines():
        line = line.strip()
        if "=" in line:
            k, _, v = line.partition("=")
            params[k.strip()] = v.strip()
    return params


# ---------------------------------------------------------------------------
# Information collectors
# ---------------------------------------------------------------------------

def collect_basic_info() -> dict:
    print("\n" + "=" * 60)
    print("[Step 1] 기본 테스트 설정 (필수)")
    print("=" * 60)

    config = {}
    config["test_name"] = ask("테스트 이름 (예: user-login-flow)")
    config["base_url"] = ask("Base URL (예: https://api.example.com)")

    print("\n공통 Request Headers를 입력하세요.")
    print("  형식: 'Key: Value' (여러 줄 입력 후 빈 줄로 완료, 없으면 Enter)")
    lines = []
    while True:
        line = input("  Header> ").strip()
        if not line:
            break
        lines.append(line)
    config["common_headers"] = parse_headers("\n".join(lines)) if lines else {}

    print("\n공통 Query Parameters를 입력하세요.")
    print("  형식: 'key=value' (여러 줄 또는 &구분, 없으면 Enter)")
    qp_raw = input("  QueryParams> ").strip()
    config["common_query_params"] = parse_query_params(qp_raw) if qp_raw and qp_raw.lower() != "없음" else {}

    print("\n기본 Request Body 구조를 JSON으로 입력하세요. (없으면 Enter)")
    body_raw = input("  Body JSON> ").strip()
    if body_raw and body_raw.lower() not in ("없음", "none", ""):
        try:
            config["default_body"] = json.loads(body_raw)
        except json.JSONDecodeError:
            print("  ※ JSON 파싱 실패. 문자열로 저장합니다.")
            config["default_body"] = body_raw
    else:
        config["default_body"] = None

    print("\n부하 설정 (Enter 입력 시 기본값 사용)")
    config["peak_users"] = int(ask("최대 가상 사용자 수", default=100))
    config["ramp_up"] = ask("Ramp-up 시간 (예: 30s, 1m)", default="30s")
    config["steady_state"] = ask("Steady state 시간 (예: 5m)", default="5m")
    config["ramp_down"] = ask("Ramp-down 시간", default="30s")
    config["p95_threshold"] = int(ask("P95 응답시간 임계값 (ms)", default=2000))
    config["error_rate_threshold"] = float(ask("허용 오류율 (0~1)", default=0.01))

    return config


def collect_auth_info() -> dict:
    print("\n" + "=" * 60)
    print("[Step 2] 인증/보안 설정 (선택 — 없으면 Enter)")
    print("=" * 60)
    print("  1) 없음 (Anonymous)")
    print("  2) JWT / Bearer Token")
    print("  3) API Key")
    print("  4) Basic Authentication")
    print("  5) OAuth2 Client Credentials")

    choice = ask("인증 방식 선택 (1-5)", default="1")
    auth_map = {"1": "none", "2": "jwt", "3": "api_key", "4": "basic", "5": "oauth2"}
    auth_type = auth_map.get(choice, "none")

    cfg = {"auth_type": auth_type}

    if auth_type == "jwt":
        cfg["auth_endpoint"] = ask("로그인 엔드포인트 경로 (예: /api/auth/login)")
        cfg["token_path"] = ask("응답에서 토큰 JSON 경로 (예: data.token)", default="token")
        cfg["token_prefix"] = ask("토큰 접두사", default="Bearer")
    elif auth_type == "api_key":
        cfg["api_key_header"] = ask("API 키 헤더명 (예: X-API-Key)", default="X-API-Key")
    elif auth_type == "oauth2":
        cfg["token_url"] = ask("Token URL")
        cfg["client_id_env"] = ask("Client ID 환경변수명", default="OAUTH_CLIENT_ID")
        cfg["client_secret_env"] = ask("Client Secret 환경변수명", default="OAUTH_CLIENT_SECRET")

    return cfg


def collect_business_flow() -> list:
    print("\n" + "=" * 60)
    print("[Step 3] 비즈니스 플로우 (선택 — 없으면 Enter로 건너뜀)")
    print("=" * 60)
    print("API 호출 순서를 정의합니다. 완료 시 이름 입력란에서 Enter 또는 'done'.")

    steps = []
    idx = 1
    while True:
        print(f"\n  --- 단계 {idx} ---")
        name = input(f"  단계 이름 ('done' 또는 Enter로 완료): ").strip()
        if not name or name.lower() == "done":
            break

        step: dict = {"name": name}
        methods = ["GET", "POST", "PUT", "PATCH", "DELETE"]
        method = ask(f"  HTTP 메서드 ({chr(47).join(methods)})", default="GET").upper()
        while method not in methods:
            method = ask(f"  HTTP 메서드 ({chr(47).join(methods)})", default="GET").upper()
        step["method"] = method
        step["endpoint"] = ask("  엔드포인트 경로 (예: /api/users)")
        step["expected_status"] = int(ask("  기대 상태코드", default=200))

        if method in ("POST", "PUT", "PATCH"):
            body_raw = input("  Request Body JSON (없으면 Enter): ").strip()
            if body_raw and body_raw.lower() not in ("없음", "none"):
                try:
                    step["body"] = json.loads(body_raw)
                except json.JSONDecodeError:
                    step["body"] = body_raw

        step["think_time"] = float(ask("  Think time (초)", default=1))

        extract_var = input("  응답값 추출 변수명 (없으면 Enter): ").strip()
        if extract_var:
            step["extract"] = {
                "var": extract_var,
                "path": ask(f"  추출 JSON 경로 (예: data.id)"),
            }

        steps.append(step)
        idx += 1

    return steps


def collect_test_data_info() -> dict:
    print("\n" + "=" * 60)
    print("[Step 4] 테스트 데이터 (선택 — 없으면 Enter)")
    print("=" * 60)

    if not ask_yn("외부 CSV 파일로 테스트 데이터를 제공하시겠습니까?", default=False):
        return {"use_test_data": False}

    cfg = {"use_test_data": True}
    cfg["test_data_file"] = ask("CSV 파일명 (예: users.csv)", default="test_data.csv")
    cfg["csv_columns"] = ask("CSV 컬럼 목록 (쉼표 구분, 예: username,password,userId)")
    cfg["select_mode"] = ask("데이터 선택 방식 (sequential/random)", default="sequential")
    return cfg


def collect_cleanup_info() -> dict:
    print("\n" + "=" * 60)
    print("[Step 5] 테스트 종료 후 처리 Teardown (선택 — 없으면 Enter)")
    print("=" * 60)

    if not ask_yn("테스트 종료 후 데이터 정리/DB 원복이 필요한가요?", default=False):
        return {"cleanup_enabled": False}

    cfg = {"cleanup_enabled": True}
    cfg["cleanup_description"] = ask("정리 작업 설명 (예: 테스트 주문 삭제)")

    cleanup_steps = []
    idx = 1
    while True:
        print(f"\n  --- 정리 단계 {idx} ---")
        name = input("  단계 이름 ('done' 또는 Enter로 완료): ").strip()
        if not name or name.lower() == "done":
            break

        step: dict = {"name": name}
        step["method"] = ask("  HTTP 메서드", default="DELETE").upper()
        step["endpoint"] = ask("  엔드포인트 경로")
        body_raw = input("  Request Body JSON (없으면 Enter): ").strip()
        if body_raw and body_raw.lower() not in ("없음", "none"):
            try:
                step["body"] = json.loads(body_raw)
            except json.JSONDecodeError:
                step["body"] = body_raw
        cleanup_steps.append(step)
        idx += 1

    cfg["cleanup_steps"] = cleanup_steps
    return cfg


# ---------------------------------------------------------------------------
# Script generation
# ---------------------------------------------------------------------------

def generate_script(config: dict) -> str:
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATE_DIR)),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    template = env.get_template("k6_script.js.j2")
    return template.render(**config)


def create_package(config: dict, script_content: str, output_dir: Path) -> tuple[Path, Path]:
    test_name = config["test_name"]
    test_dir = output_dir / test_name
    test_dir.mkdir(parents=True, exist_ok=True)

    # Write main script
    script_path = test_dir / f"{test_name}.js"
    script_path.write_text(script_content, encoding="utf-8")
    print(f"\n  v 스크립트 생성: {script_path}")

    # Create data directory and sample CSV
    if config.get("use_test_data") and config.get("test_data_file"):
        data_dir = test_dir / "data"
        data_dir.mkdir(exist_ok=True)
        csv_path = data_dir / config["test_data_file"]
        if not csv_path.exists():
            columns = [c.strip() for c in config["csv_columns"].split(",")]
            lines = [",".join(columns)]
            for i in range(1, 4):
                lines.append(",".join([f"sample_{col}_{i}" for col in columns]))
            csv_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            print(f"  v 샘플 CSV 생성: {csv_path}")
            print("    ※ 실제 테스트 데이터로 교체 후 사용하세요.")

    # ZIP packaging
    zip_path = output_dir / f"{test_name}_k6.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for fp in test_dir.rglob("*"):
            if fp.is_file():
                zf.write(fp, fp.relative_to(test_dir))
    print(f"  v 패키지 생성: {zip_path}")

    return zip_path, script_path


def validate_with_taurus(script_path: Path) -> bool:
    print("\n" + "=" * 60)
    print("[Taurus 검증]")
    print("=" * 60)

    if not shutil.which("bzt"):
        print("  ※ Taurus(bzt)가 설치되지 않아 검증을 건너뜁니다.")
        print("     설치: pip install bzt")
        return False

    try:
        result = subprocess.run(
            [
                "bzt", str(script_path),
                "-o", "execution.concurrency=1",
                "-o", "execution.hold-for=10s",
            ],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if result.returncode == 0:
            print("  v Taurus 검증 통과!")
            return True
        else:
            print("  x Taurus 검증 실패:")
            print(result.stderr[-2000:] if result.stderr else result.stdout[-2000:])
            return False
    except subprocess.TimeoutExpired:
        print("  x Taurus 검증 타임아웃")
        return False
    except Exception as exc:
        print(f"  x Taurus 검증 오류: {exc}")
        return False


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="K6 Load Test Script Generator for AWS DLT"
    )
    parser.add_argument("--config", "-c", help="JSON 설정 파일 경로 (재사용 시)")
    parser.add_argument("--output", "-o", default="./output", help="출력 디렉토리")
    args = parser.parse_args()

    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)

    print("=" * 60)
    print("  K6 Load Test Script Generator for AWS DLT")
    print("=" * 60)

    if args.config:
        with open(args.config, encoding="utf-8") as f:
            config = json.load(f)
        print(f"  설정 파일 로드: {args.config}")
    else:
        config = {}
        config.update(collect_basic_info())
        config.update(collect_auth_info())
        flow = collect_business_flow()
        config["business_flow"] = flow if flow else [
            {
                "name": "API 호출",
                "method": "GET",
                "endpoint": "/",
                "expected_status": 200,
                "think_time": 1,
            }
        ]
        config.update(collect_test_data_info())
        config.update(collect_cleanup_info())
        config["generated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        # Save config for reuse
        config_path = output_dir / f"{config['test_name']}_config.json"
        config_path.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n  v 설정 저장: {config_path}")

    if "generated_at" not in config:
        config["generated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    print("\n  스크립트 생성 중...")
    script_content = generate_script(config)

    zip_path, script_path = create_package(config, script_content, output_dir)

    validate_with_taurus(script_path)

    print("\n" + "=" * 60)
    print("  완료 요약")
    print("=" * 60)
    print(f"  테스트명  : {config['test_name']}")
    print(f"  스크립트  : {script_path}")
    print(f"  패키지    : {zip_path}")
    print("\n  AWS DLT 업로드:")
    print("    1. AWS Console → DLT 솔루션")
    print("    2. Create Test → Script → K6")
    print(f"    3. 파일 업로드: {zip_path}")


if __name__ == "__main__":
    main()
