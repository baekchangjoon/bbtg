# -*- coding: utf-8 -*-
"""test_compat / db_drivers selftest (4d Task 13, REQ-602b)."""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

_COMMON = Path(__file__).resolve().parent.parent
_SKILLS = _COMMON.parent


def _err(call):
    try:
        call()
    except Exception as exc:  # noqa: BLE001
        return "%s: %s" % (type(exc).__name__, exc)
    return None


def run(check, skips, jdk):
    from common_lib import db_drivers, test_compat as tc

    rows = tc.ROWS
    jre8 = {"group": "com.github.tomakehurst", "artifact": "wiremock-jre8-standalone", "version": "2.35.2"}
    std = {"group": "org.wiremock", "artifact": "wiremock-standalone", "version": "3.5.4"}
    check("REQ-602b: test_compat rows — 8 and 11 share jre8 wiremock, 17 and 21 share standalone 3.5.4, same objects",
          (rows[8] is rows[11], rows[17] is rows[21], rows[8]["wiremock"], rows[17]["wiremock"],
           tc.COMPAT_MATRIX["11"] is rows[11], tc.COMPAT_MATRIX["17+"] is rows[17], sorted(rows)),
          (True, True, jre8, std, True, True, [8, 11, 17, 21]))

    from common_lib import java_level as jl
    check('REQ-602b: row("1.8"→8) is ROWS[8] (inspect-stack regression fixed)',
          tc.row(jl.parse_release("1.8")) is rows[8], True)

    coords8 = tc.test_lib_coordinates(8, "mysql")
    coords17 = tc.test_lib_coordinates(17, "mariadb")
    check('REQ-602b: test_lib_coordinates(8,"mysql") contains console standalone 1.10.2, jupiter 5.10.2, wiremock-jre8-standalone 2.35.2, '
          'mysql-connector-j 8.3.0 and no rest-assured; (17,"mariadb") contains wiremock-standalone 3.5.4, mariadb-java-client 3.3.3',
          (tc.CONSOLE_STANDALONE in coords8,
           "org.junit.jupiter:junit-jupiter-api:5.10.2" in coords8,
           "com.github.tomakehurst:wiremock-jre8-standalone:2.35.2" in coords8,
           "com.mysql:mysql-connector-j:8.3.0" in coords8,
           any("rest-assured" in c for c in coords8 + coords17),
           "org.wiremock:wiremock-standalone:3.5.4" in coords17,
           "org.mariadb.jdbc:mariadb-java-client:3.3.3" in coords17,
           coords8 == sorted(set(coords8)), coords17 == sorted(set(coords17)),
           len(coords8)),
          (True, True, True, True, False, True, True, True, True, 11))

    check("REQ-602b: row(None) is ROWS[17]; row(7) → java_level_unsupported; row(10) is ROWS[8]; row(16) is ROWS[11]; row(20) is ROWS[17]; row(25) is ROWS[21]",
          (tc.row(None) is rows[17], _err(lambda: tc.row(7)), tc.row(10) is rows[8], tc.row(16) is rows[11],
           tc.row(20) is rows[17], tc.row(25) is rows[21], tc.row(9) is rows[8], tc.row(11) is rows[11]),
          (True, "JavaLevelError: java_level_unsupported: 7", True, True, True, True, True, True))

    key = tc.coordinates_key(coords8)
    check("REQ-602b: coordinates_key stable and order-independent",
          (key == tc.coordinates_key(list(reversed(coords8))), key == tc.coordinates_key(coords8), len(key),
           key != tc.coordinates_key(coords17)), (True, True, 64, True))

    env_code = ("import sys; sys.path.insert(0, %r); import common_lib.test_compat, common_lib.db_drivers" % str(_SKILLS))
    proc_a = subprocess.run([sys.executable, "-c", env_code], capture_output=True, text=True, timeout=120)
    runpy_code = ("import sys, runpy; sys.argv = ['cli.py', '--help']; "
                  "runpy.run_path(%r, run_name='__main__')" % str(_SKILLS / "inspect-stack" / "cli.py"))
    proc_b = subprocess.run([sys.executable, "-c", runpy_code], capture_output=True, text=True, timeout=120)
    drivers_src = (_COMMON / "db_drivers.py").read_text(encoding="utf-8")
    check("REQ-602b: clean-process import — python3 -c \"import common_lib.test_compat, common_lib.db_drivers\" and runpy of skills/inspect-stack/cli.py --help both exit 0; "
          "db_drivers imports nothing from skills/*",
          (proc_a.returncode, proc_b.returncode, [ln for ln in drivers_src.splitlines() if ln.startswith(("import ", "from "))]),
          (0, 0, []))

    spec = importlib.util.spec_from_file_location("_inspect_stack_cli", str(_SKILLS / "inspect-stack" / "cli.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    detector = module.StackDetector(Path("."))
    check("REQ-602b: inspect-stack DB_DRIVER_DEFAULTS is common_lib.db_drivers.DB_DRIVER_DEFAULTS (same object)",
          (module.DB_DRIVER_DEFAULTS is db_drivers.DB_DRIVER_DEFAULTS, module.COMPAT_MATRIX is tc.COMPAT_MATRIX,
           db_drivers.coordinate("mysql"), detector._resolve_test_env_compat("1.8")["wiremock"],
           detector._resolve_test_env_compat("17")["wiremock"], detector._resolve_test_env_compat("abc")["wiremock"]),
          (True, True, "com.mysql:mysql-connector-j:8.3.0", jre8, std, std))
    check('REQ-602b: _resolve_test_env_compat("7") and ("1.7") (below MIN release) fall back to the jre8 row (old inspect-stack: every int < 17 -> jre8); unparseable still 17 row',
          (detector._resolve_test_env_compat("7")["wiremock"], detector._resolve_test_env_compat("1.7")["wiremock"],
           detector._resolve_test_env_compat("6")["wiremock"], detector._resolve_test_env_compat(None)["wiremock"]),
          (jre8, jre8, jre8, std))
