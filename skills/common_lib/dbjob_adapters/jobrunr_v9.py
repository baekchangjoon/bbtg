"""JobRunr 9.x 어댑터 (spec §2.1 `jobrunr.recurring`, §2.5, §2.6, §4.1).

라이브러리 사실(9.0.1 소스 기준): 테이블 `<prefix>jobrunr_jobs`·`_recurring_jobs`·`_backgroundjobservers`·`_migrations`·
`_metadata`(접두는 단순 연결 — `ops.` 이면 스키마 한정), 상태 `StateName` 열거, 실패 이력은 `jobAsJson` 의 `FailedState`.
"""
from __future__ import annotations

import re
from typing import Optional

from common_lib.dbjob_adapters import base
from common_lib.dbjob_adapters.base import Capabilities, Schedule

_CRON_HELPERS = {                                   # org.jobrunr.scheduling.cron.Cron 의 인자 없는 정적 메서드
    "minutely": "* * * * *", "hourly": "0 * * * *", "daily": "0 0 * * *", "weekly": "0 0 * * 1",
    "monthly": "0 0 1 * *", "yearly": "0 0 1 1 *",
}


class JobRunrV9(base.DbJobAdapter):
    id = "jobrunr_v9"
    lib = "jobrunr"
    java_class = "JobRunr9Adapter"
    artifacts = ("org.jobrunr:jobrunr", "org.jobrunr:jobrunr-spring-boot-3-starter", "org.jobrunr:jobrunr-spring-boot-4-starter")
    jar_pattern = r"^jobrunr-(\d+\.\d+\.\d+)\.jar$"
    supported = ("9.0", "10.0")
    verified = ("9.0.1",)
    runtime_boot_majors = (3,)
    trigger_kinds = ("jobrunr.recurring",)
    signals = {
        "annotation": "Recurring",
        "job_annotation": "Job",
        "calls": ["scheduleRecurrently("],
        "imports": ["org.jobrunr."],
        "non_sql_storage": ["InMemoryStorageProvider", "MongoDBStorageProvider", "ElasticSearchStorageProvider", "RedisStorageProvider",
                            "JedisRedisStorageProvider", "LettuceRedisStorageProvider"],
    }
    prop_keys = {
        "server_enabled": "jobrunr.background-job-server.enabled",
        "poll_interval": "jobrunr.background-job-server.poll-interval-in-seconds",
        "default_retries": "jobrunr.jobs.default-number-of-retries",
        "retry_seed": "jobrunr.jobs.retry-back-off-time-seed",
        "table_prefix": "jobrunr.database.table-prefix",
        "skip_create": "jobrunr.database.skip-create",
        "datasource": "jobrunr.database.datasource",
        "dashboard": "jobrunr.dashboard.enabled",
        "usage_data": "jobrunr.miscellaneous.allow-anonymous-data-usage",
    }
    inject_runner = None
    FIRST_FAILURE_MARKER = "FailedState"
    POLL_SECONDS = 5                                # SQL 스토리지 최소 poll 간격(오버라이드 값과 같다)

    _CAPS = {
        "jobrunr.recurring": Capabilities(
            schedule="recurring", retriggerable_in_same_instance=False, supports_inject=False, data_writable={},
            trigger_steps=["await_row", "guard_original", "nudge"], completion_baseline="none",
            first_failure_marker=FIRST_FAILURE_MARKER, non_target_probe=True),
    }

    # 탐지 ─────────────────────────────────────────────────────────────
    def detect(self, classes, props, sched) -> list:
        files = base.java_files(classes)
        storage = self._non_sql_storage(files)
        out = []
        for jf in files:
            if not self._imports_present(jf):
                continue
            for m in jf.methods:
                attrs = base.annotation_args(m["annots"], self.signals["annotation"])
                if attrs is None or not attrs.get("id"):
                    continue
                raw = attrs.get("cron") if attrs.get("cron") is not None else attrs.get("interval")
                job = base.annotation_args(m["annots"], self.signals["job_annotation"]) or {}
                retries = job.get("retries")
                out.append(base.entry(self, jf, m["body_start"], id=attrs["id"], kind=self.trigger_kinds[0], method=m["name"],
                                      form="annotation", schedule=base.schedule_record(raw, attrs.get("zoneId")),
                                      start={"kind": "method", "method": m["name"], "params": [], "body": m["body"]},
                                      job_retries=int(retries) if retries and str(retries).isdigit() else None, unsupported=storage))
            for call in re.finditer(r"\b%s\s*\(" % re.escape(self.signals["calls"][0].rstrip("(")), jf.masked):
                args, _ = jf.call_args(call.end() - 1)
                rid = base.string_literal(args[0]) if args else None
                if len(args) < 3 or rid is None:
                    continue                            # id 가 리터럴이 아니면 정적 해석 불가 — 등재하지 않는다
                sch = base.string_literal(args[1])
                zone = None
                if len(args) >= 4:
                    z = re.search(r'ZoneId\s*\.\s*of\s*\(\s*"([^"]+)"', args[2])
                    zone = z.group(1) if z else None
                out.append(base.entry(self, jf, call.start(), id=rid, kind=self.trigger_kinds[0], form="dynamic",
                                      schedule=base.schedule_record(sch if sch is not None else args[1], zone),
                                      start=base.lambda_start(args[-1]), unsupported=storage))
        return out

    def _non_sql_storage(self, files) -> Optional[str]:
        for jf in files:
            m = re.search(r"\bnew\s+(%s)\s*\(" % "|".join(self.signals["non_sql_storage"]), jf.masked)
            if m:
                return "non_sql_storage: StorageProvider 빈 %s — SQL 스토리지가 아니라 DB 트리거 불가" % m.group(1)
        return None

    def parse_schedule(self, raw: str) -> Schedule:
        text = (raw or "").strip()
        if text == "-":
            return Schedule(kind="disabled")
        seconds = base.iso_duration_seconds(text) if text.upper().startswith("P") else base.java_duration_seconds(text)
        if seconds:
            return Schedule(kind="interval", period_s=seconds, immediate_initial=False, min_gap_s=seconds)
        helper = re.match(r"^(?:[\w.]*\.)?Cron\s*\.\s*(\w+)\s*\(\s*\)$", text)
        if helper and helper.group(1) in _CRON_HELPERS:
            text = _CRON_HELPERS[helper.group(1)]
        fields_ = text.split()
        if len(fields_) in (5, 6) and all(re.match(r"^[\w*?/,\-#]+$", f) for f in fields_):
            cron6 = ["0 " + text if len(fields_) == 5 else " ".join(fields_)]
            return Schedule(kind="cron", cron6=cron6, immediate_initial=False, min_gap_s=base.cron_min_gap(cron6))
        return Schedule(kind="unknown", min_gap_s=0)

    # SUT 인자 ─────────────────────────────────────────────────────────
    def overrides(self, entry: dict, role: str) -> list:
        self._check_role(role)
        k = self.prop_keys
        quiet = ["--%s=false" % k["dashboard"], "--%s=false" % k["usage_data"]]
        if role == "target":
            return ["--%s=true" % k["server_enabled"], "--%s=%d" % (k["poll_interval"], self.POLL_SECONDS),
                    "--%s=0" % k["default_retries"], "--%s=3600" % k["retry_seed"]] + quiet
        return self.disable_server_args() + quiet         # no_target·shared·inject: JobRunr 대상이 없는 SUT

    def disable_server_args(self) -> list:
        return ["--%s=false" % self.prop_keys["server_enabled"]]

    def target_schedule_override(self, sch: Optional[Schedule]) -> Optional[str]:
        if sch is None:
            return None
        return {"cron": "0 0 1 1 *", "interval": "P365D"}.get(sch.kind)

    # 저장소 ───────────────────────────────────────────────────────────
    def meta(self, props) -> dict:
        prefix = self._prop(props, self.prop_keys["table_prefix"]) or ""
        tables = {name: prefix + "jobrunr_" + suffix for name, suffix in
                  (("jobs", "jobs"), ("recurring", "recurring_jobs"), ("servers", "backgroundjobservers"),
                   ("migrations", "migrations"), ("metadata", "metadata"))}
        states = {"scheduled": "SCHEDULED", "enqueued": "ENQUEUED", "processing": "PROCESSING", "succeeded": "SUCCEEDED",
                  "failed": "FAILED", "deleted": "DELETED"}
        return self._base_meta(tables, states, None, self.POLL_SECONDS)

    def required_tables(self, meta: dict) -> list:
        return [meta["tables"][k] for k in ("jobs", "recurring", "servers")]

    def ddl(self, dialect: str, props, migrations: list) -> dict:
        m = self.meta(props)
        if not all(base.valid_identifier(t) for t in m["tables"].values()):
            return {"strategy": "unknown", "rendered": ""}
        if (self._prop(props, self.prop_keys["skip_create"]) or "").lower() == "true":
            jobs = m["tables"]["jobs"].split(".")[-1]
            pat = re.compile(r"create\s+table\s+(?:if\s+not\s+exists\s+)?[`\"]?(?:\w+[`\"]?\.[`\"]?)?%s[`\"]?(?![\w])" % re.escape(jobs), re.I)
            return {"strategy": "app_migration" if any(pat.search(t or "") for t in migrations or []) else "unknown", "rendered": ""}
        return {"strategy": "library_auto", "rendered": ""}

    def completion_state(self, kind: str, row, baseline, meta: dict = None) -> str:
        """completionProbe 행 (state, failed_once). 종단 상태 SUCCEEDED/FAILED 또는 FailedState 마커(재시도 대기로 돌아간 첫 실패)면 종단.
        미지원 kind 는 행보다 먼저 ValueError(Java interpret 와 같다)."""
        self.capabilities(kind)
        if not row:
            return "GONE"
        states = (meta or self.meta(None))["states"]
        state = str(row[0]).strip()
        if state == states["succeeded"]:
            return "DONE_OK"
        if state == states["failed"] or (len(row) > 1 and str(row[1]).strip() == "1"):
            return "DONE_ERR"
        return "GONE" if state == states["deleted"] else "PENDING"

    def encoding(self, entry: dict, beans, profiles) -> str:
        return "n/a"

    def sql_templates(self, meta: dict, keep: list) -> dict:
        base.check_tables(meta)
        j, s = meta["tables"]["jobs"], meta["states"]
        ni, ni_p = base.not_in("recurringJobId", keep)
        return {
            "targetRow": {"sql": "SELECT id, scheduledAt FROM %s WHERE recurringJobId = ? AND state = '%s'" % (j, s["scheduled"]),
                          "params": [{"type": "string", "value": "$id"}]},
            "nudge": {"sql": "UPDATE %s SET scheduledAt = %s WHERE id = ? AND state = '%s'" % (j, meta["far_past"], s["scheduled"]),
                      "params": [{"type": "string", "value": "$row"}]},
            "park": {"sql": "UPDATE %s SET scheduledAt = %s WHERE state = '%s' AND recurringJobId IS NOT NULL%s" % (j, meta["far_future"], s["scheduled"], ni),
                     "params": ni_p},
            "unparkedCount": {"sql": "SELECT COUNT(*) FROM %s WHERE state IN ('%s','%s','%s') AND recurringJobId IS NOT NULL%s AND scheduledAt <> %s"
                                     % (j, s["scheduled"], s["enqueued"], s["processing"], ni, meta["far_future"]), "params": ni_p},
            "completionProbe": {"sql": "SELECT state, CASE WHEN jobAsJson LIKE '%%%s%%' THEN 1 ELSE 0 END AS failed_once FROM %s WHERE id = ?"
                                       % (self.FIRST_FAILURE_MARKER, j), "params": [{"type": "string", "value": "$row"}]},
            "recurringRows": {"sql": "SELECT DISTINCT recurringJobId FROM %s WHERE recurringJobId IS NOT NULL AND state = '%s'" % (j, s["scheduled"]),
                              "params": []},
            "drainProbe": {"sql": "SELECT state, COUNT(*) FROM %s WHERE jobSignature LIKE ? AND recurringJobId IS NULL GROUP BY state" % j,
                           "params": [{"type": "string", "value": "$sig"}]},
            # 행 목록(id, recurringJobId, state) — DbJobEnv 가 주차 시 스냅샷과 비교한다: 새 행(주차 뒤 생성)·상태가 바뀐 행 = 위반,
            # 주차 전에 이미 끝난 행(변화 없음)은 위반 아님(Task 9 리뷰 판정 I-1)
            "nonTargetActivity": {"sql": "SELECT id, recurringJobId, state FROM %s WHERE recurringJobId IS NOT NULL%s" % (j, ni), "params": ni_p},
        }
