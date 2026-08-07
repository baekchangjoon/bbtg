#!/usr/bin/env python3
"""
JMeter Load Test Script Generator for AWS Distributed Load Testing (DLT)

Usage:
    python build_jmeter_plan.py                        # Interactive mode
    python build_jmeter_plan.py --config config.json   # Config file mode
    python build_jmeter_plan.py --output ./my-tests    # Custom output directory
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
        print("  ※ 필수 항목입니다.")


def ask_yn(prompt: str, default: bool = False) -> bool:
    suffix = " (y/n) [기본값: {}]: ".format("y" if default else "n")
    val = input(prompt + suffix).strip().lower()
    if not val:
        return default
    return val.startswith("y")


def parse_headers(raw: str) -> dict:
    headers = {}
    for line in raw.splitlines():
        line = line.strip()
        if ":" in line:
            k, _, v = line.partition(":")
            headers[k.strip()] = v.strip()
    return headers


def parse_query_params(raw: str) -> dict:
    params = {}
    raw = raw.replace("&", "\n")
    for line in raw.splitlines():
        line = line.strip()
        if "=" in line:
            k, _, v = line.partition("=")
            params[k.strip()] = v.strip()
    return params


def collect_basic_info() -> dict:
    print("\n" + "=" * 60)
    print("[Step 1] 기본 테스트 설정 (필수)")
    print("=" * 60)

    config = {}
    config["test_name"] = ask("테스트 이름 (예: user-login-flow)")
    config["base_url"] = ask("Base URL (예: https://api.example.com)")

    # Parse base URL into protocol + host + port
    import urllib.parse
    parsed = urllib.parse.urlparse(config["base_url"])
    config["protocol"] = parsed.scheme or "https"
    config["host"] = parsed.hostname or ""
    config["port"] = str(parsed.port) if parsed.port else ("443" if parsed.scheme == "https" else "80")

    print("\n공통 Request Headers 입력 (없으면 Enter):")
    lines = []
    while True:
        line = input("  Header> ").strip()
        if not line:
            break
        lines.append(line)
    config["common_headers"] = parse_headers("\n".join(lines)) if lines else {}

    qp_raw = input("\n공통 Query Parameters (없으면 Enter): ").strip()
    config["common_query_params"] = parse_query_params(qp_raw) if qp_raw and qp_raw.lower() != "없음" else {}

    body_raw = input("\n기본 Request Body JSON (없으면 Enter): ").strip()
    if body_raw and body_raw.lower() not in ("없음", "none", ""):
        try:
            config["default_body"] = json.dumps(json.loads(body_raw))
        except json.JSONDecodeError:
            config["default_body"] = body_raw
    else:
        config["default_body"] = None

    print("\n부하 설정 (Enter = 기본값 사용)")
    config["num_threads"] = int(ask("스레드(사용자) 수", default=100))
    config["ramp_time"] = int(ask("Ramp-up 시간 (초)", default=30))
    config["loop_count"] = int(ask("Loop count (-1 = 무한)", default=-1))
    config["duration"] = int(ask("테스트 지속 시간 (초)", default=300))
    config["p95_threshold"] = int(ask("P95 응답시간 임계값 (ms)", default=2000))

    return config


def collect_auth_info() -> dict:
    print("\n" + "=" * 60)
    print("[Step 2] 인증/보안 설정 (선택)")
    print("=" * 60)
    print("  1) 없음  2) JWT  3) API Key  4) Basic Auth  5) OAuth2")

    choice = ask("인증 방식 (1-5)", default="1")
    auth_map = {"1": "none", "2": "jwt", "3": "api_key", "4": "basic", "5": "oauth2"}
    auth_type = auth_map.get(choice, "none")
    cfg = {"auth_type": auth_type}

    if auth_type == "jwt":
        cfg["auth_endpoint"] = ask("로그인 엔드포인트 (예: /api/auth/login)")
        cfg["token_path"] = ask("응답에서 토큰 JSON 경로 (예: $.token, $.data.token)", default="$.token")
        cfg["token_prefix"] = ask("토큰 접두사", default="Bearer")
    elif auth_type == "api_key":
        cfg["api_key_header"] = ask("API 키 헤더명", default="X-API-Key")
    elif auth_type == "oauth2":
        cfg["token_url"] = ask("Token URL")
        cfg["client_id_env"] = ask("Client ID 환경변수명", default="OAUTH_CLIENT_ID")
        cfg["client_secret_env"] = ask("Client Secret 환경변수명", default="OAUTH_CLIENT_SECRET")

    return cfg


def collect_business_flow() -> list:
    print("\n" + "=" * 60)
    print("[Step 3] 비즈니스 플로우 (선택 — Enter로 건너뜀)")
    print("=" * 60)

    steps = []
    idx = 1
    while True:
        print(f"\n  --- 단계 {idx} ---")
        name = input("  단계 이름 ('done'/Enter로 완료): ").strip()
        if not name or name.lower() == "done":
            break

        step: dict = {"name": name}
        methods = ["GET", "POST", "PUT", "PATCH", "DELETE"]
        method = ask("  HTTP 메서드", default="GET").upper()
        while method not in methods:
            method = ask("  HTTP 메서드", default="GET").upper()
        step["method"] = method
        step["endpoint"] = ask("  엔드포인트 경로")
        step["expected_status"] = str(int(ask("  기대 상태코드", default=200)))

        if method in ("POST", "PUT", "PATCH"):
            body_raw = input("  Request Body JSON (없으면 Enter): ").strip()
            if body_raw and body_raw.lower() not in ("없음", "none"):
                try:
                    step["body"] = json.dumps(json.loads(body_raw))
                except json.JSONDecodeError:
                    step["body"] = body_raw

        step["think_time_ms"] = int(float(ask("  Think time (밀리초)", default=1000)))

        extract_var = input("  응답값 추출 변수명 (없으면 Enter): ").strip()
        if extract_var:
            step["extract"] = {
                "var": extract_var,
                "path": ask(f"  JSON Path 식 (예: $.data.id)"),
            }

        steps.append(step)
        idx += 1

    return steps


def collect_test_data_info() -> dict:
    print("\n" + "=" * 60)
    print("[Step 4] 테스트 데이터 (선택)")
    print("=" * 60)

    if not ask_yn("외부 CSV 파일 사용?", default=False):
        return {"use_test_data": False}

    cfg = {"use_test_data": True}
    cfg["test_data_file"] = ask("CSV 파일명", default="test_data.csv")
    cfg["csv_columns"] = ask("CSV 컬럼 (쉼표 구분, 예: username,password)")
    cfg["csv_sharing"] = ask("공유 방식 (all threads/each thread)", default="all threads")
    return cfg


def collect_cleanup_info() -> dict:
    print("\n" + "=" * 60)
    print("[Step 5] Teardown / 후처리 (선택)")
    print("=" * 60)

    if not ask_yn("테스트 종료 후 정리 작업 필요?", default=False):
        return {"cleanup_enabled": False}

    cfg = {"cleanup_enabled": True}
    cfg["cleanup_description"] = ask("정리 작업 설명")

    cleanup_steps = []
    idx = 1
    while True:
        print(f"\n  --- 정리 단계 {idx} ---")
        name = input("  단계 이름 ('done'/Enter로 완료): ").strip()
        if not name or name.lower() == "done":
            break
        step: dict = {"name": name}
        step["method"] = ask("  HTTP 메서드", default="DELETE").upper()
        step["endpoint"] = ask("  엔드포인트 경로")
        body_raw = input("  Request Body JSON (없으면 Enter): ").strip()
        if body_raw and body_raw.lower() not in ("없음", "none"):
            try:
                step["body"] = json.dumps(json.loads(body_raw))
            except json.JSONDecodeError:
                step["body"] = body_raw
        cleanup_steps.append(step)
        idx += 1

    cfg["cleanup_steps"] = cleanup_steps
    return cfg


def generate_script(config: dict) -> str:
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATE_DIR)),
        trim_blocks=True,
        lstrip_blocks=True,
        autoescape=False,
    )
    template = env.get_template("test_plan.jmx.j2")
    return template.render(**config)


def create_package(config: dict, script_content: str, output_dir: Path) -> tuple[Path, Path]:
    test_name = config["test_name"]
    test_dir = output_dir / test_name
    test_dir.mkdir(parents=True, exist_ok=True)

    script_path = test_dir / f"{test_name}.jmx"
    script_path.write_text(script_content, encoding="utf-8")
    print(f"\n  ✓ 스크립트 생성: {script_path}")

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
            print(f"  ✓ 샘플 CSV 생성: {csv_path}")

    zip_path = output_dir / f"{test_name}_jmeter.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for fp in test_dir.rglob("*"):
            if fp.is_file():
                zf.write(fp, fp.relative_to(test_dir))
    print(f"  ✓ 패키지 생성: {zip_path}")

    return zip_path, script_path


def validate_with_taurus(script_path: Path) -> bool:
    print("\n" + "=" * 60)
    print("[Taurus 검증]")
    print("=" * 60)

    if not shutil.which("bzt"):
        print("  ※ Taurus(bzt) 미설치 — 검증 건너뜀 (pip install bzt)")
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
            timeout=180,
        )
        if result.returncode == 0:
            print("  ✓ Taurus 검증 통과!")
            return True
        else:
            print("  ✗ Taurus 검증 실패:")
            print((result.stderr or result.stdout)[-2000:])
            return False
    except Exception as exc:
        print(f"  ✗ Taurus 오류: {exc}")
        return False


def main():
    parser = argparse.ArgumentParser(description="JMeter Load Test Script Generator for AWS DLT")
    parser.add_argument("--config", "-c", help="JSON 설정 파일 경로")
    parser.add_argument("--output", "-o", default="./output", help="출력 디렉토리")
    args = parser.parse_args()

    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)

    print("=" * 60)
    print("  JMeter Load Test Script Generator for AWS DLT")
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
                "expected_status": "200",
                "think_time_ms": 1000,
            }
        ]
        config.update(collect_test_data_info())
        config.update(collect_cleanup_info())
        config["generated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        config_path = output_dir / f"{config['test_name']}_config.json"
        config_path.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n  ✓ 설정 저장: {config_path}")

    if "generated_at" not in config:
        config["generated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # Ensure protocol/host/port are derived if loaded from config
    if "host" not in config or not config["host"]:
        import urllib.parse
        parsed = urllib.parse.urlparse(config["base_url"])
        config.setdefault("protocol", parsed.scheme or "https")
        config.setdefault("host", parsed.hostname or "")
        config.setdefault("port", str(parsed.port) if parsed.port else ("443" if parsed.scheme == "https" else "80"))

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
    print("    2. Create Test → Script → JMeter")
    print(f"    3. 파일 업로드: {zip_path}")


if __name__ == "__main__":
    main()
