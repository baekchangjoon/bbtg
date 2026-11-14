"""DB 드라이버 기본 좌표 단일 출처 (4d Task 13, R-8). 어떤 skills/* 모듈도 import 하지 않는다."""

DB_DRIVER_DEFAULTS = {
    "mysql": {
        "group": "com.mysql",
        "artifact": "mysql-connector-j",
        "version": "8.3.0",
        "driver_class": "com.mysql.cj.jdbc.Driver",
    },
    "mariadb": {
        "group": "org.mariadb.jdbc",
        "artifact": "mariadb-java-client",
        "version": "3.3.3",
        "driver_class": "org.mariadb.jdbc.Driver",
    },
    "postgresql": {
        "group": "org.postgresql",
        "artifact": "postgresql",
        "version": "42.7.3",
        "driver_class": "org.postgresql.Driver",
    },
    "oracle": {
        "group": "com.oracle.database.jdbc",
        "artifact": "ojdbc11",
        "version": "23.3.0.23.09",
        "driver_class": "oracle.jdbc.OracleDriver",
    },
    "h2": {
        "group": "com.h2database",
        "artifact": "h2",
        "version": "2.2.224",
        "driver_class": "org.h2.Driver",
    },
}


def coordinate(dialect: str) -> str:
    """g:a:v 문자열. 알 수 없는 dialect 는 KeyError."""
    entry = DB_DRIVER_DEFAULTS[dialect]
    return "%s:%s:%s" % (entry["group"], entry["artifact"], entry["version"])
