"""db-scheduler 16.x 어댑터 (spec §2.1 `dbscheduler.recurring`·`dbscheduler.onetime`, §2.2, §2.5, §2.6, §4.1).

라이브러리 사실(16.12.0 소스 기준): 테이블 `scheduled_tasks`(`db-scheduler.table-name`), recurring 행의 task_instance 는
`recurring`, `Schedules.parseSchedule` 문법 `FIXED_DELAY|Ns`·`DAILY|hh:mm[,hh:mm…][|zone]`·`-`, FixedDelay 첫 실행은 기동 즉시.
DDL 템플릿은 upstream `mysql_tables.sql`/`postgresql_tables.sql`(v16.12.0, ddl/upstream/)에서 테이블 이름 자리만 `{tasks}` 로 바꾼 것.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from common_lib.dbjob_adapters import base
from common_lib.dbjob_adapters.base import Capabilities, Schedule

_DDL_DIR = Path(__file__).resolve().parent / "ddl"
_DDL_FILES = {"mysql": "dbscheduler_v16-mysql.sql", "mariadb": "dbscheduler_v16-mysql.sql", "postgresql": "dbscheduler_v16-postgresql.sql"}
_BUILTIN = {"String", "Integer", "Long", "Short", "Byte", "Double", "Float", "Boolean", "Character", "BigDecimal", "BigInteger", "UUID",
            "Instant", "LocalDate", "LocalDateTime", "LocalTime", "OffsetDateTime", "ZonedDateTime", "Duration", "Period",
            "Map", "List", "Set", "Collection", "HashMap", "LinkedHashMap", "TreeMap", "ArrayList", "LinkedList", "HashSet", "LinkedHashSet", "TreeSet"}
_DAILY = re.compile(r"^DAILY\|((\d{2}:\d{2})(,\d{2}:\d{2})*)(\|(.+))?$")
_FIXED = re.compile(r"^FIXED_DELAY\|(\d+)s$")
_LOCALTIME = re.compile(r"(?:java\.time\.)?LocalTime\s*\.\s*of\s*\(\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*\d+\s*)?\)")


def _cell(row, i):
    """위치 행의 i번째 값. 행·열이 없거나 None·MySQL `NULL` 이면 None, 그 밖은 앞뒤 공백을 뺀 문자열."""
    if not row or len(row) <= i or row[i] is None:
        return None
    text = str(row[i]).strip()
    return None if text == "NULL" else text


def _truthy(text) -> bool:
    """Java `DbJobAdapter.truthy` 와 같은 규칙: 0/1/t/f/true/false(대소문자 무시)·빈 값·null. 그 밖은 ValueError(fail-closed)."""
    if text is None:
        return False
    low = text.lower()
    if low in ("1", "t", "true"):
        return True
    if low in ("0", "f", "false", ""):
        return False
    raise ValueError("불리언으로 해석할 수 없는 picked 값: %r" % text)


class DbSchedulerV16(base.DbJobAdapter):
    id = "dbscheduler_v16"
    lib = "dbscheduler"
    java_class = "DbScheduler16Adapter"
    artifacts = ("com.github.kagkarlsson:db-scheduler", "com.github.kagkarlsson:db-scheduler-spring-boot-starter")
    jar_pattern = r"^db-scheduler-(\d+\.\d+\.\d+)\.jar$"
    supported = ("16.0", "17.0")
    verified = ("16.12.0",)
    runtime_boot_majors = (3,)
    trigger_kinds = ("dbscheduler.recurring", "dbscheduler.onetime")
    signals = {
        "annotation": None,
        "calls": ["Tasks.recurring(", "Tasks.oneTime(", "Tasks.recurringWithPersistentSchedule("],
        "unsupported_calls": ["Tasks.recurringWithPersistentSchedule("],
        "subclasses": ["RecurringTask", "OneTimeTask"],
        "subclass_methods": {"RecurringTask": "executeRecurringly", "OneTimeTask": "executeOnce"},
        "imports": ["com.github.kagkarlsson."],
        "customizer": "DbSchedulerCustomizer",
        "json_serializers": ["JacksonSerializer", "GsonSerializer"],
        "instance_accessors": {"data": "getData", "id": "getId"},     # TaskInstance — 상관 시드(판정기가 소비, spec §3.1)
        "customizer_datasource": "dataSource",                      # DbSchedulerCustomizer.dataSource() 재정의 = 별도 DataSource(iso_ok=false)
    }
    prop_keys = {
        "polling_interval": "db-scheduler.polling-interval",
        "delay_startup": "db-scheduler.delay-startup-until-context-ready",
        "table_name": "db-scheduler.table-name",
        "enabled": "db-scheduler.enabled",
    }
    inject_runner = "DbJobInvokeRunner"
    stuck_column = "picked"                        # Java DbScheduler16Adapter.hints().stuck_column 과 같은 값(parity selftest)
    POLL_SECONDS = 1

    _CAPS = {
        "dbscheduler.recurring": Capabilities(
            schedule="recurring", retriggerable_in_same_instance=True, supports_inject=False, data_writable={},
            trigger_steps=["nudge", "repark_after"], completion_baseline="row", first_failure_marker=None, non_target_probe=True),
        "dbscheduler.onetime": Capabilities(
            schedule="onetime", retriggerable_in_same_instance=True, supports_inject=True,
            data_writable={"void": True, "json": True, "java_builtin": True, "java_custom": False},
            trigger_steps=["insert"], completion_baseline="none", first_failure_marker=None, non_target_probe=True),
    }

    # 탐지 ─────────────────────────────────────────────────────────────
    def detect(self, classes, props, sched) -> list:
        out = []
        recurring, onetime = self.trigger_kinds
        for jf in base.java_files(classes):
            if not self._imports_present(jf):
                continue
            for call in re.finditer(r"\bTasks\s*\.\s*(recurringWithPersistentSchedule|recurring|oneTime)\s*\(", jf.masked):
                args, close = jf.call_args(call.end() - 1)
                name = base.string_literal(args[0]) if args else None
                if name is None:
                    continue
                form, meth = call.group(1), jf.method_at(call.start())
                kw = {"id": name, "form": "builder", "start": self._execute_lambda(jf, close)}
                if form == "oneTime":
                    kw.update(kind=onetime, data_class=self._class_lit(args[1]) if len(args) > 1 else None)
                elif form == "recurring":
                    kw.update(kind=recurring, schedule=self._schedule_of(jf, meth, args[1]) if len(args) > 1 else None,
                              data_class=self._class_lit(args[2]) if len(args) > 2 else None)
                else:
                    kw.update(kind=recurring, data_class=self._class_lit(args[1]) if len(args) > 1 else None, parkable=False,
                              unsupported="persistent_schedule: Tasks.recurringWithPersistentSchedule(%s) — 실행 시각이 행 데이터에 있어 주차·당기기 불가" % name)
                out.append(base.entry(self, jf, call.start(), **kw))
            out += self._subclasses(jf)
        return out

    def _subclasses(self, jf) -> list:
        out = []
        for cls in jf.classes:
            ext = re.search(r"\bextends\s+(?:[\w.]+\.)?(RecurringTask|OneTimeTask)\b\s*(<)?", jf.masked[cls[1]:cls[2]])
            if not ext:
                continue
            data_class, data_type = None, None       # 바깥 타입 단순 이름 + 제네릭 인자 원문(중첩은 괄호 짝, 예 Map<String, Foo>)
            if ext.group(2):
                lt = cls[1] + ext.start(2)
                data_type = re.sub(r"\s+", " ", jf.src[lt + 1:base.match_close(jf.masked, lt, "<", ">")].strip())
                outer = re.match(r"^([\w.]+)", data_type)
                data_class = outer.group(1).split(".")[-1] if outer else None
            sup = re.search(r"\bsuper\s*\(", jf.masked[cls[2]:cls[3]])
            if not sup:
                continue
            args, _ = jf.call_args(cls[2] + sup.end() - 1)
            name = base.string_literal(args[0]) if args else None
            if name is None:
                continue
            base_cls = ext.group(1)
            mname = self.signals["subclass_methods"][base_cls]
            meth = next((m for m in jf.methods if m["name"] == mname and cls[2] <= m["body_start"] <= cls[3]), None)
            kw = {"id": name, "form": "subclass", "method": mname, "data_class": data_class, "data_type": data_type,
                  "start": {"kind": "method", "method": mname, "params": [], "body": meth["body"] if meth else ""}}
            if base_cls == "RecurringTask":
                kw.update(kind=self.trigger_kinds[0], schedule=self._schedule_of(jf, None, args[1]) if len(args) > 1 else None)
            else:
                kw.update(kind=self.trigger_kinds[1])
            out.append(base.entry(self, jf, cls[2] + 1, **kw))
        return out

    @staticmethod
    def _class_lit(text: str) -> Optional[str]:
        m = re.match(r"^([\w.]+)\s*\.\s*class$", (text or "").strip())
        return m.group(1).split(".")[-1] if m else None

    def _schedule_of(self, jf, meth, expr: str) -> dict:
        """스케줄 인자 원문 → 기록. `Schedules.parseSchedule(x)` 의 x 가 `@Value("${k}")` 파라미터·필드면 외부화."""
        expr = re.sub(r"\s+", " ", expr.strip())
        ps = re.match(r"^(?:[\w.]*\.)?Schedules\s*\.\s*parseSchedule\s*\(\s*(.+?)\s*\)$", expr)
        if ps:
            arg = ps.group(1)
            lit = base.string_literal(arg)
            if lit is not None:
                return base.schedule_record(lit)
            if re.match(r"^\w+$", arg):
                prop = base.value_property(jf, meth, arg)
                if prop:
                    rec = base.schedule_record("${%s}" % prop[0])
                    rec["default"] = prop[1]
                    return rec
        return base.schedule_record(expr)

    @staticmethod
    def _execute_lambda(jf, call_close: int) -> dict:
        """빌더 체인(`…).onFailure(…).execute(<람다>)`)에서 execute 인자의 시작점."""
        masked, depth, k = jf.masked, 0, call_close + 1
        while k < len(masked):
            ch = masked[k]
            if ch in "({[":
                depth += 1
            elif ch in ")}]":
                if depth == 0:
                    break
                depth -= 1
            elif ch == ";" and depth == 0:
                break
            elif depth == 0 and masked.startswith(".", k):
                m = re.match(r"\.\s*execute\s*\(", masked[k:])
                if m:
                    args, _ = jf.call_args(k + m.end() - 1)
                    return base.lambda_start(args[0]) if args else {"kind": "none", "params": [], "body": ""}
            k += 1
        return {"kind": "none", "params": [], "body": ""}

    def parse_schedule(self, raw: str) -> Schedule:
        text = re.sub(r"\s+", " ", (raw or "").strip())
        if text == "-":
            return Schedule(kind="disabled")
        m = _FIXED.match(text)
        if m:
            n = int(m.group(1))
            return Schedule(kind="fixed_delay", period_s=n, immediate_initial=True, min_gap_s=n)
        m = _DAILY.match(text)
        if m:
            times = [tuple(int(x) for x in t.split(":")) for t in m.group(1).split(",")]
            return self._daily(times, m.group(5))
        m = re.match(r"^(?:[\w.]*\.)?Schedules\s*\.\s*(\w+)\s*\((.*)\)$", text)
        if m:
            fn, args = m.group(1), m.group(2)
            if fn == "parseSchedule":
                lit = base.string_literal(args)
                return self.parse_schedule(lit) if lit is not None else Schedule(kind="unknown", min_gap_s=0)
            if fn == "fixedDelay":
                n = base.java_duration_seconds(args)
                if n:
                    return Schedule(kind="fixed_delay", period_s=n, immediate_initial=True, min_gap_s=n)
            if fn == "daily":
                times = [(int(h), int(mi)) for h, mi in _LOCALTIME.findall(args)]
                zone = re.search(r'ZoneId\s*\.\s*of\s*\(\s*"([^"]+)"', args)
                if times:
                    return self._daily(times, zone.group(1) if zone else None)
            if fn == "cron":
                parts = base.split_args(args, base.mask_java(args))
                expr = base.string_literal(parts[0]) if parts else None
                zone = re.search(r'ZoneId\s*\.\s*of\s*\(\s*"([^"]+)"', args)
                if expr is not None:
                    if expr.strip() == "-":
                        return Schedule(kind="disabled")
                    cron6 = [expr.strip()]
                    z = zone.group(1) if zone else None
                    return Schedule(kind="cron", cron6=cron6, zone=z, immediate_initial=False, min_gap_s=base.cron_min_gap(cron6, z))
        return Schedule(kind="unknown", min_gap_s=0)

    @staticmethod
    def _daily(times: list, zone: Optional[str]) -> Schedule:
        secs = sorted(h * 3600 + mi * 60 for h, mi in times)
        gaps = [b - a for a, b in zip(secs, secs[1:])] + [86400 - secs[-1] + secs[0]]
        return Schedule(kind="daily", cron6=["0 %d %d * * *" % (mi, h) for h, mi in times], zone=zone, immediate_initial=False,
                        min_gap_s=min(g for g in gaps if g > 0) if any(g > 0 for g in gaps) else 86400)

    def startup_fires_immediately(self, schedule: Schedule) -> bool:
        return schedule.kind == "fixed_delay"

    # SUT 인자 ─────────────────────────────────────────────────────────
    def overrides(self, entry: dict, role: str) -> list:
        self._check_role(role)              # db-scheduler 는 끌 수 있는 안전한 프로퍼티가 없다 → 모든 역할 같은 인자(spec §2.6)
        return ["--%s=1s" % self.prop_keys["polling_interval"], "--%s=true" % self.prop_keys["delay_startup"]]

    def disable_server_args(self) -> list:
        return []

    def target_schedule_override(self, sch: Optional[Schedule]) -> Optional[str]:
        if sch is None or sch.kind in ("disabled", "unknown"):
            return None
        return "FIXED_DELAY|86400s"

    # 저장소 ───────────────────────────────────────────────────────────
    def meta(self, props) -> dict:
        tasks = self._prop(props, self.prop_keys["table_name"]) or "scheduled_tasks"
        return self._base_meta({"tasks": tasks}, {}, "recurring", self.POLL_SECONDS)

    def required_tables(self, meta: dict) -> list:
        return [meta["tables"]["tasks"]]

    def ddl(self, dialect: str, props, migrations: list) -> dict:
        tasks = self.meta(props)["tables"]["tasks"]
        if not base.valid_identifier(tasks):
            return {"strategy": "unknown", "rendered": ""}
        last = tasks.split(".")[-1]
        pat = re.compile(r"create\s+table\s+(?:if\s+not\s+exists\s+)?[`\"]?(?:\w+[`\"]?\.[`\"]?)?%s[`\"]?(?![\w])" % re.escape(last), re.I)
        if any(pat.search(t or "") for t in migrations or []):
            return {"strategy": "app_migration", "rendered": ""}
        fname = _DDL_FILES.get((dialect or "").lower())
        if fname is None:
            return {"strategy": "unknown", "rendered": ""}
        return {"strategy": "files", "rendered": (_DDL_DIR / fname).read_text(encoding="utf-8").replace("{tasks}", tasks)}

    def completion_state(self, kind: str, row, baseline, meta: dict = None) -> str:
        """completionProbe 행 (picked, last_success, last_failure, consecutive_failures, execution_time — 마지막 열은 판정에 쓰지 않는다).
        spec §2.1·Java `DbScheduler16Adapter.interpret` 와 같은 규칙이다(parity selftest 가 같은 표를 두 쪽에 돌린다).
        - 미지원 kind 는 행보다 먼저 ValueError.
        - recurring: 행 없음 = GONE. picked 가 거짓이고 last_success 가 기준선과 다르면 DONE_OK(성공을 먼저 본다), last_failure 가 다르면 DONE_ERR.
          기준선이 없으면 모든 컬럼이 NULL 이던 것으로 본다.
        - one-time: 행 없음 = 실행 후 삭제 = DONE_OK. picked 거짓이고 consecutive_failures > 0 이면 DONE_ERR.
        - picked·consecutive_failures 를 해석할 수 없으면 ValueError(fail-closed, Java IAE 와 같다). MySQL 의 `NULL` 셀은 null 이다."""
        recurring = self.capabilities(kind).schedule == "recurring"
        if not row:
            return "GONE" if recurring else "DONE_OK"
        if _truthy(_cell(row, 0)):
            return "PENDING"
        if recurring:
            if _cell(row, 1) != _cell(baseline, 1):
                return "DONE_OK"
            return "DONE_ERR" if _cell(row, 2) != _cell(baseline, 2) else "PENDING"
        failures = _cell(row, 3)
        if failures is None or failures == "":
            return "PENDING"
        try:
            count = float(failures)
        except ValueError:
            raise ValueError("consecutive_failures 를 숫자로 해석할 수 없음: %r" % failures)
        return "DONE_ERR" if count > 0 else "PENDING"

    def encoding(self, entry: dict, beans, profiles) -> str:
        if entry.get("kind") != self.trigger_kinds[1]:
            return "n/a"
        data = (entry.get("data_class") or "").split(".")[-1]
        if not data or data == "Void":
            return "void"
        if self._json_serializer(beans, profiles):
            return "json"
        return "java_builtin" if self._builtin_type(entry.get("data_type") or entry.get("data_class") or "") else "java_custom"

    @staticmethod
    def _builtin_type(type_text: str) -> bool:
        """바깥 타입과 모든 제네릭 인자(재귀)가 JDK 직렬화 타입일 때만 참. 와일드카드 `?`·SUT 클래스 → 거짓(만들 수 없음)."""
        if not type_text or "?" in type_text:
            return False
        names = re.findall(r"[A-Za-z_$][\w$.]*", type_text)
        return bool(names) and all(n.startswith("java.") or (("." not in n) and n in _BUILTIN) for n in names)

    def _json_serializer(self, beans, profiles) -> bool:
        """활성 프로필의 DbSchedulerCustomizer 가 JSON 직렬화기를 돌려주는가(클래스·@Bean 메서드의 @Profile 평가)."""
        for jf in base.java_files(beans or []):
            if self.signals["customizer"] not in jf.masked:
                continue
            for ser in re.finditer(r"\bnew\s+(%s)\s*\(" % "|".join(self.signals["json_serializers"]), jf.masked):
                cls, meth = jf.class_at(ser.start()), None
                for m in jf.methods:                             # 바깥쪽 @Bean 메서드(익명 클래스 안쪽 메서드가 아니라)
                    if m["body_start"] <= ser.start() <= m["body_end"] and "@Bean" in m["annots"]:
                        meth = m
                top = next((c for c in jf.classes if c[2] <= ser.start() <= c[3] and not any(o[2] < c[2] and c[3] < o[3] for o in jf.classes)), cls)
                if (top is None or base.profile_active(jf.class_annots(top), profiles)) and (meth is None or base.profile_active(meth["annots"], profiles)):
                    return True
        return False

    def sql_templates(self, meta: dict, keep: list) -> dict:
        base.check_tables(meta)
        t, r, fp, ff =meta["tables"]["tasks"], meta["instance_recurring"], meta["far_past"], meta["far_future"]
        ni, ni_p = base.not_in("task_name", keep)
        name = {"type": "string", "value": "$name"}
        inst = {"type": "string", "value": "$instance"}
        cols, vals = "task_name, task_instance, task_data, execution_time, picked, version, consecutive_failures", "?, ?, ?, %s, FALSE, 1, 0" % fp
        if (meta.get("column_flags") or {}).get("priority_not_null"):
            cols, vals = cols + ", priority", vals + ", 0"
        return {
            "targetRow": {"sql": "SELECT picked, last_success, last_failure, consecutive_failures FROM %s WHERE task_name = ? AND task_instance = '%s'" % (t, r),
                          "params": [name]},
            "nudge": {"sql": "UPDATE %s SET execution_time = %s WHERE task_name = ? AND task_instance = '%s' AND picked = FALSE" % (t, fp, r), "params": [name]},
            "insertOneTime": {"sql": "INSERT INTO %s (%s) VALUES (%s)" % (t, cols, vals),
                              "params": [name, inst, {"type": "bytes", "value": "$data"}]},
            "park": {"sql": "UPDATE %s SET execution_time = %s WHERE task_instance = '%s'%s AND picked = FALSE" % (t, ff, r, ni), "params": ni_p},
            "unparkedCount": {"sql": "SELECT COUNT(*) FROM %s WHERE task_instance = '%s'%s AND execution_time <> %s" % (t, r, ni, ff), "params": ni_p},
            "parkTarget": {"sql": "UPDATE %s SET execution_time = %s WHERE task_name = ? AND task_instance = '%s' AND picked = FALSE" % (t, ff, r), "params": [name]},
            "completionProbe": {"sql": "SELECT picked, last_success, last_failure, consecutive_failures, execution_time FROM %s WHERE task_name = ? AND task_instance = ?" % t,
                                "params": [name, inst]},
            "cleanupOneTime": {"sql": "DELETE FROM %s WHERE task_name = ? AND task_instance = ? AND picked = FALSE" % t, "params": [name, inst]},
            "recurringRows": {"sql": "SELECT task_name FROM %s WHERE task_instance = '%s'" % (t, r), "params": []},
            "nonTargetActivity": {"sql": "SELECT task_name, last_success, last_failure FROM %s WHERE task_instance = '%s'%s" % (t, r, ni), "params": ni_p},
        }
