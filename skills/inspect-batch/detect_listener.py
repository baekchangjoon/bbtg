#!/usr/bin/env python3
"""@KafkaListener / @RabbitListener / @JmsListener / @SqsListener 진입점 정적 탐지 (spec §4.1, REQ-201~207·213).

소스 스캔·어노테이션 헬퍼는 detect_sched 모듈 객체(`sched`)를 인자로 받아 재사용한다 — tree-sitter 유무와 무관하게
같은 결과를 내기 위해서다. 설정값 해석은 common_lib.spring_props.PropSource(`props`)가 맡는다.

판정 필드(correlation·completion·isolation·competing_peers·fanout_peers·parallel_safety)는 이 모듈이 보수적 기본값을
채우고, 판정 단계(`judge`)가 덮어쓴다.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common_lib import entry_point  # noqa: E402
from common_lib.spring_props import placeholders  # noqa: E402

LAST_WARNINGS: list = []

_LISTENERS = ("KafkaListener", "RabbitListener", "JmsListener", "SqsListener")
_CLASS_LEVEL = {"KafkaListener": "KafkaHandler", "RabbitListener": "RabbitHandler"}
_BROKER = {"KafkaListener": "kafka", "RabbitListener": "rabbitmq", "JmsListener": "jms", "SqsListener": "sqs"}
_DEFAULT_FACTORY = {"kafka": "kafkaListenerContainerFactory", "rabbitmq": "rabbitListenerContainerFactory"}
_NON_PAYLOAD_TYPES = {"Acknowledgment", "Channel", "Consumer", "MessageHeaders", "ConsumerRecordMetadata", "KafkaConsumer"}
_DESER_FORMAT = {"JsonDeserializer": "json", "StringDeserializer": "string", "ByteArrayDeserializer": "bytes",
                 "BytesDeserializer": "bytes", "ByteBufferDeserializer": "bytes"}
_STATIC_ONLY_REASON = "런타임 미검증 — 이번 릴리스는 정적 탐지만"
_UNRESOLVED_REASON = "미해석 프로퍼티 %s — `--prop` 또는 `--spring-profile`로 지정"
_CONST_REASON = "상수 %s 미해석 — 리터럴 또는 `${…}` 프로퍼티로 지정"
_CONST_SOURCES: dict = {}       # 단순 클래스명 → 소스 (다른 클래스 static final String 상수 1단계 해석용, _context 가 채운다)


class Unresolved(str):
    """정적으로 해석하지 못한 상수 참조(원문). 목적지·group 해석은 이 값을 받으면 fail-closed 한다."""


def _other_class_const(raw: str):
    """`Owner.NAME` → Owner 소스의 `static final String NAME = "…";` 값 (1단계). 못 찾으면 None."""
    parts = raw.split(".")
    if len(parts) < 2 or not re.fullmatch(r"[A-Z_][A-Z0-9_]*", parts[-1]):
        return None
    src = _CONST_SOURCES.get(parts[-2])
    if src is None:
        return None
    m = re.search(r'\b(?:static\s+final|final\s+static)\s+String\s+%s\s*=\s*"((?:[^"\\]|\\.)*)"\s*;' % re.escape(parts[-1]), src)
    return m.group(1) if m else None


# ─── 어노테이션 값 파서 (배열·중첩 어노테이션·문자열 연결) ──────────────────────

def _split_plus(raw: str, sched) -> list:
    masked = sched._mask(raw)
    parts, depth, start = [], 0, 0
    for k, ch in enumerate(masked):
        if ch in "({[":
            depth += 1
        elif ch in ")}]":
            depth -= 1
        elif ch == "+" and depth == 0:
            parts.append(raw[start:k])
            start = k + 1
    parts.append(raw[start:])
    return [p.strip() for p in parts]


def _value(raw: str, cls, sched):
    """어노테이션 속성값 → str | list | dict(중첩 어노테이션, 키 "@" 에 이름)."""
    raw = raw.strip()
    if not raw:
        return ""
    if raw.startswith("@"):
        return _annot_dict(raw, cls, sched)
    if raw.startswith("{") and raw.endswith("}"):
        inner = raw[1:-1]
        return [_value(p, cls, sched) for p in sched._split_top(inner, sched._mask(inner)) if p.strip()]
    pieces = _split_plus(raw, sched)
    if len(pieces) > 1:
        values = [_value(p, cls, sched) for p in pieces]
        if any(isinstance(v, Unresolved) for v in values):
            return Unresolved(raw)
        return "".join(str(v) for v in values)
    if raw.startswith('"') and raw.endswith('"') and len(raw) >= 2:
        return raw[1:-1].replace('\\"', '"').replace("\\n", "\n")
    if raw in ("true", "false"):
        return raw
    if re.fullmatch(r"-?\d[\d_]*[LlDdFf]?|-?\d+\.\d+", raw):
        return raw.rstrip("LlDdFf").replace("_", "")
    if raw.endswith(".class"):
        return raw[:-len(".class")]
    value, unresolved = sched._attr_value(raw, cls)
    if not unresolved:
        return value
    other = _other_class_const(raw)
    return other if other is not None else Unresolved(raw)


def _annot_dict(annot: str, cls, sched) -> dict:
    out = {"@": sched._annot_name(annot)}
    args = sched._annot_args(annot)
    for part in sched._split_top(args, sched._mask(args)):
        if not part.strip():
            continue
        m = re.match(r"\s*(\w+)\s*=(?!=)(.*)$", part, re.S)
        if m:
            out[m.group(1)] = _value(m.group(2), cls, sched)
        else:
            out["value"] = _value(part, cls, sched)
    return out


def _strs(value) -> list:
    if value in (None, ""):
        return []
    if isinstance(value, list):
        out = []
        for v in value:
            out.extend(_strs(v))
        return out
    if isinstance(value, dict):
        return []
    return [value if isinstance(value, str) else str(value)]          # Unresolved 표식 보존


def _known(value, label: str, warnings: list):
    """미해석 상수(Unresolved)를 원문 문자열로 쓰지 않는다 — 경고하고 None."""
    if isinstance(value, Unresolved):
        warnings.append("%s 상수 %s 미해석 — 값을 알 수 없음(unknown 으로 취급)" % (label, value))
        return None
    return value


def _dicts(value) -> list:
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        return [v for v in value if isinstance(v, dict)]
    return []


def _annots_of(text: str, sched) -> list:
    """클래스 선언부 텍스트의 최상위 어노테이션 문자열 목록."""
    masked = sched._mask(text)
    out, pos = [], 0
    for m in re.finditer(r"@[\w.]+", masked):
        if m.start() < pos or masked.startswith("@interface", m.start()):
            continue
        end, k = m.end(), m.end()
        while k < len(masked) and masked[k].isspace():
            k += 1
        if masked[k:k + 1] == "(":
            end = sched._match(masked, k, "(", ")") + 1
        out.append(text[m.start():end])
        pos = end
    return out


# ─── 진입점 수집 ───────────────────────────────────────────────────────────────

def _collect(classes: list, sched) -> list:
    """[(cls, method, 어노테이션 이름, 속성 사전, class_level)] — 클래스 수준 리스너는 Handler 메서드마다 하나."""
    out = []
    for cls in classes:
        cls_annots = _annots_of(cls.annots, sched)
        cls_listener = next((a for a in cls_annots if sched._annot_name(a) in _CLASS_LEVEL), None)
        for m in cls.methods:
            annot = next((a for a in m["annotations"] if sched._annot_name(a) in _LISTENERS), None)
            if annot:
                out.append((cls, m, sched._annot_name(annot), _annot_dict(annot, cls, sched), False))
            elif cls_listener and sched._find_annot(m["annotations"], _CLASS_LEVEL[sched._annot_name(cls_listener)]):
                out.append((cls, m, sched._annot_name(cls_listener), _annot_dict(cls_listener, cls, sched), True))
    return out


def _beans(classes: list, sched) -> dict:
    """@Bean 메서드: 빈 이름 → (cls, method)."""
    out = {}
    for cls in classes:
        for m in cls.methods:
            bean = sched._find_annot(m["annotations"], "Bean")
            if not bean:
                continue
            attrs = _annot_dict(bean, cls, sched)
            names = _strs(attrs.get("name")) or _strs(attrs.get("value")) or [m["name"]]
            for n in names:
                out.setdefault(n, (cls, m))
    return out


# ─── 목적지·group ─────────────────────────────────────────────────────────────

def _resolve(raw: str, props, reasons: list):
    """플레이스홀더 해석 → (destination 형 사전). 미해석이면 name "unknown" + reasons 에 사유."""
    if isinstance(raw, Unresolved):
        reasons.append(_CONST_REASON % raw)
        return {"name": "unknown", "externalized": False, "property": None, "default": None, "source": None}
    raw = raw or ""
    phs = placeholders(raw)
    ph = phs[0] if phs else None
    externalized = bool(ph) or "#{" in raw
    value, source, missing = props.expand(raw)
    if missing:
        reasons.append(_UNRESOLVED_REASON % ", ".join(missing))
    return {"name": value if not missing else "unknown", "externalized": externalized,
            "property": ph[2] if ph else None, "default": ph[3] if ph else None,
            "source": source if externalized else "literal"}


def _kafka_properties(attrs: dict, props, warnings: list) -> dict:
    """@KafkaListener(properties = {"k=v", …}) → 사전 (값의 플레이스홀더는 해석; 실패 시 원문)."""
    out = {}
    for item in _strs(attrs.get("properties")):
        if isinstance(item, Unresolved):
            warnings.append("@KafkaListener(properties) 상수 %s 미해석 — group.id·auto.offset.reset 등을 정적으로 확인하지 못함" % item)
            continue
        for line in item.splitlines():
            line = line.strip()
            m = re.match(r"^([^=:\s]+)\s*[=:]\s*(.*)$", line)
            if m:
                value, _src, missing = props.expand(m.group(2).strip())
                out[m.group(1)] = m.group(2).strip() if missing else value     # 미해석 원문은 _group/판정이 경고한다
    return out


def _group(attrs: dict, kprops: dict, props, reasons: list, warnings: list) -> dict:
    cands = []
    if _strs(attrs.get("groupId")):
        cands.append((_strs(attrs["groupId"])[0], "groupId"))
    id_is_group = str(attrs.get("idIsGroup", "true")).lower() != "false"
    if id_is_group and _strs(attrs.get("id")):
        cands.append((_strs(attrs["id"])[0], "id"))
    if kprops.get("group.id"):
        cands.append((kprops["group.id"], "properties"))
    default_group, _src = props.get("spring.kafka.consumer.group-id")
    if default_group:
        cands.append((default_group, "consumer-group-id"))
    reset_raw = kprops.get("auto.offset.reset") or props.get("spring.kafka.consumer.auto-offset-reset")[0] or "latest"
    reset, _src, reset_missing = props.expand(reset_raw)
    if reset_missing:
        warnings.append("auto.offset.reset 미해석 프로퍼티 %s — auto_offset_reset=unknown(준비 게이트 판단 불가)" % ", ".join(reset_missing))
        reset = "unknown"
    if not cands:
        reasons.append("consumer group 미지정 — groupId/id/spring.kafka.consumer.group-id 가 없음")
        return {"id": "unknown", "source": None, "auto_offset_reset": reset}
    raw, source = cands[0]
    if isinstance(raw, Unresolved):
        reasons.append(_CONST_REASON % raw)
        return {"id": "unknown", "source": source, "auto_offset_reset": reset}
    value, _s, missing = props.expand(raw)
    if missing:
        reasons.append(_UNRESOLVED_REASON % ", ".join(missing))
    return {"id": value if not missing else "unknown", "source": source, "auto_offset_reset": reset}


# ─── Kafka 오류 처리 ───────────────────────────────────────────────────────────

def _call_args(body: str, start_regex: str, sched):
    """`new X(` 같은 호출의 인자 목록 (첫 매치). 없으면 None."""
    m = re.search(start_regex, body)
    if not m:
        return None
    masked = sched._mask(body)
    close = sched._match(masked, m.end() - 1, "(", ")")
    inner = body[m.end():close]
    return [p.strip() for p in sched._split_top(inner, sched._mask(inner)) if p.strip()]


def _num(text):
    m = re.fullmatch(r"\s*(\d[\d_]*)[LlDdFf]?\s*", text or "")
    return int(m.group(1).replace("_", "")) if m else None


def _backoff(body: str, sched):
    fixed = _call_args(body, r"new\s+FixedBackOff\s*\(", sched)
    if fixed is not None:
        interval = _num(fixed[0]) if fixed else 5000
        retries = _num(fixed[1]) if len(fixed) > 1 else None
        unlimited = len(fixed) > 1 and "UNLIMITED" in fixed[1]
        return {"kind": "fixed", "interval_ms": interval, "max_attempts": None if unlimited or retries is None else retries + 1}
    exp_max = _call_args(body, r"new\s+ExponentialBackOffWithMaxRetries\s*\(", sched)
    if exp_max is not None:
        init = re.search(r"setInitialInterval\s*\(\s*(\d+)", body)
        retries = _num(exp_max[0]) if exp_max else None
        return {"kind": "exponential", "interval_ms": int(init.group(1)) if init else 2000,
                "max_attempts": retries + 1 if retries is not None else None}
    exp = _call_args(body, r"new\s+ExponentialBackOff\s*\(", sched)
    if exp is not None:
        init = re.search(r"setInitialInterval\s*\(\s*(\d+)", body)
        interval = _num(exp[0]) if exp else (int(init.group(1)) if init else 2000)
        return {"kind": "exponential", "interval_ms": interval, "max_attempts": None}
    return None


def _handler_method(factory: str, beans: dict):
    """리스너 컨테이너에 적용되는 CommonErrorHandler 빈 메서드 (cls, method, source) 또는 None."""
    fac = beans.get(factory)
    if fac and "setCommonErrorHandler" in fac[1]["body"]:
        body = fac[1]["body"]
        if re.search(r"new\s+DefaultErrorHandler\s*\(", body):
            return fac[0], fac[1], "factory:%s" % factory
        ref = re.search(r"setCommonErrorHandler\s*\(\s*(\w+)", body)
        if ref and ref.group(1) in beans:
            c, m = beans[ref.group(1)]
            return c, m, "bean:%s" % ref.group(1)
        return None
    if fac and not re.search(r"\bconfigure\s*\(", fac[1]["body"]):
        return None                                  # 사용자 팩토리가 Boot configurer 를 쓰지 않으면 전역 빈이 붙지 않는다
    for name, (c, m) in beans.items():
        ret = re.sub(r"<.*>", "", m["ret"]).strip().split(".")[-1]
        if ret in ("DefaultErrorHandler", "CommonErrorHandler") or (ret == "Object" and "new DefaultErrorHandler" in m["body"]):
            return c, m, "bean:%s" % name
    return None


def _kafka_error_handling(method: dict, cls, topic: str, factory: str, beans: dict, sched, src_root: Path, warnings: list) -> dict:
    eh = {"handler": None, "source": None, "backoff": None, "dlt": None, "retryable_topic": None, "non_retryable": []}
    rt = sched._find_annot(method["annotations"], "RetryableTopic") or next(
        (a for a in _annots_of(cls.annots, sched) if sched._annot_name(a) == "RetryableTopic"), None)
    if rt:
        attrs = _annot_dict(rt, cls, sched)
        attempts_raw = _known(attrs.get("attempts", "3"), "@RetryableTopic(attempts)", warnings)
        attempts = _num(str(attempts_raw)) if attempts_raw is not None else None
        bo = (_dicts(attrs.get("backoff")) or [{}])[0]
        delay_raw = _known(bo.get("delay", bo.get("value", "1000")), "@Backoff(delay)", warnings)
        delay = (_num(str(delay_raw)) or 0) if delay_raw is not None else None
        dlt_suffix = _known(attrs.get("dltTopicSuffix", "-dlt"), "@RetryableTopic(dltTopicSuffix)", warnings)
        retry_suffix = _known(attrs.get("retryTopicSuffix", "-retry"), "@RetryableTopic(retryTopicSuffix)", warnings)
        eh.update({"handler": "RetryableTopic", "source": "annotation",
                   "backoff": {"kind": "exponential" if bo.get("multiplier") else "fixed", "interval_ms": delay, "max_attempts": attempts},
                   "retryable_topic": {"attempts": attempts, "backoff_ms": delay, "dlt_topic_suffix": dlt_suffix,
                                       "retry_topic_suffix": retry_suffix},
                   "dlt": {"topic": topic + dlt_suffix if dlt_suffix is not None and topic != "unknown" else "unknown"}})
        return eh
    found = _handler_method(factory, beans)
    if not found:
        eh.update({"handler": "DefaultErrorHandler", "source": "framework_default",
                   "backoff": {"kind": "fixed", "interval_ms": 0, "max_attempts": 10}})
        return eh
    hcls, hm, source = found
    body = hm["body"]
    eh["handler"] = "DefaultErrorHandler" if "DefaultErrorHandler" in body or "DefaultErrorHandler" in hm["ret"] else re.sub(r"<.*>", "", hm["ret"]).strip()
    eh["source"] = source
    eh["backoff"] = _backoff(body, sched)
    dlpr = _call_args(body, r"new\s+DeadLetterPublishingRecoverer\s*\(", sched)
    if dlpr is not None:
        if len(dlpr) == 1 and "->" not in dlpr[0]:
            eh["dlt"] = {"topic": "%s.DLT" % topic}
        else:
            eh["dlt"] = {"topic": "unknown"}
            warnings.append("DeadLetterPublishingRecoverer 목적지 리졸버(람다 등) — DLT 토픽을 정적으로 알 수 없음(dlt.topic=unknown)")
    for args in re.findall(r"addNotRetryableExceptions\s*\(([^;]*)\)", body):
        for simple in re.findall(r"([\w.]+)\s*\.\s*class", args):
            eh["non_retryable"].append(sched._detect._resolve_type(simple, hcls.jc, src_root))
    return eh


# ─── Rabbit route·오류 처리 ────────────────────────────────────────────────────

_EX_TYPES = {"Direct": "direct", "Topic": "topic", "Fanout": "fanout", "Headers": "headers"}


def _rabbit_decls(beans: dict, props) -> tuple:
    """@Bean Queue/Exchange/Binding 선언 → (queues{bean: {name, arguments}}, exchanges{bean: {name, type}}, bindings[])."""
    queues, exchanges, bindings = {}, {}, []

    def lit(text):
        value, _s, missing = props.expand(text)
        return text if missing else value

    for bean, (_cls, m) in beans.items():
        body = m["body"]
        q = re.search(r'new\s+Queue\s*\(\s*"([^"]+)"', body) or re.search(r'QueueBuilder\s*\.\s*(?:non)?[dD]urable\s*\(\s*"([^"]+)"', body)
        if q:
            args = {}
            dlx = re.search(r'\.deadLetterExchange\s*\(\s*"([^"]*)"', body)
            dlk = re.search(r'\.deadLetterRoutingKey\s*\(\s*"([^"]*)"', body)
            if dlx:
                args["x-dead-letter-exchange"] = lit(dlx.group(1))
            if dlk:
                args["x-dead-letter-routing-key"] = lit(dlk.group(1))
            for k, v in re.findall(r'(?:withArgument|put)\s*\(\s*"(x-[\w-]+)"\s*,\s*"([^"]*)"', body):
                args[k] = lit(v)
            queues[bean] = {"name": lit(q.group(1)), "arguments": args}
        e = re.search(r'new\s+(Direct|Topic|Fanout|Headers)Exchange\s*\(\s*"([^"]+)"', body)
        eb = re.search(r'ExchangeBuilder\s*\.\s*(direct|topic|fanout|headers)Exchange\s*\(\s*"([^"]+)"', body)
        if e:
            exchanges[bean] = {"name": lit(e.group(2)), "type": _EX_TYPES[e.group(1)]}
        elif eb:
            exchanges[bean] = {"name": lit(eb.group(2)), "type": eb.group(1)}
        for b in re.finditer(r'BindingBuilder\s*\.\s*bind\s*\(\s*(\w+)\s*(?:\(\s*\))?\s*\)\s*\.\s*to\s*\(\s*(\w+)\s*(?:\(\s*\))?\s*\)'
                             r'(?:\s*\.\s*with\s*\(\s*"([^"]*)"\s*\))?', body):
            bindings.append({"queue": b.group(1), "exchange": b.group(2), "key": lit(b.group(3)) if b.group(3) is not None else ""})
        for b in re.finditer(r'new\s+Binding\s*\(\s*"([^"]+)"\s*,\s*[\w.]*QUEUE\s*,\s*"([^"]+)"\s*,\s*"([^"]*)"', body):
            bindings.append({"queue_name": lit(b.group(1)), "exchange_name": lit(b.group(2)), "key": lit(b.group(3))})
    return queues, exchanges, bindings


def _route(exchange: str, ex_type: str, key: str, queue) -> dict:
    return {"vhost": "/", "exchange": exchange, "exchange_type": ex_type, "routing_key": key, "queue": queue, "binding_arguments": {}}


def _rabbit_input(attrs: dict, props, reasons: list, warnings: list) -> tuple:
    """→ (destination 사전, routes.input, queue_arguments)."""
    bindings = _dicts(attrs.get("bindings"))
    if bindings:
        if len(bindings) > 1:
            warnings.append("@RabbitListener bindings %d개 — 첫 바인딩만 입력 route 로 사용" % len(bindings))
        b = bindings[0]
        qd = (_dicts(b.get("value")) or [{}])[0]
        dest = _resolve((_strs(qd.get("value")) or _strs(qd.get("name")) or [""])[0], props, reasons)
        if dest["name"] == "":
            reasons.append("익명 큐(@Queue 이름 없음) — 큐 이름을 정적으로 알 수 없음")
            dest["name"] = "unknown"
        ex = (_dicts(b.get("exchange")) or [{}])[0]
        ex_name = _resolve((_strs(ex.get("value")) or _strs(ex.get("name")) or [""])[0], props, reasons)["name"]
        ex_type = (_strs(ex.get("type")) or ["direct"])[0].split(".")[-1].lower()
        keys = _strs(b.get("key"))
        key = _resolve(keys[0], props, reasons)["name"] if keys else ""
        route = _route(ex_name, ex_type, key, dest["name"])
        route["binding_arguments"] = {str(a.get("name")): a.get("value") for a in _dicts(b.get("arguments"))}
        qargs = {}
        for a in _dicts(qd.get("arguments")):
            value, _s, missing = props.expand(str(a.get("value", "")))
            qargs[str(a.get("name"))] = str(a.get("value", "")) if missing else value
        return dest, route, qargs
    declared = _dicts(attrs.get("queuesToDeclare"))
    names = [(_strs(q.get("value")) or _strs(q.get("name")) or [""])[0] for q in declared] or _strs(attrs.get("queues"))
    qargs = {}
    for q in declared[:1]:
        for a in _dicts(q.get("arguments")):
            qargs[str(a.get("name"))] = str(a.get("value", ""))
    if len(names) > 1:
        warnings.append("@RabbitListener 큐 %d개 — 첫 큐만 입력 route 로 사용" % len(names))
    if not names:
        reasons.append("@RabbitListener 큐 미지정(queues/queuesToDeclare/bindings 없음)")
        dest = {"name": "unknown", "externalized": False, "property": None, "default": None, "source": None}
    else:
        dest = _resolve(names[0], props, reasons)
    return dest, _route("", "direct", dest["name"], dest["name"]), qargs


def _rabbit_dlq(queue: str, qargs: dict, input_key: str, decls: tuple, warnings: list):
    queues, exchanges, bindings = decls
    args = dict(qargs)
    for q in queues.values():                       # @Bean Queue 선언의 인자도 합친다(어노테이션 인자 우선)
        if q["name"] == queue:
            for k, v in q["arguments"].items():
                args.setdefault(k, v)
    dlx = args.get("x-dead-letter-exchange")
    if dlx is None:
        return None, args
    key = args.get("x-dead-letter-routing-key", input_key)
    ex_type = next((e["type"] for e in exchanges.values() if e["name"] == dlx), None)
    dlq_queue = None
    for b in bindings:
        ex_name = b.get("exchange_name") or (exchanges.get(b.get("exchange")) or {}).get("name")
        q_name = b.get("queue_name") or (queues.get(b.get("queue")) or {}).get("name")
        if ex_name == dlx and (b["key"] == key or ex_type == "fanout"):
            dlq_queue = q_name
            break
    if dlq_queue is None:
        warnings.append("DLX %s 의 DLQ 큐 바인딩을 찾지 못함 — routes.dlq.queue=null" % dlx)
    if ex_type is None:
        warnings.append("DLX %s 의 Exchange 빈을 찾지 못함 — exchange_type=direct 로 가정" % dlx)
    route = _route(dlx, ex_type or "direct", key, dlq_queue)
    unresolved = [v for v in (dlx, key, dlq_queue) if isinstance(v, str) and ("${" in v or "#{" in v)]
    if unresolved:
        warnings.append("DLQ route 미해석 값 %s — DLQ 관측 미지원(observe=unsupported)" % ", ".join(unresolved))
        route["observe"] = "unsupported"
    return route, args


def _rabbit_retry(factory: str, beans: dict, props) -> dict:
    fac = beans.get(factory)
    if fac and "RetryInterceptorBuilder" in fac[1]["body"]:
        body = fac[1]["body"]
        ma = re.search(r"\.maxAttempts\s*\(\s*(\d+)\s*\)", body)
        rec = re.search(r"\.recoverer\s*\(\s*new\s+(\w+)", body)
        return {"max_attempts": int(ma.group(1)) if ma else 3, "recoverer": rec.group(1) if rec else "RejectAndDontRequeueRecoverer",
                "stateful": bool(re.search(r"\.stateful\s*\(", body)), "source": "factory:%s" % factory}
    if fac and not re.search(r"\bconfigure\s*\(", fac[1]["body"]):
        return None
    enabled, _src = props.get("spring.rabbitmq.listener.simple.retry.enabled")
    if str(enabled).lower() != "true":
        return None
    attempts, _src = props.get("spring.rabbitmq.listener.simple.retry.max-attempts")
    return {"max_attempts": _num(attempts) or 3, "recoverer": "RejectAndDontRequeueRecoverer",
            "stateful": str(props.get("spring.rabbitmq.listener.simple.retry.stateless")[0]).lower() == "false", "source": "properties"}


# ─── 페이로드·직렬화·회신 ─────────────────────────────────────────────────────

def _type_args(typ: str) -> list:
    m = re.match(r"^[\w.]+\s*<(.*)>\s*$", typ.strip(), re.S)
    if not m:
        return []
    parts, depth, start, inner = [], 0, 0, m.group(1)
    for k, ch in enumerate(inner):
        depth += (ch == "<") - (ch == ">")
        if ch == "," and depth == 0:
            parts.append(inner[start:k].strip())
            start = k + 1
    parts.append(inner[start:].strip())
    return parts


def _base(typ: str) -> str:
    return re.sub(r"<.*>", "", typ or "").strip().split(".")[-1]


def _type_fields(simple: str, text: str, sched) -> list:
    """소스 텍스트에서 record 컴포넌트 또는 클래스의 인스턴스 필드 [{name, java_type}]."""
    masked = sched._mask(text)
    rec = re.search(r"\brecord\s+%s\s*(?:<[^>]*>)?\s*\(" % re.escape(simple), masked)
    if rec:
        close = sched._match(masked, rec.end() - 1, "(", ")")
        params = sched._parse_params(text[rec.end():close], masked[rec.end():close])
        return [{"name": p["name"], "java_type": _short(p["type"])} for p in params]
    cm = re.search(r"\bclass\s+%s\b" % re.escape(simple), masked)
    if not cm:
        return []
    brace = masked.find("{", cm.end())
    end = sched._match(masked, brace, "{", "}")
    body_src, body_masked = text[brace + 1:end], masked[brace + 1:end]
    flat, depth = [], 0                                # 중첩 블록(메서드 본문·내부 클래스)을 ';' 로 대체
    for ch_src, ch in zip(body_src, body_masked):
        if ch == "{":
            depth += 1
            if depth == 1:
                flat.append(";")
            continue
        if ch == "}":
            depth -= 1
            continue
        if depth == 0:
            flat.append(ch_src)
    out = []
    for stmt in "".join(flat).split(";"):
        stmt = re.sub(r"@[\w.]+(?:\s*\([^)]*\))?", " ", stmt).split("=")[0].strip()
        if not stmt or "(" in stmt or re.search(r"\b(static|class|interface|enum|record|return)\b", stmt):
            continue
        tokens = [t for t in re.sub(r"\b(private|protected|public|final|transient|volatile)\b", " ", stmt).split() if t]
        if len(tokens) >= 2 and re.fullmatch(r"\w+", tokens[-1]):
            out.append({"name": tokens[-1], "java_type": _short(" ".join(tokens[:-1]))})
    return out


def _short(typ: str) -> str:
    typ = typ.strip()
    m = re.match(r"^([\w.]+)(.*)$", typ, re.S)
    return (m.group(1).split(".")[-1] + m.group(2)).strip() if m else typ


def _payload(method: dict, cls, broker: str, sched, src_root: Path) -> dict:
    params = method["params"]
    chosen = next((p for p in params if any(sched._annot_name(a) == "Payload" for a in p["annotations"])), None)
    if chosen is None:
        for p in params:
            if any(sched._annot_name(a) in ("Header", "Headers") for a in p["annotations"]):
                continue
            if _base(p["type"]) in _NON_PAYLOAD_TYPES:
                continue
            chosen = p
            break
    if chosen is None:
        return {"type": None, "param": None, "fields": []}
    typ = chosen["type"].strip()
    base = _base(typ)
    args = _type_args(typ)
    if base == "ConsumerRecord" and args:
        typ = args[-1]
    elif base == "Message":
        typ = args[0] if args else "String"           # AMQP Message·raw Message 는 본문 문자열로 취급
    if _type_args(typ) or typ.endswith("]"):
        return {"type": typ, "param": chosen["name"], "fields": []}   # List<…>·배열 등은 그대로 기록(판정 단계가 본다)
    fqn, fields = fields_for(typ, cls, sched, src_root)
    return {"type": fqn, "param": chosen["name"], "fields": fields}


def fields_for(typ: str, cls, sched, src_root: Path) -> tuple:
    """타입 이름 → (FQN, [{name, java_type}]). 소스 파일 또는 리스너 클래스 안의 중첩 타입에서 찾는다."""
    fqn = sched._detect._resolve_type(typ, cls.jc, src_root)
    simple = fqn.split(".")[-1]
    path = src_root / (fqn.replace(".", "/") + ".java") if "." in fqn else None
    if path is not None and path.exists():
        return fqn, _type_fields(simple, path.read_text(encoding="utf-8", errors="replace"), sched)
    if re.search(r"\b(?:record|class)\s+%s\b" % re.escape(simple), cls.src):
        return "%s.%s" % (cls.fqn, simple), _type_fields(simple, cls.src, sched)   # 리스너 클래스 안의 중첩 타입
    return fqn, []


def _kafka_serialization(kprops: dict, props, payload: dict, beans: dict) -> dict:
    def cprop(key):
        return kprops.get(key) or props.get("spring.kafka.consumer.properties." + key)[0] or props.get("spring.kafka.properties." + key)[0]

    vd = kprops.get("value.deserializer") or props.get("spring.kafka.consumer.value-deserializer")[0]
    if not vd:
        for _c, m in beans.values():
            hit = re.search(r"VALUE_DESERIALIZER_CLASS_CONFIG\s*,\s*([\w.]+)\s*\.\s*class", m["body"])
            if hit:
                vd = hit.group(1)
                break
    simple = (vd or "StringDeserializer").split(".")[-1]
    ehd = simple == "ErrorHandlingDeserializer"
    effective = simple
    if ehd:
        delegate = cprop("spring.deserializer.value.delegate.class")
        effective = delegate.split(".")[-1] if delegate else "unknown"
    fmt = _DESER_FORMAT.get(effective, "unknown")
    default_type = cprop("spring.json.value.default.type")
    use_headers = str(cprop("spring.json.use.type.headers") or "true").lower() != "false"
    type_header = None
    if fmt == "json" and not default_type and use_headers and payload.get("type") and "." in payload["type"]:
        type_header = payload["type"]
    return {"format": fmt, "type_header": type_header, "error_handling_deserializer": ehd, "deserializer": effective,
            "default_type": default_type, "type_headers": use_headers, "trusted_packages": cprop("spring.json.trusted.packages")}


def _rabbit_serialization(beans: dict, factory: str) -> dict:
    converter = None
    for _c, m in beans.values():
        if re.search(r"new\s+Jackson2JsonMessageConverter\s*\(", m["body"]):
            converter = "Jackson2JsonMessageConverter"
            break
    return {"format": "json" if converter else "string", "type_header": None, "error_handling_deserializer": False,
            "converter": converter}


def _reply(method: dict, cls, broker: str, props, sched, warnings: list):
    send = sched._find_annot(method["annotations"], "SendTo")
    if not send:
        return None, None
    values = _strs(_annot_dict(send, cls, sched).get("value"))
    if not values:
        warnings.append("@SendTo 값 없음 — 요청의 replyTo 헤더로 회신(관측 미지원)")
        return {"destination": None}, ({"observe": "unsupported"} if broker == "rabbitmq" else None)
    if isinstance(values[0], Unresolved):
        warnings.append("@SendTo 상수 %s 미해석 — 회신 관측 미지원" % values[0])
        return {"destination": None, "observe": "unsupported"}, ({"observe": "unsupported"} if broker == "rabbitmq" else None)
    value, _s, missing = props.expand(values[0])
    if missing:
        warnings.append("@SendTo 미해석 프로퍼티 %s — 회신 관측 미지원(observe=unsupported)" % ", ".join(missing))
        route = _route("", None, values[0], None) if broker == "rabbitmq" else None
        if route is not None:
            route["observe"] = "unsupported"
        return {"destination": values[0], "observe": "unsupported"}, route
    dest = value
    if broker != "rabbitmq":
        return {"destination": dest}, None
    if "/" in dest and not dest.startswith("!{"):
        ex, _sep, key = dest.partition("/")
        return {"destination": dest}, _route(ex, None, key, None)
    warnings.append('@SendTo("%s") 기본 exchange 회신 — 관측 미지원(기본 exchange 에는 관측 큐를 바인딩할 수 없음)' % dest)
    route = _route("", "direct", dest, dest)
    route["observe"] = "unsupported"
    return {"destination": dest}, route


# ─── 진입점 조립 ───────────────────────────────────────────────────────────────

def _signature_flags(cls, method: dict, sched) -> dict:
    return {"class": cls.fqn, "method": method["name"], "signature": method["signature"],
            "async": bool(sched._find_annot(method["annotations"], "Async") or re.search(r"@Async\b", cls.annots)),
            "transactional": bool(sched._find_annot(method["annotations"], "Transactional") or re.search(r"@Transactional\b", cls.annots))}


def _static_only(cls, method: dict, name: str, attrs: dict, props) -> dict:
    """JMS / SQS: 정적 등재만 (generation unsupported, runtime_verified false)."""
    raw = (_strs(attrs.get("destination")) or _strs(attrs.get("value")) or _strs(attrs.get("queueNames")) or [""])[0]
    dest = _resolve(raw, props, [])
    if dest["name"] == "unknown":
        dest["name"] = raw
    return {"broker": _BROKER[name], "destination": dest, "generation": "unsupported", "generation_reasons": [_STATIC_ONLY_REASON],
            "runtime_verified": False}


def _base_entry(item: tuple, ctx: dict) -> dict:
    """탐지 필드(판정 전). ctx: {classes, beans, sched, props, src_root, decls}."""
    cls, method, annot_name, attrs, class_level = item
    sched, props, beans, src_root = ctx["sched"], ctx["props"], ctx["beans"], ctx["src_root"]
    warnings, reasons = [], []
    full = "%s#%s" % (cls.fqn, method["name"])
    entry = {"kind": "message_listener", "name": full, "source_file": str(cls.path),
             "file_stem": entry_point.listener_file_stem(cls.name, method["name"]),
             "pascal_name": sched._pascal(entry_point.listener_file_stem(cls.name, method["name"])),
             "broker": _BROKER[annot_name], "class_level": class_level}
    if annot_name in ("JmsListener", "SqsListener"):
        entry.update(_static_only(cls, method, annot_name, attrs, props))
        entry.update({"start_method": _signature_flags(cls, method, sched), "warnings": []})
        return entry
    broker = entry["broker"]
    factory = (_strs(attrs.get("containerFactory")) or [_DEFAULT_FACTORY[broker]])[0]
    fac = beans.get(factory)
    fac_body = fac[1]["body"] if fac else ""
    concurrency_raw = _known((_strs(attrs.get("concurrency")) or [None])[0], "concurrency", warnings)
    concurrency = props.expand(concurrency_raw)[0] if concurrency_raw else None
    container = {"id": (_strs(attrs.get("id")) or [None])[0], "factory": factory,
                 "concurrency": _num(concurrency) if concurrency else None,
                 "auto_startup": _known((_strs(attrs.get("autoStartup")) or [None])[0], "autoStartup", warnings)}
    payload = _payload(method, cls, broker, sched, src_root)
    reply, reply_route = _reply(method, cls, broker, props, sched, warnings)
    if broker == "kafka":
        kprops = _kafka_properties(attrs, props, warnings)
        if attrs.get("topicPattern") not in (None, ""):
            reasons.append("topicPattern 구독 — 이번 릴리스 미지원")
        if attrs.get("topicPartitions") not in (None, "", []):
            reasons.append("topicPartitions 수동 할당 — 이번 릴리스 미지원")
        topics = _strs(attrs.get("topics"))
        if topics:
            dest = _resolve(topics[0], props, reasons)
            dest["extra_topics"] = [_resolve(t, props, reasons)["name"] for t in topics[1:]]
        else:
            if not reasons:
                reasons.append("topics 미지정")
            dest = {"name": "unknown", "externalized": False, "property": None, "default": None, "source": None, "extra_topics": []}
        ack = re.search(r"setAckMode\s*\(\s*(?:[\w.]*\.)?AckMode\.(\w+)", fac_body)
        container["ack_mode"] = ack.group(1) if ack else (str(props.get("spring.kafka.listener.ack-mode")[0] or "BATCH").upper())
        entry.update({"destination": dest, "rabbit": None, "group": _group(attrs, kprops, props, reasons, warnings),
                      "consumer_properties": kprops,
                      "serialization": _kafka_serialization(kprops, props, payload, beans),
                      "error_handling": _kafka_error_handling(method, cls, dest["name"], factory, beans, sched, src_root, warnings)})
    else:
        dest, route_in, qargs = _rabbit_input(attrs, props, reasons, warnings)
        dlq, qargs = _rabbit_dlq(dest["name"], qargs, route_in["routing_key"], ctx["decls"], warnings)
        ack_attr = (_strs(attrs.get("ackMode")) or [None])[0]
        ack_fac = re.search(r"setAcknowledgeMode\s*\(\s*(?:[\w.]*\.)?AcknowledgeMode\.(\w+)", fac_body)
        ack_mode = (props.expand(ack_attr)[0] if ack_attr else None) or (ack_fac.group(1) if ack_fac else None) \
            or props.get("spring.rabbitmq.listener.simple.acknowledge-mode")[0] or "AUTO"
        if isinstance(ack_attr, Unresolved):
            _known(ack_attr, "@RabbitListener(ackMode)", warnings)
            ack_mode = "UNKNOWN"
        elif ack_attr and props.expand(ack_attr)[2]:
            warnings.append("@RabbitListener(ackMode) 미해석 프로퍼티 %s — unknown" % ", ".join(props.expand(ack_attr)[2]))
            ack_mode = "UNKNOWN"
        container["ack_mode"] = str(ack_mode).upper()
        retry = _rabbit_retry(factory, beans, props)
        entry.update({"destination": dest, "group": None,
                      "rabbit": {"routes": {"input": route_in, "dlq": dlq, "reply": reply_route}, "queue_arguments": qargs,
                                 "ack_mode": container["ack_mode"]},
                      "serialization": _rabbit_serialization(beans, factory),
                      "error_handling": {"handler": "RetryInterceptor" if retry else None, "source": (retry or {}).get("source"),
                                         "retry": retry, "dlq": dlq, "backoff": None, "dlt": None, "retryable_topic": None, "non_retryable": []}})
    entry.update({"container": container, "start_method": _signature_flags(cls, method, sched), "payload": payload, "reply": reply,
                  "generation": "unsupported" if reasons else "supported", "generation_reasons": _dedupe(reasons),
                  "runtime_verified": True, "warnings": _dedupe(warnings + reasons)})
    return entry


def _dedupe(items: list) -> list:
    return list(dict.fromkeys(items))


def _defaults(entry: dict, isolation) -> dict:
    """판정 단계 전 보수적 기본값 (judge 가 덮어쓴다)."""
    entry.setdefault("correlation", {"mode": "uncertain", "field": None, "candidates": [], "numeric_fields": [],
                                     "reason": "상관 판정 전 — 보수적 기본값"})
    entry.setdefault("completion", {"mode": "offset_commit", "reason": None})
    entry.setdefault("isolation", {"mode": isolation or "serialized", "forced": isolation, "pending_choice": isolation is None})
    entry.setdefault("competing_peers", [])
    entry.setdefault("fanout_peers", [])
    return entry


def _judge_module():
    """판정 모듈 — cli 가 `_load("listener_judge")` 로 먼저 올려 두면 그것을, 아니면 같은 디렉터리에서 읽는다."""
    mod = sys.modules.get("ib_listener_judge")
    if mod is None:
        import importlib.util
        spec = importlib.util.spec_from_file_location("ib_listener_judge", Path(__file__).resolve().parent / "listener_judge.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules["ib_listener_judge"] = mod
        spec.loader.exec_module(mod)
    return mod


def _context(src_root: Path, parser, root, sched, props, build: str = "", project=None) -> dict:
    classes = sched._index(src_root, parser)
    _CONST_SOURCES.clear()
    _CONST_SOURCES.update({c.name: c.src for c in classes})
    beans = _beans(classes, sched)
    return {"classes": classes, "beans": beans, "sched": sched, "props": props, "src_root": src_root, "root": Path(root),
            "decls": _rabbit_decls(beans, props), "build": build, "project": project}


def _judged(ctx: dict, forced=None, only=None) -> list:
    """모든 리스너의 탐지 entry 를 만든 뒤 판정한다 → [(item, entry)]. only 가 있으면 그 item 만 판정."""
    judge = _judge_module()
    items = _collect(ctx["classes"], ctx["sched"])
    bases = [(it, _base_entry(it, ctx)) for it in items]
    jctx = dict(ctx, dl=sys.modules[__name__], all_listeners=[e for _it, e in bases], startup=judge.load_startup(ctx["root"]),
                ddl_columns=judge.ddl_columns(ctx["root"]), forced=forced)
    out = []
    for it, entry in bases:
        if only is not None and (it[0].fqn, it[1]["name"]) != (only[0].fqn, only[1]["name"]):
            continue
        _defaults(entry, forced)
        out.append((it, judge.judge(entry, dict(jctx, cls=it[0], method=it[1]))))
    return out


def _row(entry: dict) -> dict:
    return {"kind": "message_listener", "name": entry["name"], "broker": entry["broker"],
            "destination": (entry.get("destination") or {}).get("name"),
            "isolation.mode": (entry.get("isolation") or {}).get("mode"), "completion.mode": (entry.get("completion") or {}).get("mode"),
            "runtime_verified": entry["runtime_verified"], "generation": entry["generation"],
            "generation_reasons": entry.get("generation_reasons", []), "source_file": entry["source_file"]}


# ─── 공개 API ──────────────────────────────────────────────────────────────────

def scan_listeners(src_root: Path, parser, root, sched, props, project=None) -> list:
    """`--list` 행: 메시지 리스너 진입점 (kind, name, broker, destination, isolation.mode, completion.mode, runtime_verified, generation).
    리스너별 경고는 LAST_WARNINGS 에 `<Class#method>: <경고>` 로 모은다."""
    LAST_WARNINGS.clear()
    ctx = _context(src_root, parser, root, sched, props, project=project)
    rows, by_text = [], {}
    for _it, entry in _judged(ctx):
        rows.append(_row(entry))
        for w in entry.get("warnings") or []:
            by_text.setdefault(w, []).append(entry["name"].split(".")[-1])
    for text, names in by_text.items():                 # 같은 경고는 한 줄로 묶는다(진입점이 많으면 개수만)
        names = _dedupe(names)
        if len(names) == 1:
            LAST_WARNINGS.append("%s: %s" % (names[0], text))
        else:
            LAST_WARNINGS.append("%s — 대상 %d건: %s" % (text, len(names), ", ".join(names) if len(names) <= 5 else ", ".join(names[:5]) + ", …"))
    rows += _judge_module().extra_rows(ctx["classes"], props, sched)
    return rows


def analyze_listener(name: str, src_root: Path, parser, build: str, root, sched, props, isolation=None, project=None) -> dict:
    """`--listener <FQN#method>` batch-map (spec §4.1). 강제 격리값을 받아들일 수 없으면 listener_judge.IsolationRejected."""
    fqn, _hash, method_name = name.partition("#")
    ctx = _context(src_root, parser, root, sched, props, build, project)
    items = _collect(ctx["classes"], sched)
    item = next((it for it in items if (it[0].fqn == fqn or it[0].name == fqn) and it[1]["name"] == method_name), None)
    if item is None:
        raise sched._detect.JobNotFound("Message listener not found: %s" % name)
    _it, entry = _judged(ctx, forced=isolation, only=item)[0]
    others = [it for it in items if it is not item]
    coexisting = [{"kind": "message_listener", "name": "%s#%s" % (it[0].fqn, it[1]["name"]), "broker": _BROKER[it[2]]} for it in others]
    sched_entries, _internals = sched._coexisting_scheduled(ctx["classes"], None)
    entry["coexisting"] = coexisting + sched_entries + sched._batch_job_entries(ctx["classes"])
    entry["external_isolation"] = {"mode": "pending", "url_properties": [], "source": None}
    if "parallel_safety" not in entry:          # JMS/SQS: 판정 없음 — 테이블만 기록
        entry["parallel_safety"] = {"verdict": "shared_scan", "partition_keys": [], "reasons": ["정적 탐지 전용 진입점"], "override": None,
                                    "tables": sched._method_tables(item[0], item[1], ctx["classes"], src_root)}
    return entry
