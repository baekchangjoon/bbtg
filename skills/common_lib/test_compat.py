"""테스트 의존 버전 단일 출처 (4d Task 13, REQ-602b).

정수 Java release 행(ROWS)과 junit_runner 용 단독 jar 좌표를 제공한다.
import 대상은 db_drivers·java_level 뿐이다 (inspect-stack 역의존 없음, R-8).
"""
from __future__ import annotations

import hashlib
from typing import Optional

from common_lib import db_drivers
from common_lib.java_level import JavaLevelError, MIN_TARGET_RELEASE

CONSOLE_STANDALONE = "org.junit.platform:junit-platform-console-standalone:1.10.2"

_ROW_17 = {
    "junit": "5.10.2",
    "rest_assured": "5.4.0",
    "wiremock": {"group": "org.wiremock", "artifact": "wiremock-standalone", "version": "3.5.4"},
    "logback": "1.2.13",
    "surefire": "3.2.5",
}
_ROW_11 = {
    "junit": "5.10.2",
    "rest_assured": "5.4.0",
    "wiremock": {"group": "com.github.tomakehurst", "artifact": "wiremock-jre8-standalone", "version": "2.35.2"},
    "logback": "1.2.13",
    "surefire": "3.2.5",
}

ROWS = {8: _ROW_11, 11: _ROW_11, 17: _ROW_17, 21: _ROW_17}
COMPAT_MATRIX = {"17+": _ROW_17, "11": _ROW_11}

_JUNIT = "5.10.2"
_PLATFORM = "1.10.2"
_BASE_COORDINATES = (
    CONSOLE_STANDALONE,
    "org.junit.jupiter:junit-jupiter-api:" + _JUNIT,
    "org.junit.jupiter:junit-jupiter-engine:" + _JUNIT,
    "org.junit.jupiter:junit-jupiter-params:" + _JUNIT,
    "org.junit.platform:junit-platform-commons:" + _PLATFORM,
    "org.junit.platform:junit-platform-engine:" + _PLATFORM,
    "org.junit.platform:junit-platform-launcher:" + _PLATFORM,
    "org.opentest4j:opentest4j:1.3.0",
    "org.apiguardian:apiguardian-api:1.1.2",
)


def row(java_release: Optional[int]) -> dict:
    """None → ROWS[17](호출자가 경고); <8 → JavaLevelError; 8~10→8; 11~16→11; 17~20→17; >=21→21."""
    if java_release is None:
        return ROWS[17]
    if java_release < MIN_TARGET_RELEASE:
        raise JavaLevelError("java_level_unsupported: %d" % java_release)
    if java_release < 11:
        return ROWS[8]
    if java_release < 17:
        return ROWS[11]
    if java_release < 21:
        return ROWS[17]
    return ROWS[21]


def test_lib_coordinates(java_release: int, dialect: str = "mysql") -> list:
    """junit_runner 용 g:a:v 목록(정렬·중복 없음). rest-assured 없음, 전부 전이 의존 없이 단독 jar 로 쓸 수 있다."""
    wiremock = row(java_release)["wiremock"]
    coordinates = set(_BASE_COORDINATES)
    coordinates.add("%s:%s:%s" % (wiremock["group"], wiremock["artifact"], wiremock["version"]))
    coordinates.add(db_drivers.coordinate(dialect))
    return sorted(coordinates)


def coordinates_key(coords: list) -> str:
    return hashlib.sha256("\n".join(sorted(coords)).encode("utf-8")).hexdigest()
