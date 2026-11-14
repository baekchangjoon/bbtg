# -*- coding: utf-8 -*-
"""Java 8~21 지원(4d) selftest 용 의존 폐포 — 일회용 fixture POM 두 개의 해석 결과.

BOOT2_CLOSURE: spring-boot-starter-parent 2.7.18 + Spring 5.3.39 + Batch 4.3.10 + quartz 2.3.2 + shedlock-spring 4.44.0 + kafka + rabbit
               + junit-jupiter-api 5.10.2 + mysql-connector-j 8.0.33 + byte-buddy 1.14.19 + jobrunr 9.0.1 + db-scheduler 16.12.0.
BOOT3_CLOSURE: spring-boot-starter-parent 3.2.5 + Spring 6.1.14 + Batch 5.1.1 + 같은 묶음.
각 원소는 "group:artifact:version" 이고 정렬돼 있다. jar 는 ~/.m2/repository 에서 m2_paths() 로 조립한다(없으면 Maven 으로 받아야 한다).
"""
from __future__ import annotations

from pathlib import Path
from typing import List, Tuple

BOOT2_CLOSURE: Tuple[str, ...] = (
    "ch.qos.logback:logback-classic:1.2.12",
    "ch.qos.logback:logback-core:1.2.12",
    "com.fasterxml.jackson.core:jackson-annotations:2.13.5",
    "com.fasterxml.jackson.core:jackson-core:2.13.5",
    "com.fasterxml.jackson.core:jackson-databind:2.13.5",
    "com.github.kagkarlsson:db-scheduler:16.12.0",
    "com.github.luben:zstd-jni:1.5.0-4",
    "com.google.code.findbugs:jsr305:3.0.2",
    "com.mchange:mchange-commons-java:0.2.15",
    "com.mysql:mysql-connector-j:8.0.33",
    "com.rabbitmq:amqp-client:5.14.3",
    "io.micrometer:micrometer-core:1.9.17",
    "jakarta.annotation:jakarta.annotation-api:1.3.5",
    "javax.batch:javax.batch-api:1.0",
    "net.bytebuddy:byte-buddy-agent:1.14.19",
    "net.bytebuddy:byte-buddy:1.14.19",
    "net.javacrumbs.shedlock:shedlock-core:4.44.0",
    "net.javacrumbs.shedlock:shedlock-spring:4.44.0",
    "org.apache.kafka:kafka-clients:3.1.2",
    "org.apache.logging.log4j:log4j-api:2.17.2",
    "org.apache.logging.log4j:log4j-to-slf4j:2.17.2",
    "org.apiguardian:apiguardian-api:1.1.2",
    "org.hdrhistogram:HdrHistogram:2.1.12",
    "org.jobrunr:jobrunr:9.0.1",
    "org.jspecify:jspecify:1.0.0",
    "org.junit.jupiter:junit-jupiter-api:5.10.2",
    "org.junit.platform:junit-platform-commons:1.8.2",
    "org.latencyutils:LatencyUtils:2.0.3",
    "org.lz4:lz4-java:1.8.0",
    "org.opentest4j:opentest4j:1.3.0",
    "org.ow2.asm:asm:9.10.1",
    "org.quartz-scheduler:quartz:2.3.2",
    "org.slf4j:jul-to-slf4j:1.7.36",
    "org.slf4j:slf4j-api:1.7.36",
    "org.springframework.amqp:spring-amqp:2.4.17",
    "org.springframework.amqp:spring-rabbit:2.4.17",
    "org.springframework.batch:spring-batch-core:4.3.10",
    "org.springframework.batch:spring-batch-infrastructure:4.3.10",
    "org.springframework.boot:spring-boot-autoconfigure:2.7.18",
    "org.springframework.boot:spring-boot-starter-logging:2.7.18",
    "org.springframework.boot:spring-boot-starter:2.7.18",
    "org.springframework.boot:spring-boot:2.7.18",
    "org.springframework.kafka:spring-kafka:2.8.11",
    "org.springframework.retry:spring-retry:1.3.4",
    "org.springframework:spring-aop:5.3.39",
    "org.springframework:spring-beans:5.3.39",
    "org.springframework:spring-context:5.3.39",
    "org.springframework:spring-core:5.3.39",
    "org.springframework:spring-expression:5.3.39",
    "org.springframework:spring-jcl:5.3.39",
    "org.springframework:spring-messaging:5.3.39",
    "org.springframework:spring-tx:5.3.39",
    "org.xerial.snappy:snappy-java:1.1.8.4",
    "org.yaml:snakeyaml:1.30",
)

BOOT3_CLOSURE: Tuple[str, ...] = (
    "ch.qos.logback:logback-classic:1.4.14",
    "ch.qos.logback:logback-core:1.4.14",
    "com.github.kagkarlsson:db-scheduler:16.12.0",
    "com.github.luben:zstd-jni:1.5.5-1",
    "com.google.code.findbugs:jsr305:3.0.2",
    "com.mchange:mchange-commons-java:0.2.15",
    "com.mysql:mysql-connector-j:8.0.33",
    "com.rabbitmq:amqp-client:5.19.0",
    "io.micrometer:micrometer-commons:1.12.5",
    "io.micrometer:micrometer-core:1.12.5",
    "io.micrometer:micrometer-observation:1.12.5",
    "jakarta.annotation:jakarta.annotation-api:2.1.1",
    "net.bytebuddy:byte-buddy-agent:1.14.19",
    "net.bytebuddy:byte-buddy:1.14.19",
    "net.javacrumbs.shedlock:shedlock-core:4.44.0",
    "net.javacrumbs.shedlock:shedlock-spring:4.44.0",
    "org.apache.kafka:kafka-clients:3.6.2",
    "org.apache.logging.log4j:log4j-api:2.21.1",
    "org.apache.logging.log4j:log4j-to-slf4j:2.21.1",
    "org.apiguardian:apiguardian-api:1.1.2",
    "org.hdrhistogram:HdrHistogram:2.1.12",
    "org.jobrunr:jobrunr:9.0.1",
    "org.jspecify:jspecify:1.0.0",
    "org.junit.jupiter:junit-jupiter-api:5.10.2",
    "org.junit.platform:junit-platform-commons:1.10.2",
    "org.latencyutils:LatencyUtils:2.0.3",
    "org.lz4:lz4-java:1.8.0",
    "org.opentest4j:opentest4j:1.3.0",
    "org.ow2.asm:asm:9.10.1",
    "org.quartz-scheduler:quartz:2.3.2",
    "org.slf4j:jul-to-slf4j:2.0.13",
    "org.slf4j:slf4j-api:2.0.13",
    "org.springframework.amqp:spring-amqp:3.1.4",
    "org.springframework.amqp:spring-rabbit:3.1.4",
    "org.springframework.batch:spring-batch-core:5.1.1",
    "org.springframework.batch:spring-batch-infrastructure:5.1.1",
    "org.springframework.boot:spring-boot-autoconfigure:3.2.5",
    "org.springframework.boot:spring-boot-starter-logging:3.2.5",
    "org.springframework.boot:spring-boot-starter:3.2.5",
    "org.springframework.boot:spring-boot:3.2.5",
    "org.springframework.kafka:spring-kafka:3.1.4",
    "org.springframework.retry:spring-retry:2.0.5",
    "org.springframework:spring-aop:6.1.14",
    "org.springframework:spring-beans:6.1.14",
    "org.springframework:spring-context:6.1.14",
    "org.springframework:spring-core:6.1.14",
    "org.springframework:spring-expression:6.1.14",
    "org.springframework:spring-jcl:6.1.14",
    "org.springframework:spring-jdbc:6.1.14",
    "org.springframework:spring-messaging:6.1.14",
    "org.springframework:spring-tx:6.1.14",
    "org.xerial.snappy:snappy-java:1.1.10.5",
    "org.yaml:snakeyaml:2.2",
)


DEFAULT_M2 = Path.home() / ".m2" / "repository"


def m2_paths(closure: Tuple[str, ...], m2: Path = DEFAULT_M2) -> List[Path]:
    """closure 의 각 g:a:v 를 <m2>/<g 경로>/<a>/<v>/<a>-<v>.jar 로 조립한다(존재 여부는 검사하지 않는다)."""
    paths: List[Path] = []
    for coordinate in closure:
        group_id, artifact_id, version = coordinate.split(":")
        paths.append(Path(m2) / group_id.replace(".", "/") / artifact_id / version / ("%s-%s.jar" % (artifact_id, version)))
    return paths
