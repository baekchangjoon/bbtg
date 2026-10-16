#!/usr/bin/env python3
"""inspect-batch 셀프테스트 (REQ-002~010). 실행: python3 skills/inspect-batch/selftest.py"""
from __future__ import annotations
import importlib.util
import sys
import tempfile
from pathlib import Path

_SKILL = Path(__file__).resolve().parent
sys.path.insert(0, str(_SKILL.parent))
from common_lib.source_parser import JavaParser  # noqa: E402


def _load(name):
    spec = importlib.util.spec_from_file_location("ib_" + name, _SKILL / (name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ib_" + name] = mod
    spec.loader.exec_module(mod)
    return mod


safety = _load("safety")
detect = _load("detect")
_results = []


def check(name, actual, expected):
    _results.append((name, actual == expected, actual, expected))


def _src_root(files: dict) -> Path:
    root = Path(tempfile.mkdtemp()) / "src" / "main" / "java"
    for rel, body in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    return root


PARSER = JavaParser()
BUILD = "<artifactId>spring-batch-core</artifactId><version>5.1.2</version>"

JOB_BASIC = '''package a;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.Step;
import org.springframework.batch.core.repository.JobRepository;
import org.springframework.batch.core.job.builder.JobBuilder;
import org.springframework.batch.core.step.builder.StepBuilder;
import org.springframework.batch.core.job.DefaultJobParametersValidator;
import org.springframework.batch.core.configuration.annotation.StepScope;
import org.springframework.batch.item.database.JdbcCursorItemReader;
import org.springframework.batch.item.database.JdbcBatchItemWriter;
import org.springframework.batch.item.database.builder.JdbcCursorItemReaderBuilder;
import org.springframework.batch.item.database.builder.JdbcBatchItemWriterBuilder;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.transaction.PlatformTransactionManager;
import javax.sql.DataSource;
@Configuration
public class JobCfg {
  @Bean
  public Job settleJobBean(JobRepository r, Step s) {
    return new JobBuilder("daily-settlement.v2", r)
        .validator(new DefaultJobParametersValidator(new String[]{"partnerId"}, new String[]{"bbtg.tid"}))
        .start(s).build();
  }
  @Bean
  public Step s(JobRepository r, PlatformTransactionManager tx, JdbcCursorItemReader<Order> rd, Proc p, JdbcBatchItemWriter<Order> w) {
    return new StepBuilder("s", r).<Order, Order>chunk(100, tx).reader(rd).processor(p).writer(w)
        .faultTolerant().skip(RateEx.class).skipLimit(10).build();
  }
  @Bean
  @StepScope
  public JdbcCursorItemReader<Order> rd(DataSource ds, @Value("#{jobParameters['partnerId']}") String partnerId) {
    return new JdbcCursorItemReaderBuilder<Order>().name("rd").dataSource(ds)
        .sql("SELECT ORDER_ID FROM ORDERS WHERE PARTNER_ID = ? AND STATUS = 'PAID'")
        .preparedStatementSetter(ps -> ps.setString(1, partnerId)).build();
  }
  @Bean
  public JdbcBatchItemWriter<Order> w(DataSource ds) {
    return new JdbcBatchItemWriterBuilder<Order>().dataSource(ds)
        .sql("INSERT INTO SETTLEMENT (ORDER_ID) VALUES (:orderId)").build();
  }
}
'''
PROC = '''package a;
import org.springframework.batch.item.ItemProcessor;
import org.springframework.stereotype.Component;
@Component
public class Proc implements ItemProcessor<Order, Order> { public Order process(Order item) { return item; } }
'''
ORDER = 'package a; public class Order { private String orderId; public String getOrderId() { return orderId; } }'
RATEEX = 'package a; public class RateEx extends RuntimeException {}'
BASE = {"a/Proc.java": PROC, "a/Order.java": ORDER, "a/RateEx.java": RATEEX}


def _job(cfg_src, extra=None):
    files = dict(BASE)
    files["a/JobCfg.java"] = cfg_src
    files.update(extra or {})
    return detect.analyze_job("daily-settlement.v2", _src_root(files), PARSER, BUILD)


root = _src_root({**BASE, "a/JobCfg.java": JOB_BASIC})
eps = detect.scan_entry_points(root, PARSER)
check("REQ-001: Job 열거(리터럴 이름)", [(e["kind"], e["name"]) for e in eps], [("batch_job", "daily-settlement.v2")])
job = detect.analyze_job("daily-settlement.v2", root, PARSER, BUILD)
check("REQ-002: 리터럴 이름 우선 + bean_method", (job["name"], job["bean_method"]), ("daily-settlement.v2", "settleJobBean"))
check("REQ-002: 비식별자 Job 이름 파일명·Pascal 변환", (job["file_stem"], job["pascal_name"]), ("daily-settlement.v2", "DailySettlementV2"))
s0 = job["steps"][0]
check("REQ-002: step type/chunk", (s0["type"], s0["chunk_size"]), ("chunk", 100))
check("REQ-002: reader 입력 테이블·WHERE", [(t["name"], sorted(c.upper() for c in t["where_columns"])) for t in s0["reader"]["input_tables"]], [("ORDERS", ["PARTNER_ID", "STATUS"])])
check("REQ-002: where_bound_to", s0["reader"]["where_bound_to"], {"PARTNER_ID": "jobParameters['partnerId']"})
check("REQ-002: processor 시작 메서드", (s0["processor"]["class"], s0["processor"]["start_method"]), ("a.Proc", "process"))
check("REQ-002: writer 출력 테이블/insert", (s0["writer"]["output_tables"], s0["writer"]["write_mode"]), (["SETTLEMENT"], "insert"))
check("REQ-002: fault_tolerance", (s0["fault_tolerance"]["skip"], s0["fault_tolerance"]["skip_limit"]), (["a.RateEx"], 10))
check("REQ-003: parameters_contract", job["launch"]["parameters_contract"],
      {"validator": "DefaultJobParametersValidator", "required": ["partnerId"], "optional": ["bbtg.tid"], "rejects_unknown": True})
check("REQ-003: input_axes job_parameter", [a["name"] for a in job["input_axes"] if a["axis"] == "job_parameter"], ["partnerId"])
check("REQ-004: identity — optional 허용", job["launch"]["identity_param"], {"name": "bbtg.tid", "injected": True, "java_type": "String"})
check("REQ-005: partitioned", (job["parallel_safety"]["verdict"], job["parallel_safety"]["partition_keys"]), ("partitioned", ["partnerId"]))
check("REQ-005: tables access", {t["name"]: t["access"] for t in job["parallel_safety"]["tables"]}, {"ORDERS": "read", "SETTLEMENT": "insert"})
check("REQ-007: external pending", job["external_isolation"]["mode"], "pending")

VALIDATOR_LINE = '.validator(new DefaultJobParametersValidator(new String[]{"partnerId"}, new String[]{"bbtg.tid"}))'
# 규칙3: 엄격 validator(optional 비어 있지 않음, bbtg.tid 미허용) + 자유 키 → injected=false
job_s = _job(JOB_BASIC.replace('new String[]{"bbtg.tid"}', 'new String[]{"dryRun"}'))
check("REQ-004: identity — 엄격 validator + 자유 키", job_s["launch"]["identity_param"], {"name": "partnerId", "injected": False, "java_type": "String"})
# optional 이 비어 있으면 Spring Batch 는 미지정 키를 거부하지 않는다 → rejects_unknown=false, bbtg.tid 주입
job_e = _job(JOB_BASIC.replace('new String[]{"bbtg.tid"}', 'new String[]{}'))
check("REQ-003: optional 비어 있음 → rejects_unknown=false + 경고", (job_e["launch"]["parameters_contract"]["rejects_unknown"], any("비활성" in w for w in job_e["warnings"])), (False, True))
check("REQ-004: optional 비어 있음 → bbtg.tid 주입", job_e["launch"]["identity_param"]["name"], "bbtg.tid")
# 규칙4: 엄격 validator + 자유 키 없음 (Boolean 만; dryRun 은 코드가 읽지 않는 허용 키)
job_n = _job(JOB_BASIC.replace('new String[]{"partnerId"}, new String[]{"bbtg.tid"}', 'new String[]{"force"}, new String[]{"dryRun"}')
             .replace("@Value(\"#{jobParameters['partnerId']}\") String partnerId", "@Value(\"#{jobParameters['force']}\") Boolean force")
             .replace("ps.setString(1, partnerId)", "ps.setBoolean(1, force)"))
check("REQ-004: identity 불가 → null + shared_scan", (job_n["launch"]["identity_param"], job_n["parallel_safety"]["verdict"]), (None, "shared_scan"))
check("REQ-004: identity 불가 경고", any("식별 불가" in w for w in job_n["warnings"]), True)
# 규칙1: validator 없음
NOVAL = JOB_BASIC.replace(VALIDATOR_LINE, "")
job_v = _job(NOVAL)
check("REQ-003: validator 없음 rejects_unknown=false", job_v["launch"]["parameters_contract"]["rejects_unknown"], False)
check("REQ-004: identity — validator 없음", job_v["launch"]["identity_param"]["name"], "bbtg.tid")

# shared_scan: WHERE 리터럴만 + 전역 UPDATE
job_sc = _job(NOVAL.replace("WHERE PARTNER_ID = ? AND STATUS = 'PAID'", "WHERE STATUS = 'PENDING'")
              .replace("INSERT INTO SETTLEMENT (ORDER_ID) VALUES (:orderId)", "UPDATE ORDERS SET STATUS = 'EXPIRED' WHERE ORDER_ID = :orderId"))
check("REQ-005: shared_scan + ORDERS read_write", (job_sc["parallel_safety"]["verdict"], {t["name"]: t["access"] for t in job_sc["parallel_safety"]["tables"]}),
      ("shared_scan", {"ORDERS": "read_write"}))

# unknown: 커스텀 Reader
READER_BEAN = '''  @Bean
  @StepScope
  public JdbcCursorItemReader<Order> rd(DataSource ds, @Value("#{jobParameters['partnerId']}") String partnerId) {
    return new JdbcCursorItemReaderBuilder<Order>().name("rd").dataSource(ds)
        .sql("SELECT ORDER_ID FROM ORDERS WHERE PARTNER_ID = ? AND STATUS = 'PAID'")
        .preparedStatementSetter(ps -> ps.setString(1, partnerId)).build();
  }
'''
MYREADER = '''package a;
import org.springframework.batch.item.ItemReader;
import javax.sql.DataSource;
public class MyReader implements ItemReader<Order> { public MyReader(DataSource d) {} public Order read() { return null; } }
'''
job_u = _job(NOVAL.replace(READER_BEAN, "  @Bean public MyReader rd(DataSource ds) { return new MyReader(ds); }\n")
             .replace("JdbcCursorItemReader<Order> rd, Proc p", "MyReader rd, Proc p"), {"a/MyReader.java": MYREADER})
check("REQ-005: unknown (커스텀 Reader)", job_u["parallel_safety"]["verdict"], "unknown")
check("REQ-005: unknown reasons", any("정적 추출 불가" in r for r in job_u["parallel_safety"]["reasons"]), True)
check("REQ-002: 커스텀 Reader 시작 메서드", (job_u["steps"][0]["reader"]["class"], job_u["steps"][0]["reader"]["start_method"]), ("a.MyReader", "read"))
ov = safety.apply_override(job_u["parallel_safety"], "shared_scan")
check("REQ-006: override 기록", (ov["verdict"], ov["override"]["verdict"], ov["override"]["by"]), ("shared_scan", "shared_scan", "user"))
check("REQ-006: 원 판정 보존", any("unknown" in r for r in ov["reasons"]), True)

# split 플로우 → parallel_hint + unknown
job_sp = _job(NOVAL.replace(".start(s).build()", ".start(new org.springframework.batch.core.job.builder.FlowBuilder<org.springframework.batch.core.job.flow.Flow>(\"f\").split(new org.springframework.core.task.SimpleAsyncTaskExecutor()).add().build()).end().build()"))
check("REQ-002: split → parallel_hint", job_sp["parallel_hint"], True)
check("REQ-005: split → unknown", job_sp["parallel_safety"]["verdict"], "unknown")

# 람다 Processor → 시작 메서드 = Bean 메서드
LAMBDA = (NOVAL.replace("JdbcCursorItemReader<Order> rd, Proc p,", "JdbcCursorItemReader<Order> rd,")
          .replace(".processor(p)", ".processor(guard())"))
LAMBDA = LAMBDA[:LAMBDA.rfind("}")] + '''  @Bean
  public org.springframework.batch.item.ItemProcessor<Order, Order> guard() {
    return item -> { if (item == null) throw new IllegalStateException(); return item; };
  }
}
'''
job_l = _job(LAMBDA)
check("REQ-002: 람다 Processor 시작 메서드 = Bean 메서드", (job_l["steps"][0]["processor"]["class"], job_l["steps"][0]["processor"]["start_method"]), ("a.JobCfg", "guard"))

# MyBatis queryId Reader
MYB = (NOVAL.replace(READER_BEAN, '''  @Bean
  public org.mybatis.spring.batch.MyBatisCursorItemReader<Order> rd(org.apache.ibatis.session.SqlSessionFactory f) {
    return new org.mybatis.spring.batch.builder.MyBatisCursorItemReaderBuilder<Order>().sqlSessionFactory(f).queryId("a.OrderMapper.selectPaid").build();
  }
''').replace("JdbcCursorItemReader<Order> rd, Proc p", "org.mybatis.spring.batch.MyBatisCursorItemReader<Order> rd, Proc p"))
r2 = _src_root({**BASE, "a/JobCfg.java": MYB})
(r2.parent / "resources" / "mapper").mkdir(parents=True)
(r2.parent / "resources" / "mapper" / "OrderMapper.xml").write_text(
    '<mapper namespace="a.OrderMapper"><select id="selectPaid">SELECT ORDER_ID FROM ORDERS O WHERE O.STATUS = \'PAID\' AND O.REGION = #{region}</select></mapper>', encoding="utf-8")
job_m = detect.analyze_job("daily-settlement.v2", r2, PARSER, BUILD)
check("REQ-002: MyBatis queryId → 테이블·WHERE", [(t["name"], sorted(c.upper() for c in t["where_columns"])) for t in job_m["steps"][0]["reader"]["input_tables"]], [("ORDERS", ["REGION", "STATUS"])])

# REQ-007 external_isolation 병합
check("REQ-007: url_prefix", safety.merge_external_isolation(job, {"di_dependencies": [{"class": "RateClient", "test_strategy": "stub_via_wiremock", "url_properties": ["settlement.rate-url"]}], "external_calls": []}, "x.json")["mode"], "url_prefix")
check("REQ-007: body_match", safety.merge_external_isolation(job, {"di_dependencies": [{"class": "RateClient", "test_strategy": "stub_via_wiremock", "url_properties": [], "request_tainted_params": ["orderId"]}], "external_calls": []}, "x.json")["mode"], "body_match")
check("REQ-007: lock", safety.merge_external_isolation(job, {"di_dependencies": [{"class": "RateClient", "test_strategy": "stub_via_wiremock", "url_properties": []}], "external_calls": []}, "x.json")["mode"], "lock")
check("REQ-007: none", safety.merge_external_isolation(job, {"di_dependencies": [], "external_calls": []}, "x.json")["mode"], "none")

# REQ-008 Runner
RUNNER = '''package a;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.boot.ExitCodeGenerator;
import org.springframework.stereotype.Component;
@Component
public class PurgeRunner implements ApplicationRunner, ExitCodeGenerator {
  int code;
  public void run(ApplicationArguments args) {
    if (!args.containsOption("mode")) return;
    String m = args.getOptionValues("mode").get(0);
    if ("purge".equals(m)) code = 0; else code = 2;
  }
  public int getExitCode() { return code; }
}
'''
CLR = '''package a;
import org.springframework.boot.CommandLineRunner;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.cloud.task.configuration.EnableTask;
@SpringBootApplication
@EnableTask
public class App implements CommandLineRunner { public void run(String... args) { String first = args[0]; System.exit(1); } }
'''
FQN_RUNNER = '''package a;
public class FqnRunner implements org.springframework.boot.ApplicationRunner, org.springframework.boot.ExitCodeGenerator, org.springframework.batch.item.ItemProcessor<Order, Order> {
  public void run(org.springframework.boot.ApplicationArguments args) {} public int getExitCode() { return 0; } public Order process(Order o) { return o; } }
'''
r3 = _src_root({"a/PurgeRunner.java": RUNNER, "a/App.java": CLR, "a/FqnRunner.java": FQN_RUNNER, "a/Order.java": ORDER})
check("REQ-008: Runner 열거 (FQN·제네릭 혼합 선언 포함)", sorted((e["kind"], e["name"]) for e in detect.scan_entry_points(r3, PARSER)), [("runner", "App"), ("runner", "FqnRunner"), ("runner", "PurgeRunner")])
check("REQ-008: FQN 선언의 ExitCodeGenerator 탐지", detect.analyze_runner("a.FqnRunner", r3, PARSER)["exit_code"]["generator"], "ExitCodeGenerator")
check("REQ-002: 제네릭 없는 chunk(50, tx) 도 매칭", bool(detect._CHUNK.search(".chunk(50, tx)")) and bool(detect._CHUNK.search(".<A, B>chunk(100, tx)")), True)
run = detect.analyze_runner("a.PurgeRunner", r3, PARSER)
check("REQ-008: --mode 축 + ExitCodeGenerator", ([a["name"] for a in run["input_axes"]], run["exit_code"]["generator"]), (["--mode"], "ExitCodeGenerator"))
app = detect.analyze_runner("a.App", r3, PARSER)
check("REQ-008: @EnableTask + args[0] + System.exit", (app["extra"]["cloud_task"], [a["name"] for a in app["input_axes"]], app["exit_code"]["generator"]), (True, ["args[0]"], "System.exit"))

# REQ-010 4.x 경고 / 0건
OLD = '''package a;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.configuration.annotation.JobBuilderFactory;
import org.springframework.context.annotation.Bean;
public class Old { @Bean public Job j(JobBuilderFactory f) { return f.get("oldJob").start(null).build(); } }
'''
eps4 = detect.scan_entry_points(_src_root({"a/Old.java": OLD}), PARSER)
check("REQ-010: 4.x JobBuilderFactory 경고", any("4.x" in w for w in detect.LAST_WARNINGS), True)
check("REQ-010: 0건", eps4, [])

# fix round 1
REAL_FEC = {"external_calls": [{"type": "RateClient", "pattern": "di_component", "wiremock_applicable": True, "url_source": "property",
            "deep_inspection": {"inspected": True, "uses_http": True, "url_properties": ["settlement.rate-url"], "hardcoded_urls": []}}]}
_ei = safety.merge_external_isolation(job, REAL_FEC, "x.json")
check("REQ-007: 실제 find-external-calls 형태(deep_inspection)", (_ei["mode"], _ei["url_properties"]), ("url_prefix", ["settlement.rate-url"]))

_RD_SIG = "JdbcCursorItemReader<Order> rd(DataSource ds, @Value(\"#{jobParameters['partnerId']}\") String partnerId)"
_two = (NOVAL.replace(_RD_SIG, "JdbcCursorItemReader<Order> rd(DataSource ds, @Value(\"#{jobParameters['from']}\") java.util.Date from, @Value(\"#{jobParameters['partnerId']}\") String partnerId)")
        .replace("WHERE PARTNER_ID = ? AND STATUS = 'PAID'", "WHERE CREATED >= ? AND PARTNER_ID = ?")
        .replace("ps.setString(1, partnerId)", "{ ps.setDate(1, from); ps.setString(2, partnerId); }"))
check("REQ-002: >= 포함 WHERE 바인딩", _job(_two)["steps"][0]["reader"]["where_bound_to"],
      {"CREATED": "jobParameters['from']", "PARTNER_ID": "jobParameters['partnerId']"})
_btw = (NOVAL.replace("WHERE PARTNER_ID = ? AND STATUS = 'PAID'", "WHERE AMOUNT BETWEEN ? AND ? AND PARTNER_ID = ?")
        .replace("ps.setString(1, partnerId)", "{ ps.setInt(1, 1); ps.setInt(2, 2); ps.setString(3, partnerId); }"))
check("REQ-002: BETWEEN ? AND ? 서수", _job(_btw)["steps"][0]["reader"]["where_bound_to"], {"PARTNER_ID": "jobParameters['partnerId']"})

_call = _job(NOVAL.replace(".start(s)", ".start(s()).next(s())"))
check("REQ-002: .start(s()).next(s()) 단일 Step", [x["name"] for x in _call["steps"]], ["s"])

_ch = _job(NOVAL.replace("chunk(100, tx)", "chunk(CHUNK, tx)"))
check("REQ-002: 비숫자 chunk", (_ch["steps"][0]["type"], _ch["steps"][0]["chunk_size"], any("chunk 크기" in w for w in _ch["warnings"])), ("chunk", None, True))

ok = sum(1 for r in _results if r[1])
total = len(_results)
for name, passed, actual, expected in _results:
    if not passed:
        print("  ❌ %s\n     actual:   %r\n     expected: %r" % (name, actual, expected))
print("inspect-batch selftest: %d/%d passed" % (ok, total))
sys.exit(0 if ok == total else 1)
