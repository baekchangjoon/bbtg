"""가짜 어댑터 fake_v1 — 가상 라이브러리 `fakesched` (spec §4.5, REQ-305).

계약만 구현한 어댑터를 레지스트리에 런타임 주입해도 판정기·실행기·DbJobEnv 가 수정 없이 동작함을 보이는 수용 테스트용.
실 라이브러리 문자열(테이블·프로퍼티·kind)은 하나도 쓰지 않는다. 정적 소스 짝: src/main/java/com/example/fake/FakeJobs.java.
"""
from __future__ import annotations

import re
from typing import Optional

from common_lib.dbjob_adapters import base
from common_lib.dbjob_adapters.base import Capabilities, Schedule


class FakeV1(base.DbJobAdapter):
    id = "fake_v1"
    lib = "fakesched"
    java_class = "FakeAdapter"
    artifacts = ("com.example.fake:fakesched",)
    jar_pattern = r"^fakesched-(\d+\.\d+\.\d+)\.jar$"
    supported = ("1.0", "2.0")
    verified = ("1.0.0",)
    runtime_boot_majors = (3,)
    trigger_kinds = ("fakesched.recurring", "fakesched.onetime")
    signals = {"annotation": "FakeRecurring", "onetime_annotation": "FakeOneTime", "imports": []}
    prop_keys = {"enabled": "fake.scheduler.enabled", "poll": "fake.poll-interval", "table": "fake.table-name"}
    inject_runner = "FakeInvokeRunner"

    _CAPS = {
        "fakesched.recurring": Capabilities(
            schedule="recurring", retriggerable_in_same_instance=False, supports_inject=False, data_writable={},
            trigger_steps=["await_row", "guard_original", "nudge"], completion_baseline="none", first_failure_marker=None, non_target_probe=True),
        "fakesched.onetime": Capabilities(
            schedule="onetime", retriggerable_in_same_instance=True, supports_inject=True,
            data_writable={"void": True, "json": True, "custom": False},
            trigger_steps=["insert"], completion_baseline="none", first_failure_marker=None, non_target_probe=True),
    }

    def detect(self, classes, props, sched) -> list:
        out = []
        for jf in base.java_files(classes):
            for m in jf.methods:
                rec = base.annotation_args(m["annots"], self.signals["annotation"])
                one = base.annotation_args(m["annots"], self.signals["onetime_annotation"])
                start = {"kind": "method", "method": m["name"], "params": [], "body": m["body"]}
                if rec and rec.get("value"):
                    out.append(base.entry(self, jf, m["body_start"], id=rec["value"], kind=self.trigger_kinds[0], method=m["name"],
                                          form="annotation", schedule=base.schedule_record(rec.get("every", "3600")), start=start))
                elif one and one.get("value"):
                    out.append(base.entry(self, jf, m["body_start"], id=one["value"], kind=self.trigger_kinds[1], method=m["name"],
                                          form="annotation", data_class=one.get("data"), start=start))
        return out

    def parse_schedule(self, raw: str) -> Schedule:
        text = (raw or "").strip()
        if text == "-":
            return Schedule(kind="disabled")
        if re.match(r"^\d+$", text):
            return Schedule(kind="interval", period_s=int(text), immediate_initial=False, min_gap_s=int(text))
        return Schedule(kind="unknown", min_gap_s=0)

    def overrides(self, entry: dict, role: str) -> list:
        self._check_role(role)
        k = self.prop_keys
        if role == "no_target":
            return self.disable_server_args()
        return ["--%s=true" % k["enabled"], "--%s=1s" % k["poll"]]

    def disable_server_args(self) -> list:
        return ["--%s=false" % self.prop_keys["enabled"]]

    def target_schedule_override(self, sch: Optional[Schedule]) -> Optional[str]:
        return "31536000" if sch is not None and sch.kind == "interval" else None

    def meta(self, props) -> dict:
        table = self._prop(props, self.prop_keys["table"]) or "fake_runs"
        return self._base_meta({"runs": table}, {"done": "DONE", "err": "ERR", "scheduled": "SCHED"}, None, 1)

    def required_tables(self, meta: dict) -> list:
        return [meta["tables"]["runs"]]

    def ddl(self, dialect: str, props, migrations: list) -> dict:
        t = self.meta(props)["tables"]["runs"]
        if not base.valid_identifier(t):
            return {"strategy": "unknown", "rendered": ""}
        if any(re.search(r"create\s+table\s+(?:if\s+not\s+exists\s+)?%s\b" % re.escape(t), s or "", re.I) for s in migrations or []):
            return {"strategy": "app_migration", "rendered": ""}
        return {"strategy": "files", "rendered": "CREATE TABLE %s (run_name VARCHAR(100) NOT NULL, run_instance VARCHAR(100) NOT NULL, run_data BLOB, "
                                                 "run_at TIMESTAMP NOT NULL, state VARCHAR(20) NOT NULL, PRIMARY KEY (run_name, run_instance))" % t}

    def encoding(self, entry: dict, beans, profiles) -> str:
        if entry.get("kind") != self.trigger_kinds[1]:
            return "n/a"
        return entry.get("data_class") or "void"

    def sql_templates(self, meta: dict, keep: list) -> dict:
        base.check_tables(meta)
        t, s, fp, ff =meta["tables"]["runs"], meta["states"], meta["far_past"], meta["far_future"]
        ni, ni_p = base.not_in("run_name", keep)
        name, inst = {"type": "string", "value": "$name"}, {"type": "string", "value": "$instance"}
        return {
            "targetRow": {"sql": "SELECT run_instance, run_at FROM %s WHERE run_name = ? AND state = '%s'" % (t, s["scheduled"]), "params": [name]},
            "nudge": {"sql": "UPDATE %s SET run_at = %s WHERE run_name = ? AND state = '%s'" % (t, fp, s["scheduled"]), "params": [name]},
            "park": {"sql": "UPDATE %s SET run_at = %s WHERE state = '%s'%s" % (t, ff, s["scheduled"], ni), "params": ni_p},
            "unparkedCount": {"sql": "SELECT COUNT(*) FROM %s WHERE state = '%s'%s AND run_at <> %s" % (t, s["scheduled"], ni, ff), "params": ni_p},
            "completionProbe": {"sql": "SELECT state FROM %s WHERE run_name = ? AND run_instance = ?" % t, "params": [name, inst]},
            "insertOneTime": {"sql": "INSERT INTO %s (run_name, run_instance, run_data, run_at, state) VALUES (?, ?, ?, %s, '%s')" % (t, fp, s["scheduled"]),
                              "params": [name, inst, {"type": "bytes", "value": "$data"}]},
            "cleanupOneTime": {"sql": "DELETE FROM %s WHERE run_name = ? AND run_instance = ?" % t, "params": [name, inst]},
            "recurringRows": {"sql": "SELECT DISTINCT run_name FROM %s WHERE state = '%s'" % (t, s["scheduled"]), "params": []},
            "nonTargetActivity": {"sql": "SELECT COUNT(*) FROM %s WHERE state IN ('%s','%s')%s AND run_at > ?" % (t, s["done"], s["err"], ni),
                                  "params": ni_p + [{"type": "timestamp", "value": "$epoch"}]},
        }
