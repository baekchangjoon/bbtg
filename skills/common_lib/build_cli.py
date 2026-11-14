# -*- coding: utf-8 -*-
"""공통 빌드 인자 (4d spec §10.1, R-12, P-4·P-11).

네 실행기(run-batch-job·run-scheduled-job·run-listener-tests·run-dbjob-tests)·prepare-test-env·inspect-batch 와
배치 생성 단계의 공용 도구(--layout 만)가 이 정의 하나를 쓴다. 플래그 → BuildOptions 필드 표의 정본은
`build_adapters.base.FLAG_TO_FIELD` 이고 여기서는 argparse 정의(타입·반복·선택지)만 둔다.

import 방향(P-6): build_adapters.base·source_layout 만 module top 에서 import 한다.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Optional

from common_lib import source_layout
from common_lib.build_adapters.base import FLAG_TO_FIELD, BuildOptions

BUILD_IDS = ("maven", "gradle", "ant", "eclipse")
LAYOUT_FLAG = "--layout"
_RUNTIME_JSON = Path(".bbtg") / "artifacts" / "test-env" / "runtime.json"     # runtime_adapters.base.RUNTIME_JSON 과 같은 위치 (P-6: 그 모듈을 import 하지 않는다)


def _key_value(text: str) -> tuple:
    """`K=V` → (K, V). V 안의 `=` 는 그대로 둔다. K 가 비면 argparse 오류."""
    key, sep, value = str(text).partition("=")
    if not sep or not key.strip():
        raise argparse.ArgumentTypeError("expected K=V, got %r" % (text,))
    return key.strip(), value


# (플래그, argparse 키워드) — 순서는 --help 표시 순서. dest 는 FLAG_TO_FIELD 값(BuildOptions 필드 이름)이다.
_SPECS = (
    ("--build", dict(choices=BUILD_IDS, help="빌드 도구 강제 지정 (기본: 자동 판정 — gradle → maven → ant → eclipse)")),
    ("--module", dict(metavar="PATH", help="멀티 모듈에서 대상 모듈 (프로젝트 루트 기준 상대 경로)")),
    ("--maven-profile", dict(action="append", metavar="ID", help="Maven 프로필 (반복)")),
    ("--ant-file", dict(metavar="FILE", help="Ant 빌드 파일 (루트 기준 상대 또는 절대)")),
    ("--ant-target", dict(metavar="TARGET", help="Ant 패키징 target")),
    ("--ant-property", dict(action="append", type=_key_value, metavar="K=V", help="Ant 속성 (반복)")),
    ("--eclipse-workspace", dict(metavar="DIR", help="Eclipse 워크스페이스 (다른 프로젝트 참조 해석)")),
    ("--eclipse-var", dict(action="append", type=_key_value, metavar="NAME=DIR", help="Eclipse classpath 변수 (반복)")),
    ("--eclipse-userlib", dict(action="append", type=_key_value, metavar="NAME=DIR", help="Eclipse 사용자 라이브러리 디렉터리 (반복)")),
    ("--test-root", dict(metavar="DIR", help="생성 테스트 소스 루트 (모듈 기준 상대)")),
    ("--test-lib-dir", dict(metavar="DIR", help="테스트 의존 jar 디렉터리 (Ant·Eclipse)")),
    ("--java-release", dict(type=int, metavar="N", help="대상 Java release 강제 지정 (근거 user_flag)")),
    ("--boot-major", dict(type=int, choices=(2, 3), help="Spring Boot 메이저 강제 지정 (근거 user_flag)")),
    ("--build-java-home", dict(metavar="DIR", help="SUT 빌드 JDK (기본: BBTG_BUILD_JAVA_HOME, 없으면 호스트 JDK)")),
    ("--tool-java-home", dict(metavar="DIR", help="bbtg 도구 JDK (기본: BBTG_TOOL_JAVA_HOME, 없으면 호스트 JDK)")),
)
BUILD_FLAGS = tuple(flag for flag, _ in _SPECS)
assert set(BUILD_FLAGS) == set(FLAG_TO_FIELD), "build_cli 플래그와 FLAG_TO_FIELD 가 어긋남"

_PAIR_FIELDS = ("ant_properties",)                       # 순서 보존 (K, V) 쌍 튜플 — Ant -D 순서
_DICT_FIELDS = ("eclipse_vars", "eclipse_userlibs")
_TUPLE_FIELDS = ("maven_profiles",)


def add_layout_arg(parser) -> None:
    """`--layout <runtime.json>` 하나만 (배치 생성 단계 공용 도구용, R-12)."""
    parser.add_argument(LAYOUT_FLAG, metavar="RUNTIME_JSON", default=None,
                        help="모듈·소스 루트를 읽을 runtime.json (기본: <root>/.bbtg/artifacts/test-env/runtime.json 이 있으면 그것)")


def add_build_args(parser) -> None:
    """spec §10.1 공통 플래그 + --layout. 실행기 고유 플래그(--skip-package 등)는 각 실행기가 둔다."""
    group = parser.add_argument_group("build (4d)")
    for flag, kwargs in _SPECS:
        group.add_argument(flag, dest=FLAG_TO_FIELD[flag], default=None, **kwargs)
    add_layout_arg(group)


def build_options(args) -> BuildOptions:
    """argparse 결과 → BuildOptions. 없는 속성(add_build_args 를 쓰지 않은 파서)은 기본값."""
    values = {}
    for field in FLAG_TO_FIELD.values():
        value = getattr(args, field, None)
        if value is None:
            continue
        if field in _PAIR_FIELDS:
            value = tuple((str(k), str(v)) for k, v in value)
        elif field in _DICT_FIELDS:
            value = {str(k): str(v) for k, v in value}
        elif field in _TUPLE_FIELDS:
            value = tuple(value)
        values[field] = value
    return BuildOptions(**values)


def layout_from_args(root, args) -> Optional[source_layout.Layout]:
    """R-12: `--layout` 이 있으면 그 파일, 없으면 `<root>/.bbtg/artifacts/test-env/runtime.json`(있을 때만)의 `modules` → Layout.
    파일의 `module`(또는 `--module`, 경로 정규화)이 있으면 그 모듈만 남기고, 레이아웃에 없으면 ValueError(모듈 경로 목록). `modules` 가 없으면 None(호출자 기본값 — 지금 동작).
    `--layout` 으로 준 파일이 없거나 JSON 이 아니면 ValueError(명시 입력은 조용히 무시하지 않는다)."""
    root = Path(root)
    explicit = getattr(args, "layout", None)
    path = Path(explicit) if explicit else root / _RUNTIME_JSON
    if not path.is_file():
        if explicit:
            raise ValueError("--layout file not found: %s" % explicit)
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        if explicit:
            raise ValueError("--layout file unreadable: %s (%s)" % (explicit, exc))
        return None
    layout = source_layout.from_runtime_json(data, root)
    if layout is None:
        return None
    wanted = getattr(args, "module", None) or data.get("module")
    if wanted:
        path = source_layout._norm_rel(str(wanted))           # `./batch-app/` → `batch-app`
        try:
            chosen = layout.module(path)
        except KeyError:
            raise ValueError("--module %s is not in the layout (modules: %s)" % (wanted, ", ".join(m.path for m in layout.modules)))
        return source_layout.Layout(build=layout.build, root=layout.root, modules=(chosen,), warnings=layout.warnings)
    return layout
