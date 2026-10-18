#!/usr/bin/env python3
"""generate-listener-tests selftest 의존 jar 해석기.

~/.m2 에서 정확한 좌표(Spring Boot 3.2.5 BOM 버전: spring-kafka 3.1.4, spring-rabbit/spring-amqp 3.1.4,
spring-framework 6.1.6, kafka-clients 3.6.2, amqp-client 5.19.0 …)의 jar 를 찾고, 없으면
`mvn -q dependency:get -Dartifact=g:a:v` 로 받는다. 그래도 없으면 (None, 사유)를 돌려준다(selftest 가 SKIP 표시).

사용: python3 fetch_deps.py probes kafka   → classpath 출력
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

SPRING_FRAMEWORK = "6.1.6"
GROUPS = {
    # 지원 클래스 10종 컴파일·실행 (WireMockStubs 가 JUnit Assertions 를 쓴다)
    "probes": [
        "org.apache.kafka:kafka-clients:3.6.2",
        "com.rabbitmq:amqp-client:5.19.0",
        "com.mysql:mysql-connector-j:8.3.0",
        "org.junit.jupiter:junit-jupiter-api:5.10.2",
        "org.opentest4j:opentest4j:1.3.0",
        "org.apiguardian:apiguardian-api:1.1.2",
        "org.slf4j:slf4j-api:2.0.13",
    ],
    # 최소 Spring 컨텍스트 (ListenerIsolationConfig 단독 컴파일도 이것만으로 된다)
    "spring": [
        "org.springframework:spring-context:" + SPRING_FRAMEWORK,
        "org.springframework:spring-beans:" + SPRING_FRAMEWORK,
        "org.springframework:spring-core:" + SPRING_FRAMEWORK,
        "org.springframework:spring-jcl:" + SPRING_FRAMEWORK,
        "org.springframework:spring-aop:" + SPRING_FRAMEWORK,
        "org.springframework:spring-expression:" + SPRING_FRAMEWORK,
        "io.micrometer:micrometer-observation:1.12.5",
        "io.micrometer:micrometer-commons:1.12.5",
    ],
    "kafka": [
        "org.springframework.kafka:spring-kafka:3.1.4",
        "org.apache.kafka:kafka-clients:3.6.2",
        "org.springframework:spring-messaging:" + SPRING_FRAMEWORK,
        "org.springframework:spring-tx:" + SPRING_FRAMEWORK,
        "org.springframework.retry:spring-retry:2.0.5",
        "org.slf4j:slf4j-api:2.0.13",
    ],
    "rabbit": [
        "org.springframework.amqp:spring-rabbit:3.1.4",
        "org.springframework.amqp:spring-amqp:3.1.4",
        "com.rabbitmq:amqp-client:5.19.0",
        "org.springframework:spring-messaging:" + SPRING_FRAMEWORK,
        "org.springframework:spring-tx:" + SPRING_FRAMEWORK,
        "org.springframework.retry:spring-retry:2.0.5",
        "org.slf4j:slf4j-api:2.0.13",
    ],
}


def _repo() -> Path:
    return Path(os.environ.get("BBTG_M2_REPO", str(Path.home() / ".m2" / "repository")))


def jar_path(coord: str) -> Path:
    g, a, v = coord.split(":")
    return _repo() / g.replace(".", "/") / a / v / ("%s-%s.jar" % (a, v))


def resolve(*groups: str):
    """그룹들의 jar 경로 목록(중복 제거, 순서 유지)과 빈 사유. 실패 시 (None, 사유)."""
    coords = []
    for g in groups:
        for c in GROUPS[g]:
            if c not in coords:
                coords.append(c)
    mvn = shutil.which("mvn")
    for c in [c for c in coords if not jar_path(c).exists()]:
        if not mvn:
            break
        try:
            subprocess.run([mvn, "-q", "dependency:get", "-Dartifact=" + c], capture_output=True, text=True, timeout=300)
        except (subprocess.TimeoutExpired, OSError):
            pass
    still = [c for c in coords if not jar_path(c).exists()]
    if still:
        return None, "jar 없음 (~/.m2, mvn dependency:get 실패): " + ", ".join(still)
    return [jar_path(c) for c in coords], ""


def main(argv) -> int:
    jars, why = resolve(*(argv or ["probes"]))
    if jars is None:
        print(why, file=sys.stderr)
        return 1
    print(os.pathsep.join(str(j) for j in jars))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
