"""Quartz 스케줄러 설정 해석 (spec §5.1·§5.2, REQ-504d2·511c·511d·512b).

- `read(path)`: 순수 Java Quartz 스케줄러 팩토리(F5 신호 factory)가 읽는 properties 파일 하나. `path=None` 은 classpath `quartz.properties` 가 없을 때
  Quartz 가 쓰는 번들 기본 파일(RAM, instanceName `DefaultQuartzScheduler`)이다. 파일에 instanceName 키가 없으면 코드 기본값 `QuartzScheduler`.
- `merge_spring(...)`: Spring 스케줄러 팩토리 빈(F3 신호 factory_beans[0]) initSchedulerFactory 의 병합 순서 — configLocation 파일 < quartzProperties
  < setSchedulerName. setDataSource 는 job store 키가 없을 때만 `LocalDataSourceJobStore` 를 넣는다(putIfAbsent). 판정은 컨트롤러
  결정대로 setDataSource 가 있거나 job store 클래스가 jdbcjobstore 계열이면 jdbc.
  이름은 schedulerName → 병합 설정의 instanceName → 빈 이름. Spring 은 명시 Properties 로 초기화하므로 번들 기본 파일을 읽지 않는다.

결과 형식(두 함수 공통): {job_store: ram|jdbc, sched_name, sched_name_source, table_prefix, clustered, datasource}.
sched_name_source: file(설정의 instanceName) | default_key(키 없음 → QuartzScheduler) | bundled_default(번들 기본 파일)
| scheduler_name(Spring setSchedulerName) | bean_name(Spring 빈 이름).
datasource 는 Quartz 가 org.quartz.dataSource.<ds>.* 로 커넥션을 만드는 경우만 키·값을 담는다. Spring setDataSource(LocalDataSourceJobStore)
이면 커넥션은 Spring 빈이 주므로 None 이다 — 그 빈의 출처는 탐지기가 정한다.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from common_lib import forms
from common_lib.config_sources import read_properties

INSTANCE_NAME = "org.quartz.scheduler.instanceName"
JOB_STORE_CLASS = "org.quartz.jobStore.class"
JOB_STORE_DS = "org.quartz.jobStore.dataSource"
TABLE_PREFIX = "org.quartz.jobStore.tablePrefix"
CLUSTERED = "org.quartz.jobStore.isClustered"
DS_PREFIX = "org.quartz.dataSource."
DEFAULT_TABLE_PREFIX = "QRTZ_"
CODE_DEFAULT_NAME = "QuartzScheduler"              # 팩토리 코드 기본값: instanceName 키가 없을 때
BUNDLED_DEFAULT_NAME = "DefaultQuartzScheduler"    # quartz.jar 의 org/quartz/quartz.properties
SPRING_DS_JOB_STORE = forms.signal("F3", "quartz_pkg") + ".LocalDataSourceJobStore"      # 리터럴은 레지스트리 신호에서 (형태 lint)


def _is_jdbc(store_class: Optional[str]) -> bool:
    c = (store_class or "").strip()
    return ".jdbcjobstore." in c or c.endswith("LocalDataSourceJobStore")


def _datasource(props: dict, jdbc: bool, store_class: Optional[str]) -> Optional[dict]:
    name = (props.get(JOB_STORE_DS) or "").strip()
    if not jdbc or not name or (store_class or "").strip().endswith("LocalDataSourceJobStore"):
        return None
    keys = {"url_key": "%s%s.URL" % (DS_PREFIX, name), "user_key": "%s%s.user" % (DS_PREFIX, name),
            "password_key": "%s%s.password" % (DS_PREFIX, name)}
    out = {"name": name}
    out.update(keys)
    out.update({"url": props.get(keys["url_key"]), "user": props.get(keys["user_key"]), "password": props.get(keys["password_key"])})
    return out


def _result(props: dict, sched_name: str, source: str) -> dict:
    store = props.get(JOB_STORE_CLASS)
    jdbc = _is_jdbc(store)
    return {"job_store": "jdbc" if jdbc else "ram", "sched_name": sched_name, "sched_name_source": source,
            "table_prefix": (props.get(TABLE_PREFIX) or DEFAULT_TABLE_PREFIX).strip(),
            "clustered": (props.get(CLUSTERED) or "").strip().lower() == "true",
            "datasource": _datasource(props, jdbc, store)}


def read(path) -> dict:
    """순수 Java 스케줄러 팩토리 설정 파일 하나 → 결과. path=None 이면 번들 기본 파일."""
    if path is None:
        return _result({}, BUNDLED_DEFAULT_NAME, "bundled_default")
    props = read_properties(Path(path))
    name = (props.get(INSTANCE_NAME) or "").strip()
    return _result(props, name, "file") if name else _result(props, CODE_DEFAULT_NAME, "default_key")


def merge_spring(config_location, quartz_properties: dict, has_datasource: bool, scheduler_name, bean_name: str) -> dict:
    """Spring 스케줄러 팩토리 빈 설정 병합 (spec §5.1). config_location 은 configLocation 파일의 키·값(dict) 또는 None."""
    merged = dict(config_location or {})
    merged.update(quartz_properties or {})
    if has_datasource:
        merged.setdefault(JOB_STORE_CLASS, SPRING_DS_JOB_STORE)        # Spring putIfAbsent — 파일의 명시 job store 클래스가 이긴다
    if scheduler_name:
        out = _result(merged, scheduler_name, "scheduler_name")
    elif (merged.get(INSTANCE_NAME) or "").strip():
        out = _result(merged, merged[INSTANCE_NAME].strip(), "file")
    elif bean_name:
        out = _result(merged, bean_name, "bean_name")
    else:
        out = _result(merged, CODE_DEFAULT_NAME, "default_key")
    if has_datasource:
        # 컨트롤러 판정(2026-10-22): setDataSource 가 있으면 jdbc 로 본다. 명시 jdbc 클래스인데 jobStore.dataSource 가 없으면
        # 앱이 기동에서 실패하는 깨진 설정이지만 새 사유 접두를 만들지 않고 jdbc 로 보고한다.
        out["job_store"] = "jdbc"
    return out
