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
check("REQ-603b: no \"JobBuilderFactory … 미지원\" warning", detect.LAST_WARNINGS, [])
check("REQ-010: 4.x JobBuilderFactory 가 이제 Job 으로 탐지 (구 경고·0건 대체)", [(e["kind"], e["name"]) for e in eps4], [("batch_job", "oldJob")])

FIELD_INJ = '''package a;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.Step;
import org.springframework.batch.core.configuration.annotation.JobBuilderFactory;
import org.springframework.batch.core.configuration.annotation.StepBuilderFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import java.util.Map;
@Configuration
public class DailyConfig {
    @Autowired private JobBuilderFactory jobBuilderFactory;
    @Autowired private StepBuilderFactory stepBuilderFactory;
    private final Map<String, String> map = null;
    @Bean public Job dailyJob() { return jobBuilderFactory.get("dailyJob").start(step1()).build(); }
    @Bean public Step step1() { return stepBuilderFactory.get("step1").tasklet((c, ch) -> null).build(); }
    @Bean public String notAJob() { return map.get("k"); }
}
'''
CTOR_INJ = FIELD_INJ.replace("@Autowired private JobBuilderFactory jobBuilderFactory;", "private final JobBuilderFactory jobBuilderFactory;").replace(
    "@Autowired private StepBuilderFactory stepBuilderFactory;", "private final StepBuilderFactory stepBuilderFactory;\n    @Autowired public DailyConfig(JobBuilderFactory jobBuilderFactory, StepBuilderFactory stepBuilderFactory) { this.jobBuilderFactory = jobBuilderFactory; this.stepBuilderFactory = stepBuilderFactory; }")
for _label, _src in (("field", FIELD_INJ), ("ctor", CTOR_INJ)):
    _root = _src_root({"a/DailyConfig.java": _src})
    _eps = detect.scan_entry_points(_root, PARSER)
    _an = detect.analyze_job("dailyJob", _root, PARSER, "")
    check("REQ-603b: JobBuilderFactory.get(\"dailyJob\") and StepBuilderFactory.get(\"step1\") extracted like new JobBuilder (%s injection)" % _label,
          ([(e["name"], e["bean_method"]) for e in _eps], [st["name"] for st in _an["steps"]], detect.LAST_WARNINGS), ([("dailyJob", "dailyJob")], ["step1"], []))
check("REQ-603b: non-factory ident.get(\"x\") is not a job", (detect.job_name_of('return map.get("k");', "class A { Map<String,String> map; }"), detect.step_name_of('return map.get("k");', "class A { Map<String,String> map; }")), (None, None))
check("REQ-603b: new JobBuilder form unchanged (green before and after)", detect.job_name_of('return new JobBuilder("j5", repo).build();', ""), "j5")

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

# ── final fix round: 병렬 안전 판정 보수화 (A1~A4, H1, H3, H8, H9, E1, E2) ──
WRITER_SQL = "INSERT INTO SETTLEMENT (ORDER_ID) VALUES (:orderId)"
_V = lambda j: j["parallel_safety"]["verdict"]  # noqa: E731
_ACC = lambda j: {t["name"]: t["access"] for t in j["parallel_safety"]["tables"]}  # noqa: E731
_RS = lambda j, frag: any(frag in r for r in j["parallel_safety"]["reasons"])  # noqa: E731

j = _job(NOVAL.replace(WRITER_SQL, "MERGE INTO SETTLEMENT S USING DUAL ON (S.ORDER_ID = :orderId) WHEN NOT MATCHED THEN INSERT (ORDER_ID) VALUES (:orderId)"))
check("REQ-005: A1 MERGE writer → unknown + SETTLEMENT read_write", (_V(j), j["steps"][0]["writer"]["write_mode"], _ACC(j).get("SETTLEMENT")), ("unknown", "upsert", "read_write"))
j = _job(NOVAL.replace(WRITER_SQL, "INSERT INTO SETTLEMENT (ORDER_ID) VALUES (:orderId) ON DUPLICATE KEY UPDATE ORDER_ID = ORDER_ID"))
check("REQ-005: A1 INSERT … ON DUPLICATE KEY → upsert → unknown", (_V(j), j["steps"][0]["writer"]["write_mode"]), ("unknown", "upsert"))
j = _job(NOVAL.replace('.sql("%s")' % WRITER_SQL, ".sql(INSERT_SQL)"))
check("REQ-005: A1 변수 SQL writer → unknown", (_V(j), j["steps"][0]["writer"]["static_sql"], _RS(j, "정적 추출 불가")), ("unknown", False, True))
j = _job(NOVAL.replace(WRITER_SQL, "TRUNCATE TABLE SETTLEMENT"))
check("REQ-005: A1 TRUNCATE writer → shared_scan + read_write", (_V(j), _ACC(j).get("SETTLEMENT")), ("shared_scan", "read_write"))

WRITER_BEAN = NOVAL[NOVAL.index("  @Bean\n  public JdbcBatchItemWriter<Order> w("):NOVAL.rindex("}")]
PURGE_WRITER = '''package a;
import org.springframework.batch.item.Chunk;
import org.springframework.batch.item.ItemWriter;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
@Component
public class OrderPurgeWriter implements ItemWriter<Order> {
  private final JdbcTemplate jdbc;
  public OrderPurgeWriter(JdbcTemplate jdbc) { this.jdbc = jdbc; }
  public void write(Chunk<? extends Order> items) { jdbc.update("UPDATE ORDERS SET STATUS = 'DONE'"); jdbc.update("DELETE FROM SETTLEMENT"); }
}
'''
j = _job(NOVAL.replace(WRITER_BEAN, "").replace("JdbcBatchItemWriter<Order> w)", "OrderPurgeWriter w)"), {"a/OrderPurgeWriter.java": PURGE_WRITER})
check("REQ-005: H1 커스텀 writer 가 UPDATE ORDERS → partitioned 아님(unknown)", _V(j), "unknown")
check("REQ-005: H1 커스텀 writer 본문 테이블 READ_WRITE 합산", _ACC(j), {"ORDERS": "read_write", "SETTLEMENT": "read_write"})
LAMBDA_W = NOVAL.replace(WRITER_BEAN, '''  @Bean
  public org.springframework.batch.item.ItemWriter<Order> w(org.springframework.jdbc.core.JdbcTemplate jdbc) {
    return items -> jdbc.update("UPDATE ORDERS SET STATUS = 'DONE'");
  }
''').replace("JdbcBatchItemWriter<Order> w)", "org.springframework.batch.item.ItemWriter<Order> w)")
j = _job(LAMBDA_W)
check("REQ-005: H1 람다 writer → unknown + ORDERS read_write", (_V(j), _ACC(j).get("ORDERS")), ("unknown", "read_write"))
JPA_W = NOVAL.replace(WRITER_BEAN, '''  @Bean
  public org.springframework.batch.item.database.JpaItemWriter<Order> w(jakarta.persistence.EntityManagerFactory emf) {
    return new org.springframework.batch.item.database.builder.JpaItemWriterBuilder<Order>().entityManagerFactory(emf).build();
  }
''').replace("JdbcBatchItemWriter<Order> w)", "org.springframework.batch.item.database.JpaItemWriter<Order> w)")
j = _job(JPA_W)
check("REQ-005: H1 JPA writer(SQL 없음) → unknown", (_V(j), _RS(j, "정적 추출 불가")), ("unknown", True))

j = _job(NOVAL.replace(".start(s)", ".start(s).next(otherStep)"))
check("REQ-005: A2 Step Bean 미해결 → unknown", (_V(j), _RS(j, "otherStep")), ("unknown", True))
j = _job(NOVAL.replace(".reader(rd)", ".reader(new MyReader(ds))"))
check("REQ-005: A2 chunk reader 미해결 → unknown", (_V(j), _RS(j, "reader 를 해석하지 못함")), ("unknown", True))
CLEANUP = '''package a;
import org.springframework.batch.core.StepContribution;
import org.springframework.batch.core.scope.context.ChunkContext;
import org.springframework.batch.core.step.tasklet.Tasklet;
import org.springframework.batch.repeat.RepeatStatus;
import org.springframework.jdbc.core.JdbcTemplate;
public class CleanupTasklet implements Tasklet {
  private final JdbcTemplate jdbc;
  public CleanupTasklet(JdbcTemplate jdbc) { this.jdbc = jdbc; }
  public RepeatStatus execute(StepContribution c, ChunkContext chunkContext) {
    Object runDate = chunkContext.getStepContext().getJobParameters().get("runDate");
    Long batchNo = chunkContext.getStepContext().getStepExecution().getJobParameters().getLong("batchNo");
    jdbc.update("DELETE FROM ORDER_ARCHIVE WHERE RUN_DATE = ?", runDate);
    return RepeatStatus.FINISHED;
  }
}
'''
TASKLET_JOB = NOVAL.replace(".start(s)", ".start(s).next(cleanup)")
TASKLET_JOB = TASKLET_JOB[:TASKLET_JOB.rfind("}")] + '''  @Bean
  public Step cleanup(JobRepository r, PlatformTransactionManager tx, CleanupTasklet t) {
    return new StepBuilder("cleanup", r).tasklet(t, tx).build();
  }
}
'''
j = _job(TASKLET_JOB, {"a/CleanupTasklet.java": CLEANUP})
check("REQ-005: A2/H1 사용자 Tasklet → unknown", (_V(j), _RS(j, "사용자 Tasklet")), ("unknown", True))
check("REQ-005: H1 Tasklet SQL 테이블 READ_WRITE 합산", _ACC(j).get("ORDER_ARCHIVE"), "read_write")
check("REQ-003: E1 chunkContext…getJobParameters().get / getLong 탐지",
      sorted((a["name"], a["java_type"]) for a in j["input_axes"] if a["axis"] == "job_parameter" and a["name"] in ("runDate", "batchNo")),
      [("batchNo", "Long"), ("runDate", "")])
INLINE_T = NOVAL.replace(".start(s)", ".start(s).next(cleanup)")
INLINE_T = INLINE_T[:INLINE_T.rfind("}")] + '''  @Bean
  public Step cleanup(JobRepository r, PlatformTransactionManager tx, org.springframework.jdbc.core.JdbcTemplate jdbc) {
    return new StepBuilder("cleanup", r).tasklet((c, ctx) -> { jdbc.update("DELETE FROM ORDER_ARCHIVE"); return null; }, tx).build();
  }
}
'''
j = _job(INLINE_T)
check("REQ-005: A2 인라인 람다 Tasklet → unknown + 테이블 합산", (_V(j), _ACC(j).get("ORDER_ARCHIVE")), ("unknown", "read_write"))
FLOW_J = NOVAL.replace(".start(s).build()", ".start(f).end().build()")
FLOW_J = FLOW_J[:FLOW_J.rfind("}")] + '''  @Bean
  public org.springframework.batch.core.job.flow.Flow f(Step s) {
    return new org.springframework.batch.core.job.builder.FlowBuilder<org.springframework.batch.core.job.flow.Flow>("f").start(s).build();
  }
}
'''
j = _job(FLOW_J)
check("REQ-005: A2 Flow Bean → unknown", (_V(j), _RS(j, "Flow Bean")), ("unknown", True))

WHERE_SRC = "WHERE PARTNER_ID = ? AND STATUS = 'PAID'"
j = _job(NOVAL.replace(WHERE_SRC, "WHERE STATUS <> ?"))
check("REQ-005: A3 `status <> ?` → shared_scan (비등호)", (_V(j), _RS(j, "비등호/OR")), ("shared_scan", True))
j = _job(NOVAL.replace(WHERE_SRC, "WHERE (? IS NULL OR PARTNER_ID = ?)")
         .replace("ps.setString(1, partnerId)", "{ ps.setString(1, partnerId); ps.setString(2, partnerId); }"))
check("REQ-005: A3 `? IS NULL OR col = ?` → shared_scan", (_V(j), j["parallel_safety"]["partition_keys"], _RS(j, "비등호/OR")), ("shared_scan", [], True))
_IN_SIG = "JdbcCursorItemReader<Order> rd(DataSource ds, @Value(\"#{jobParameters['partnerId']}\") String partnerId, @Value(\"#{jobParameters['regions']}\") String regions)"
j = _job(NOVAL.replace(_RD_SIG, _IN_SIG).replace(WHERE_SRC, "WHERE PARTNER_ID = :partnerId AND REGION IN (:regions)"))
check("REQ-005: A3 `col = ? AND other IN (:ids)` → partitioned", (_V(j), j["parallel_safety"]["partition_keys"]), ("partitioned", ["partnerId", "regions"]))
j = _job(NOVAL.replace(WHERE_SRC, "WHERE PARTNER_ID = ? AND STATUS = 'OR'"))
check("REQ-005: A3 문자열 리터럴 안의 OR 는 무시", _V(j), "partitioned")

j = _job(NOVAL.replace("FROM ORDERS WHERE", "FROM demo.`ORDERS` WHERE"))
check("REQ-005: A4 reader schema·인용 테이블 → ORDERS", (_V(j), _ACC(j).get("ORDERS")), ("partitioned", "read"))
j = _job(NOVAL.replace("SELECT ORDER_ID FROM ORDERS WHERE PARTNER_ID = ? AND STATUS = 'PAID'",
                       "SELECT * FROM (SELECT ORDER_ID FROM ORDERS) t WHERE t.PARTNER_ID = ?"))
check("REQ-005: A4 reader SQL 에서 테이블 0개(서브셀렉트) → unknown", (_V(j), _RS(j, "테이블을 추출하지 못함")), ("unknown", True))

TB = NOVAL.replace('.sql("SELECT ORDER_ID FROM ORDERS WHERE PARTNER_ID = ? AND STATUS = \'PAID\'")',
                   '.sql("""\n            SELECT ORDER_ID FROM ORDERS\n            WHERE PARTNER_ID = ? AND STATUS = \'PAID\'\n            """)')
j = _job(TB)
check("REQ-002: H3 텍스트 블록 reader SQL → partitioned 유지", (_V(j), j["steps"][0]["reader"]["sql"]),
      ("partitioned", "SELECT ORDER_ID FROM ORDERS WHERE PARTNER_ID = ? AND STATUS = 'PAID'"))
j = _job(NOVAL.replace('.sql("SELECT ORDER_ID FROM ORDERS WHERE PARTNER_ID = ? AND STATUS = \'PAID\'")', '.sql("")'))
check("REQ-005: H3 빈 SQL → None → unknown", (j["steps"][0]["reader"]["sql"], _V(j)), (None, "unknown"))
check("REQ-010: H3 JobNotFound 는 LookupError 가 아님 (IndexError 를 삼키지 않음)", issubclass(detect.JobNotFound, LookupError), False)
import subprocess as _sp  # noqa: E402
_r = _src_root({**BASE, "a/JobCfg.java": JOB_BASIC})
_cp = _sp.run([sys.executable, str(_SKILL / "cli.py"), "--path", str(_r.parent.parent.parent), "--job", "noSuchJob", "--no-save"],
              capture_output=True, text=True)
check("REQ-010: H3 없는 Job → rc 1 + ERROR: Job not found (traceback 없음)",
      (_cp.returncode, "ERROR: Job not found" in _cp.stderr, "Traceback" in _cp.stderr), (1, True, False))

UNGUARDED = '''package a;
import org.springframework.boot.CommandLineRunner;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
@Component
public class Cleaner implements CommandLineRunner {
  private final JdbcTemplate jdbc;
  public Cleaner(JdbcTemplate jdbc) { this.jdbc = jdbc; }
  public void run(String... a) { jdbc.update("DELETE FROM SETTLEMENT"); }
}
'''
j = _job(NOVAL, {"a/Cleaner.java": UNGUARDED})
check("REQ-008: H9 가드 없는 Runner 공존 경고", any("가드 없는 Runner a.Cleaner" in w for w in j["warnings"]), True)
j = _job(NOVAL, {"a/PurgeRunner.java": RUNNER})
check("REQ-008: H9 --mode 가드 Runner 는 경고 없음", any("가드 없는 Runner" in w for w in j["warnings"]), False)

NONOPT = '''package a;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
public class FileRunner implements ApplicationRunner {
  public void run(ApplicationArguments args) { for (String f : args.getNonOptionArgs()) {} String t = args.getOptionValues("target").get(0); }
}
'''
_fr = detect.analyze_runner("a.FileRunner", _src_root({"a/FileRunner.java": NONOPT}), PARSER)
check("REQ-008: E2 getNonOptionArgs/getOptionValues 축", [a["name"] for a in _fr["input_axes"]], ["--target", "nonOption[]"])

_LD = (JOB_BASIC.replace('new String[]{"partnerId"}, new String[]{"bbtg.tid"}', 'new String[]{"asOf"}, new String[]{"dryRun"}')
       .replace("@Value(\"#{jobParameters['partnerId']}\") String partnerId", "@Value(\"#{jobParameters['asOf']}\") java.time.LocalDate asOf")
       .replace("ps.setString(1, partnerId)", "ps.setObject(1, asOf)"))
j = _job(_LD)
check("REQ-004: H8 LocalDate 키는 식별 파라미터에서 제외 + 사유", (j["launch"]["identity_param"], any("asOf 제외" in w for w in j["warnings"])), (None, True))
j = _job(_LD.replace("java.time.LocalDate asOf", "Long asOf").replace("ps.setObject(1, asOf)", "ps.setLong(1, asOf)"))
check("REQ-004: H8 Long 키는 식별 파라미터", j["launch"]["identity_param"], {"name": "asOf", "injected": False, "java_type": "Long"})

_FIX = _SKILL.parent.parent / "tests" / "springboot-batch" / "src" / "main" / "java"
_strict = detect.analyze_job("strictJob", _FIX, PARSER, BUILD)
check("REQ-003: E1 fixture strictJob rejects_unknown == true", _strict["launch"]["parameters_contract"]["rejects_unknown"], True)
_settle = detect.analyze_job("settlementJob", _FIX, PARSER, BUILD)
check("REQ-005: fixture settlementJob 은 여전히 partitioned", (_V(_settle), _ACC(_settle)), ("partitioned", {"ORDERS": "read", "SETTLEMENT": "insert"}))

# ── final polish: writer 파티션 키 판정(C1) · WHERE `?` 서수(C7) ──
def _wjob(bound: dict, writer_sql: str, mode: str, out_tables: list):
    rd = {"class": "R", "static_sql": True, "input_tables": [{"name": "ORDERS", "where_columns": list(bound)}],
          "where_bound_to": bound, "partition_bound_to": bound}
    wr = {"class": "W", "static_sql": True, "sql": writer_sql, "write_mode": mode, "output_tables": out_tables}
    acc = {"ORDERS": "read"}
    for t in out_tables:
        acc[t] = "read_write"
    return safety.judge_parallel_safety({"steps": [{"name": "s", "type": "chunk", "reader": rd, "writer": wr}]}, acc)


_ps = _wjob({"BIZ_DATE": "jobParameters['date']"}, "UPDATE SUMMARY SET TOTAL = TOTAL + 1", "update", ["SUMMARY"])
check("REQ-005: C1 키 date + WHERE 없는 UPDATE SUMMARY → partitioned 아님", (_ps["verdict"], any("파티션 키 없이" in r for r in _ps["reasons"])), ("shared_scan", True))
_ps = _wjob({"ORDER_ID": "jobParameters['id']"}, "DELETE FROM ORDERS WHERE STATUS = 'VALID'", "delete", ["ORDERS"])
check("REQ-005: C1 키 id + DELETE … WHERE STATUS = 'VALID' → partitioned 아님", _ps["verdict"], "shared_scan")
_ps = _wjob({"PARTNER_ID": "jobParameters['partnerId']"}, "UPDATE ORDERS SET STATUS = 'DONE' WHERE PARTNER_ID = :partnerId AND ORDER_ID = :orderId", "update", ["ORDERS"])
check("REQ-005: C1 WHERE PARTNER_ID = :partnerId 인 UPDATE → partitioned 유지", (_ps["verdict"], _ps["partition_keys"]), ("partitioned", ["partnerId"]))
_ps = _wjob({"PARTNER_ID": "jobParameters['partnerId']"}, "UPDATE ORDERS SET PARTNER_ID = :partnerId WHERE ORDER_ID = :orderId", "update", ["ORDERS"])
check("REQ-005: C1 파티션 컬럼이 SET 에만 있으면 partitioned 아님", _ps["verdict"], "shared_scan")
_ps = _wjob({"PARTNER_ID": "jobParameters['partnerId']"}, "UPDATE ORDERS SET STATUS = 'X' WHERE PARTNER_ID = :partnerId OR STATUS = 'Y'", "update", ["ORDERS"])
check("REQ-005: C1 writer WHERE 에 OR → partitioned 아님", _ps["verdict"], "shared_scan")
_ps = _wjob({"PARTNER_ID": "jobParameters['partnerId']"}, "DELETE FROM ORDERS WHERE o.PARTNER_ID IN (:ids)", "delete", ["ORDERS"])
check("REQ-005: C1 WHERE 컬럼 IN (…) 도 파티션 한정으로 인정", _ps["verdict"], "partitioned")

_c7 = {"bean_signature": "@Value(\"#{jobParameters['newStatus']}\") String st, @Value(\"#{jobParameters['partnerId']}\") String pid",
       "source": "ps -> { ps.setString(1, st); ps.setString(2, pid); }"}
check("REQ-002: C7 WHERE 앞 SET 의 ? 까지 서수에 포함", detect._where_bindings("UPDATE T SET A = ? WHERE PARTNER_ID = ?", _c7), [("PARTNER_ID", "=", "partnerId")])
check("REQ-002: C7 리터럴 안의 ? 는 서수에서 제외", detect._where_bindings("SELECT '?' AS Q, A FROM T WHERE PARTNER_ID = ?", {**_c7, "source": "ps.setString(1, pid);"}), [("PARTNER_ID", "=", "partnerId")])

# ─── 2차: @Scheduled / ShedLock / Quartz 탐지 (REQ-101~113, 163, 164) ───
import json as _json  # noqa: E402
import subprocess as _subprocess  # noqa: E402

detect_sched = _load("detect_sched")
render = _load("render")
_BOOT_BUILD = "<parent><artifactId>spring-boot-starter-parent</artifactId><version>3.2.5</version></parent><plugin><artifactId>spring-boot-maven-plugin</artifactId></plugin>"


def _project(java_files: dict, app_yml=None, probe=None, test_env=None, build=None, app_props=None) -> Path:
    """임시 프로젝트 루트(src/main/java + resources + .bbtg 산출물)를 만들고 루트를 돌려준다."""
    src_root = _src_root(java_files)
    root = src_root.parent.parent.parent
    if app_yml is not None:
        (root / "src" / "main" / "resources").mkdir(parents=True, exist_ok=True)
        (root / "src" / "main" / "resources" / "application.yml").write_text(app_yml, encoding="utf-8")
    if app_props is not None:
        (root / "src" / "main" / "resources").mkdir(parents=True, exist_ok=True)
        (root / "src" / "main" / "resources" / "application.properties").write_text(app_props, encoding="utf-8")
    env_dir = root / ".bbtg" / "artifacts" / "test-env"
    if probe is not None:
        env_dir.mkdir(parents=True, exist_ok=True)
        (env_dir / "scheduled-startup.json").write_text(_json.dumps(probe), encoding="utf-8")
    if test_env is not None:
        env_dir.mkdir(parents=True, exist_ok=True)
        (env_dir / "test-env.json").write_text(_json.dumps(test_env), encoding="utf-8")
    (root / "pom.xml").write_text(build if build is not None else _BOOT_BUILD, encoding="utf-8")
    return root


def _sched(java_files, name, build=None, **kw):
    project_kw = {k: kw.pop(k) for k in ("app_yml", "probe", "test_env", "app_props") if k in kw}
    root = _project(java_files, build=build, **project_kw)
    return detect_sched.analyze_scheduled(name, root / "src" / "main" / "java", PARSER, (root / "pom.xml").read_text(encoding="utf-8"), root, **kw)


def _quartz(java_files, job_key, build=None, **kw):
    project_kw = {k: kw.pop(k) for k in ("app_yml", "probe", "test_env", "app_props") if k in kw}
    root = _project(java_files, build=build, **project_kw)
    return detect_sched.analyze_quartz(job_key, root / "src" / "main" / "java", PARSER, (root / "pom.xml").read_text(encoding="utf-8"), root, **kw)


def _single(annotations, body="", extra_src=None, build=None, **kw):
    """클래스 Foo 의 메서드 run() 하나만 가진 최소 소스 — 동거 작업 없음."""
    src = {"com/example/s/Foo.java": "package com.example.s;\nimport org.springframework.scheduling.annotation.*; import org.springframework.stereotype.Component; import org.springframework.jdbc.core.JdbcTemplate;\n"
           "@Component public class Foo { private final JdbcTemplate jdbc; public Foo(JdbcTemplate j){jdbc=j;}\n  %s public void run() { %s } }" % (annotations, body)}
    src.update(extra_src or {})
    return _sched(src, "com.example.s.Foo#run", build=build, **kw)


SCHED_SRC = {
 "com/example/s/SettleScheduler.java": '''package com.example.s;
import org.springframework.scheduling.annotation.Scheduled; import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Transactional; import net.javacrumbs.shedlock.spring.annotation.SchedulerLock;
import org.springframework.jdbc.core.JdbcTemplate;
@Component public class SettleScheduler {
  private final JdbcTemplate jdbc; public SettleScheduler(JdbcTemplate j){jdbc=j;}
  @Scheduled(cron = "${app.settle.cron}") @SchedulerLock(name = "settleDaily", lockAtMostFor = "PT10M") @Transactional
  public void settleDaily() { jdbc.update("INSERT INTO SETTLEMENT(order_id) SELECT order_id FROM ORDERS WHERE status = 'PENDING'"); jdbc.update("UPDATE ORDERS SET status = 'DONE' WHERE status = 'PENDING'"); }
}''',
 "com/example/s/Cleanup.java": '''package com.example.s;
import org.springframework.scheduling.annotation.Scheduled; import org.springframework.stereotype.Component; import org.springframework.jdbc.core.JdbcTemplate;
@Component public class Cleanup { private final JdbcTemplate jdbc; public Cleanup(JdbcTemplate j){jdbc=j;}
  static final String CRON_DAILY = "0 0 3 * * *";
  @Scheduled(cron = CRON_DAILY) public void purge() { jdbc.update("DELETE FROM ORDERS WHERE status = 'EXPIRED'"); }
  @Scheduled(fixedDelay = 5000) void tick() { jdbc.update("UPDATE HEARTBEAT SET ts = NOW()"); }
}''',
 "com/example/s/Mailer.java": '''package com.example.s;
import org.springframework.scheduling.annotation.*; import org.springframework.stereotype.Component;
@Component public class Mailer { @Scheduled(cron = "${app.report.cron}", zone = "${app.zone}") @Async public void sendAsync() {} }''',
 "com/example/s/App.java": '''package com.example.s;
import org.springframework.boot.autoconfigure.SpringBootApplication; import org.springframework.scheduling.annotation.EnableScheduling;
import net.javacrumbs.shedlock.spring.annotation.EnableSchedulerLock;
@SpringBootApplication @EnableScheduling @EnableSchedulerLock(defaultLockAtMostFor = "PT10M") public class App {}''',
 "com/example/s/LockCfg.java": '''package com.example.s;
import org.springframework.context.annotation.*; import javax.sql.DataSource; import net.javacrumbs.shedlock.core.LockProvider; import net.javacrumbs.shedlock.provider.jdbctemplate.JdbcTemplateLockProvider;
@Configuration public class LockCfg { @Bean LockProvider lockProvider(DataSource ds) { return new JdbcTemplateLockProvider(ds); } }''',
}
QUARTZ_SRC = {
 "com/example/q/NightlyJob.java": '''package com.example.q;
import org.quartz.JobExecutionContext; import org.springframework.scheduling.quartz.QuartzJobBean; import org.springframework.jdbc.core.JdbcTemplate; import org.springframework.beans.factory.annotation.Autowired;
public class NightlyJob extends QuartzJobBean { @Autowired JdbcTemplate jdbc; @Override protected void executeInternal(JobExecutionContext c) { jdbc.update("INSERT INTO REPORT(kind) VALUES ('nightly')"); } }''',
 "com/example/q/QuartzCfg.java": '''package com.example.q;
import org.quartz.*; import org.springframework.context.annotation.*; import org.springframework.beans.factory.annotation.Value;
@Configuration public class QuartzCfg {
  @Bean JobDetail nightlyDetail() { return JobBuilder.newJob(NightlyJob.class).withIdentity("nightly", "settle").storeDurably().build(); }
  @Bean Trigger nightlyTrigger(JobDetail nightlyDetail, @Value("${app.quartz.cron}") String cron) { return TriggerBuilder.newTrigger().forJob(nightlyDetail).withIdentity("nightlyTrigger", "settle").withSchedule(CronScheduleBuilder.cronSchedule(cron)).build(); }
}''',
}
APP_YML = "spring:\n  datasource:\n    url: jdbc:mysql://localhost:3306/settledb\n  quartz:\n    job-store-type: jdbc\n    properties:\n      org.quartz.jobStore.tablePrefix: QRTZ_\napp:\n  settle:\n    cron: '0 0 2 * * *'\n"
_NO_CLEAN = {k: v for k, v in SCHED_SRC.items() if k != "com/example/s/Cleanup.java"}
_CLEAN_NO_TICK = SCHED_SRC["com/example/s/Cleanup.java"].replace('@Scheduled(fixedDelay = 5000) void tick() { jdbc.update("UPDATE HEARTBEAT SET ts = NOW()"); }', "")
_SETTLE = "com.example.s.SettleScheduler#settleDaily"

# --list 행 (REQ-101a, REQ-109a)
_rows = detect_sched.scan_scheduled(_src_root({**SCHED_SRC, **QUARTZ_SRC}), PARSER)
check("REQ-101a: scan_scheduled 행 — scheduled 4(Cleanup 2 + Mailer + Settle) + quartz 1",
      sorted((r["kind"], r["name"]) for r in _rows),
      [("quartz_job", "settle.nightly"), ("scheduled_method", "com.example.s.Cleanup#purge"), ("scheduled_method", "com.example.s.Cleanup#tick"),
       ("scheduled_method", "com.example.s.Mailer#sendAsync"), ("scheduled_method", "com.example.s.SettleScheduler#settleDaily")])

s = _sched({**SCHED_SRC, **QUARTZ_SRC}, _SETTLE, app_yml=APP_YML)
check("REQ-101a: scheduled_method 등재", s["kind"], "scheduled_method")
check("REQ-101a: file_stem/pascal_name", (s["file_stem"], s["pascal_name"], s["name"]), ("settle-scheduler-settle-daily", "SettleSchedulerSettleDaily", _SETTLE))
check("REQ-101c: async/transactional", (s["start_method"]["async"], s["start_method"]["transactional"]), (False, True))
check("REQ-101c: start_method class/method/signature", (s["start_method"]["class"], s["start_method"]["method"], s["start_method"]["signature"]), ("com.example.s.SettleScheduler", "settleDaily", "void settleDaily()"))
check("REQ-102a: externalized property", (s["trigger"]["kind"], s["trigger"]["property"], s["trigger"]["default"]), ("scheduled.externalized", "app.settle.cron", None))
check("REQ-103a: shedlock", (s["shedlock"]["name"], s["shedlock"]["lock_at_most_for"], s["shedlock"]["provider"], s["shedlock"]["using_db_time"], s["shedlock"]["datasource"]), ("settleDaily", "PT10M", "JdbcTemplateLockProvider", False, "primary"))
check("REQ-110a: shared_scan + tables", (s["parallel_safety"]["verdict"], sorted(t["name"] for t in s["parallel_safety"]["tables"])), ("shared_scan", ["ORDERS", "SETTLEMENT"]))
check("REQ-110a: ORDERS read_write, SETTLEMENT insert", {t["name"]: t["access"] for t in s["parallel_safety"]["tables"]}, {"ORDERS": "read_write", "SETTLEMENT": "insert"})
check("REQ-108a: coexisting 4건(스케줄 3 + quartz 1)", sorted(c["name"] for c in s["coexisting"]), ["com.example.s.Cleanup#purge", "com.example.s.Cleanup#tick", "com.example.s.Mailer#sendAsync", "settle.nightly"])
check("REQ-108a: coexisting cron_dialect (스케줄=spring, quartz=quartz)", {c["name"]: c["cron_dialect"] for c in s["coexisting"]}, {"com.example.s.Cleanup#purge": "spring", "com.example.s.Cleanup#tick": "spring", "com.example.s.Mailer#sendAsync": "spring", "settle.nightly": "quartz"})
check("REQ-108a: coexisting 하드코딩 cron 값", [c["cron"] for c in s["coexisting"] if c["name"] == "com.example.s.Cleanup#purge"], ["0 0 3 * * *"])
check("REQ-108b: 창 안 하드코딩 fixedDelay 동거 → property_path unsupported", s["trigger"]["property_path"], "unsupported")
check("REQ-108b: 경고 문구", any("동거 하드코딩 작업 주기 관측 창 내" in w for w in s["warnings"]), True)
check("REQ-105a: 프로브 파일 없음 → unknown + 경고", (s["injection"]["supported"], any("probe" in w for w in s["warnings"])), ("unknown", True))
check("REQ-105a: 경고에 --probe-startup 안내", any("run-scheduled-job --probe-startup" in w for w in s["warnings"]), True)
check("REQ-105a: hint boot-maven-plugin + boot_version", (s["injection"]["hint"], s["injection"]["boot_version"]), ("boot-maven-plugin", "3.2.5"))
check("REQ-163g: unknown → paths 에 inject 없음", s["trigger"]["paths"], [])      # property 도 unsupported(108b) 라 빈 목록
check("REQ-164d: property_path unsupported → overrides 비움", s["trigger"]["overrides"], [])
check("REQ-101a: 병렬 판정 reasons", bool(s["parallel_safety"]["reasons"]) and s["parallel_safety"]["partition_keys"] == [], True)
c = _sched(SCHED_SRC, "com.example.s.Cleanup#purge", app_yml=APP_YML)
check("REQ-102c: 상수 해석", (c["trigger"]["kind"], c["trigger"]["value"]), ("scheduled.hardcoded", "0 0 3 * * *"))
check("REQ-108c: 하루 1회 하드코딩 동거(tick 제외 시) 정적 허용", _sched({**_NO_CLEAN, "com/example/s/Cleanup.java": _CLEAN_NO_TICK}, _SETTLE, app_yml=APP_YML)["trigger"]["property_path"], "supported")
m = _sched(SCHED_SRC, "com.example.s.Mailer#sendAsync", app_yml=APP_YML)
check("REQ-101c: @Async", m["start_method"]["async"], True)
check("REQ-102e: zone 외부화", m["trigger"]["zone_property"], "app.zone")
check("REQ-110b: DB 미사용 → unknown", m["parallel_safety"]["verdict"], "unknown")
q = _quartz({**SCHED_SRC, **QUARTZ_SRC}, "settle.nightly", app_yml=APP_YML)
check("REQ-104a: quartz.jdbc", (q["trigger"]["kind"], q["quartz"]["trigger_key"], q["quartz"]["cron_property"], q["quartz"]["table_prefix"], q["file_stem"], q["pascal_name"]), ("quartz.jdbc", "settle.nightlyTrigger", "app.quartz.cron", "QRTZ_", "settle-nightly", "SettleNightly"))
check("REQ-104a: start_method executeInternal", q["start_method"]["method"], "executeInternal")
check("REQ-104a: quartz job_class/job_key/clustered/datasource", (q["quartz"]["job_class"], q["quartz"]["job_key"], q["quartz"]["clustered"], q["quartz"]["datasource"]), ("com.example.q.NightlyJob", "settle.nightly", False, "primary"))
check("REQ-110a: quartz 테이블(REPORT)", sorted(t["name"] for t in q["parallel_safety"]["tables"]), ["REPORT"])
# 프로브 파일이 있을 때
s2 = _sched(SCHED_SRC, _SETTLE, app_yml=APP_YML, probe={"injection_ok": True, "loader_path": "/bbtg,BOOT-INF/classes,BOOT-INF/lib", "launcher_class": "org.springframework.boot.loader.launch.PropertiesLauncher"})
check("REQ-105b: 프로브 true", (s2["injection"]["supported"], s2["injection"]["launcher_class"], s2["injection"]["loader_path"]), (True, "org.springframework.boot.loader.launch.PropertiesLauncher", "/bbtg,BOOT-INF/classes,BOOT-INF/lib"))
check("REQ-105c: 프로브 false → supported false", _sched(SCHED_SRC, _SETTLE, app_yml=APP_YML, probe={"injection_ok": False})["injection"]["supported"], False)
check("REQ-163e: supported → inject+property (tick 없는 소스)", _sched(_NO_CLEAN, _SETTLE, app_yml=APP_YML, probe={"injection_ok": True})["trigger"]["paths"], ["inject", "property"])
_ov = _sched({**_NO_CLEAN, **QUARTZ_SRC}, _SETTLE, app_yml=APP_YML, probe={"injection_ok": True})["trigger"]["overrides"]
check("REQ-164a: overrides", set(_ov) >= {"--app.settle.cron=${FIRE_CRON}", "--spring.batch.job.enabled=false", "--app.report.cron=-", "--spring.quartz.auto-startup=false"}, True)
check("REQ-164a: 대상 override 가 맨 앞", _ov[0], "--app.settle.cron=${FIRE_CRON}")
check("REQ-111a: --prefer-property", _sched(SCHED_SRC, _SETTLE, app_yml=APP_YML, prefer_property=True)["trigger"]["prefer"], "property")
check("REQ-111a: 미지정 → inject", s["trigger"]["prefer"], "inject")
_s3 = _sched({**SCHED_SRC, **QUARTZ_SRC}, _SETTLE, app_yml=APP_YML, probe={"injection_ok": True})
check("REQ-106a: 모든 컴포넌트 primary(MySQL) → db_per_test", (_s3["isolation"]["supported"], _s3["isolation"]["mode"], _s3["isolation"]["components"]),
      (True, "db_per_test", {"primary": "spring.datasource", "quartz": "primary", "shedlock": "primary"}))
check("REQ-106a: quartz 없으면 components.quartz none", s2["isolation"]["components"]["quartz"], "none")
check("REQ-106a: schema_template", s2["isolation"]["schema_template"], "settledb_${TID}")
check("REQ-106c: postgresql → lock", _sched(SCHED_SRC, _SETTLE, app_yml=APP_YML.replace("mysql://localhost:3306", "postgresql://localhost:5432"))["isolation"]["mode"], "lock")
_pg = _sched(SCHED_SRC, _SETTLE, app_yml=APP_YML.replace("mysql://localhost:3306", "postgresql://localhost:5432"))["isolation"]
check("REQ-106c: postgresql supported false + reason", (_pg["supported"], "postgresql" in (_pg["reason"] or "")), (False, True))
check("REQ-106d: --isolation lock", _sched(SCHED_SRC, _SETTLE, app_yml=APP_YML, isolation="lock")["isolation"]["mode"], "lock")
_forced = _sched(SCHED_SRC, _SETTLE, app_yml=APP_YML.replace("mysql://localhost:3306", "postgresql://localhost:5432"), isolation="db-per-test")
check("REQ-106d: supported false 인데 db-per-test 강제 → 유지 + 경고", (_forced["isolation"]["mode"], any("격리 미보장 강제" in w for w in _forced["warnings"])), ("db_per_test", True))
_QDS = {**QUARTZ_SRC, "com/example/q/QDs.java": '''package com.example.q;
import org.springframework.context.annotation.*; import javax.sql.DataSource; import org.springframework.boot.autoconfigure.quartz.QuartzDataSource;
@Configuration public class QDs { @Bean @QuartzDataSource DataSource quartzDs() { return null; } }'''}
_qs = _quartz({**_NO_CLEAN, **_QDS}, "settle.nightly", app_yml=APP_YML)
check("REQ-104d: @QuartzDataSource → quartz.datasource separate", _qs["quartz"]["datasource"], "separate")
check("REQ-106b: @QuartzDataSource → supported false, lock, 별도 DataSource", (_qs["isolation"]["supported"], _qs["isolation"]["mode"], "별도 DataSource" in (_qs["isolation"]["reason"] or "")), (False, "lock", True))
check("REQ-106b: components.quartz separate", _qs["isolation"]["components"]["quartz"], "separate")
_env = {"isolation": {"db_per_test": {"supported": True, "reason": None, "ddl_strategy": "app_migration"}}, "quartz": {"datasource": "primary"}, "shedlock": {"datasource": "primary"}}
check("REQ-107c: test-env.json 의 ddl_strategy 복사", _sched(SCHED_SRC, _SETTLE, app_yml=APP_YML, test_env=_env)["isolation"]["ddl_strategy"], "app_migration")
_env_bad = {"isolation": {"db_per_test": {"supported": False, "reason": "초기화 전략 판정 불가", "ddl_strategy": "unknown"}}}
_ie = _sched(SCHED_SRC, _SETTLE, app_yml=APP_YML, test_env=_env_bad)["isolation"]
check("REQ-107c: test-env.json 이 supported false → lock + reason 전파", (_ie["supported"], _ie["mode"], _ie["reason"]), (False, "lock", "초기화 전략 판정 불가"))
check("REQ-107c: test-env.json 없으면 자체 탐지 ddl_strategy files", s2["isolation"]["ddl_strategy"], "files")
_env_named = {"isolation": {"db_per_test": {"supported": True, "ddl_strategy": "files", "ddl_files": ["docker/init-db/01-schema.sql"]}}}
_root_named = _project(SCHED_SRC, app_yml=APP_YML)
(_root_named / ".bbtg" / "artifacts" / "test-env").mkdir(parents=True, exist_ok=True)
(_root_named / ".bbtg" / "artifacts" / "test-env" / "settle-scheduled.json").write_text(_json.dumps(_env_named), encoding="utf-8")
_in = detect_sched.analyze_scheduled(_SETTLE, _root_named / "src" / "main" / "java", PARSER, (_root_named / "pom.xml").read_text(encoding="utf-8"), _root_named)["isolation"]
check("REQ-107c: {project}.json 의 ddl_files·ddl_strategy 복사", (_in["ddl"], _in["ddl_strategy"]), (["docker/init-db/01-schema.sql"], "files"))

# REQ-101b / 101d / 102 변형
check("REQ-101b: @EnableScheduling 없음 → 등재 + 경고", (_single('@Scheduled(cron = "0 0 3 * * *")')["kind"], any("@EnableScheduling 미발견" in w for w in _single('@Scheduled(cron = "0 0 3 * * *")')["warnings"])), ("scheduled_method", True))
check("REQ-101b: @EnableScheduling 있으면 경고 없음", any("@EnableScheduling" in w for w in s["warnings"]), False)
check("REQ-101d: scheduler 속성 경고", any("scheduler 속성은 no-op 차단 대상이 아님" in w for w in _single('@Scheduled(cron = "0 0 3 * * *", scheduler = "mySched")')["warnings"]), True)
_t = _single('@Scheduled(cron = "${app.x.cron:0 0 3 * * *}")')["trigger"]
check("REQ-102a: placeholder 기본값 분리", (_t["property"], _t["default"], _t["kind"]), ("app.x.cron", "0 0 3 * * *", "scheduled.externalized"))
_t = _single('@Scheduled(cron = "0 0 3 * * *")')["trigger"]
check("REQ-102b: 리터럴 cron → hardcoded", (_t["kind"], _t["value"], _t["property"]), ("scheduled.hardcoded", "0 0 3 * * *", None))
_t = _single('@Scheduled(cron = Consts.CRON)')["trigger"]
check("REQ-102c: 다른 클래스 상수 → hardcoded + unknown", (_t["kind"], _t["value"]), ("scheduled.hardcoded", "unknown"))
_t = _single('@Scheduled(cron = "0 0 3 * * *", zone = "Asia/Seoul")')["trigger"]
check("REQ-102e: zone 리터럴", (_t["zone"], _t["zone_property"]), ("Asia/Seoul", None))
_DUAL = {**SCHED_SRC, "com/example/s/Dual.java": '''package com.example.s;
import org.springframework.scheduling.annotation.*; import org.springframework.stereotype.Component; import org.springframework.jdbc.core.JdbcTemplate;
@Component public class Dual { private final JdbcTemplate jdbc; public Dual(JdbcTemplate j){jdbc=j;}
  @Schedules({@Scheduled(cron = "${app.dual.cron}"), @Scheduled(fixedDelay = 5000)}) public void both() { jdbc.update("UPDATE ORDERS SET status = 'X'"); } }'''}
# Review Focus 1 / REQ-102d·108b: @Schedules 로 외부화 + 창 안 하드코딩이 같은 메서드에 공존
d = _sched(_DUAL, "com.example.s.Dual#both", app_yml=APP_YML, probe={"injection_ok": True})
check("REQ-102d: @Schedules 대표 + alternatives", (d["trigger"]["kind"], len(d["trigger"]["alternatives"])), ("scheduled.externalized", 1))
check("REQ-108b: 자기 alternatives 의 창 안 하드코딩도 property_path unsupported", (d["trigger"]["property_path"], d["trigger"]["paths"]), ("unsupported", ["inject"]))
_d1 = _single('@Schedules({@Scheduled(cron = "${app.dual.cron}"), @Scheduled(fixedDelay = 5000)})', probe={"injection_ok": True})["trigger"]
check("REQ-108b: alternatives 만 있는 소스(동거 없음)에서도 unsupported", (_d1["property_path"], _d1["paths"], len(_d1["alternatives"])), ("unsupported", ["inject"], 1))

# REQ-103b ShedLock usingDbTime
_LOCK_DBTIME = {**_NO_CLEAN, "com/example/s/LockCfg.java": '''package com.example.s;
import org.springframework.context.annotation.*; import javax.sql.DataSource; import org.springframework.jdbc.core.JdbcTemplate; import net.javacrumbs.shedlock.core.LockProvider; import net.javacrumbs.shedlock.provider.jdbctemplate.JdbcTemplateLockProvider;
@Configuration public class LockCfg { @Bean LockProvider lockProvider(DataSource ds) { return new JdbcTemplateLockProvider(JdbcTemplateLockProvider.Configuration.builder().withJdbcTemplate(new JdbcTemplate(ds)).usingDbTime().build()); } }'''}
check("REQ-103b: usingDbTime() → using_db_time true", _sched(_LOCK_DBTIME, _SETTLE, app_yml=APP_YML)["shedlock"]["using_db_time"], True)

# REQ-104b/c/e Quartz 변형
_PING = {"com/example/q/PingJob.java": '''package com.example.q;
import org.quartz.Job; import org.quartz.JobExecutionContext; import org.springframework.jdbc.core.JdbcTemplate; import org.springframework.beans.factory.annotation.Autowired;
public class PingJob implements Job { @Autowired JdbcTemplate jdbc; public void execute(JobExecutionContext c) { jdbc.update("UPDATE PING SET ts = NOW()"); } }''',
         "com/example/q/PingCfg.java": '''package com.example.q;
import org.quartz.*; import org.springframework.context.annotation.*;
@Configuration public class PingCfg {
  @Bean JobDetail pingDetail() { return JobBuilder.newJob(PingJob.class).withIdentity("ping", "health").storeDurably().build(); }
  @Bean Trigger pingTrigger(JobDetail pingDetail) { return TriggerBuilder.newTrigger().forJob(pingDetail).withIdentity("pingTrigger", "health").withSchedule(CronScheduleBuilder.cronSchedule("0 0 4 * * ?")).build(); }
}'''}
qp = _quartz(_PING, "health.ping", app_yml=APP_YML)
check("REQ-104b: 하드코딩 cron + Job.execute", (qp["quartz"]["cron_property"], qp["start_method"]["method"], qp["trigger"]["kind"], qp["trigger"]["value"], qp["quartz"]["job_class_kind"]), (None, "execute", "quartz.jdbc", "0 0 4 * * ?", "Job"))
_YML_CLUSTER = APP_YML.replace("org.quartz.jobStore.tablePrefix: QRTZ_", "org.quartz.jobStore.tablePrefix: QRTZ_\n      org.quartz.jobStore.isClustered: true")
_qc = _quartz(_PING, "health.ping", app_yml=_YML_CLUSTER)
check("REQ-104c: 클러스터 모드 경고 + clustered true", (any("클러스터 모드" in w for w in _qc["warnings"]), _qc["quartz"]["clustered"]), (True, True))
check("REQ-104a: 기본 table_prefix/job_store memory(설정 없음)", (_quartz(_PING, "health.ping")["trigger"]["kind"], _quartz(_PING, "health.ping")["quartz"]["table_prefix"]), ("quartz.ram", "QRTZ_"))
# Review Focus 5 / REQ-104e: Trigger 빈 없는 durable Job
_Q_NOTRIG = {**SCHED_SRC, "com/example/q/OrphanJob.java": QUARTZ_SRC["com/example/q/NightlyJob.java"].replace("NightlyJob", "OrphanJob"),
             "com/example/q/QuartzCfg.java": '''package com.example.q;
import org.quartz.*; import org.springframework.context.annotation.*;
@Configuration public class QuartzCfg { @Bean JobDetail orphanDetail() { return JobBuilder.newJob(OrphanJob.class).withIdentity("orphan", "settle").storeDurably().build(); } }'''}
q2 = _quartz(_Q_NOTRIG, "settle.orphan", app_yml=APP_YML, probe={"injection_ok": True})
check("REQ-104e: 트리거 빈 없는 durable Job → trigger_key None, paths [inject]", (q2["quartz"]["trigger_key"], q2["trigger"]["paths"]), (None, ["inject"]))
check("REQ-104e: 트리거 없는 Job 도 --list 에 등재", ("quartz_job", "settle.orphan") in [(r["kind"], r["name"]) for r in detect_sched.scan_scheduled(_src_root(_Q_NOTRIG), PARSER)], True)

# REQ-105a hint
check("REQ-105a: hint shade", _single('@Scheduled(cron = "0 0 3 * * *")', build="<plugin><artifactId>maven-shade-plugin</artifactId></plugin>")["injection"]["hint"], "shade")
check("REQ-105a: hint boot-gradle", _single('@Scheduled(cron = "0 0 3 * * *")', build="plugins { id 'org.springframework.boot' version '3.3.1' }")["injection"]["hint"], "boot-gradle")
check("REQ-105a: hint none", _single('@Scheduled(cron = "0 0 3 * * *")', build="")["injection"]["hint"], "none")
check("REQ-105a: gradle boot_version", _single('@Scheduled(cron = "0 0 3 * * *")', build="plugins { id 'org.springframework.boot' version '3.3.1' }")["injection"]["boot_version"], "3.3.1")

# REQ-108d/e 동거 경고
_RUNNER = {"com/example/s/Boot.java": '''package com.example.s;
import org.springframework.boot.CommandLineRunner; import org.springframework.jdbc.core.JdbcTemplate; import org.springframework.stereotype.Component;
@Component public class Boot implements CommandLineRunner { private final JdbcTemplate jdbc; public Boot(JdbcTemplate j){jdbc=j;} public void run(String... args) { jdbc.update("DELETE FROM STAGING"); } }'''}
check("REQ-108d: 가드 없는 Runner 경고", any("가드 없는 Runner" in w for w in _single('@Scheduled(cron = "0 0 3 * * *")', extra_src=_RUNNER)["warnings"]), True)
_EXEC = {"com/example/s/Exec.java": '''package com.example.s;
import org.springframework.context.annotation.*; import java.util.concurrent.*;
@Configuration public class Exec { @Bean(name = "myExecutor") Executor myExecutor() { return Executors.newFixedThreadPool(2); } }'''}
check("REQ-108e: 비-Spring 실행기 경고", any("비-Spring 실행기 — 드레인 불가" in w for w in _single('@Scheduled(cron = "0 0 3 * * *") @Async("myExecutor")', extra_src=_EXEC)["warnings"]), True)
_EXEC_OK = {"com/example/s/Exec.java": _EXEC["com/example/s/Exec.java"].replace("Executors.newFixedThreadPool(2)", "new ThreadPoolTaskExecutor()").replace("import java.util.concurrent.*;", "import java.util.concurrent.*; import org.springframework.scheduling.concurrent.ThreadPoolTaskExecutor;")}
check("REQ-108e: Spring 실행기 면 경고 없음", any("비-Spring 실행기" in w for w in _single('@Scheduled(cron = "0 0 3 * * *") @Async("myExecutor")', extra_src=_EXEC_OK)["warnings"]), False)
# REQ-108 batch job 동거
_BATCH_JOB = {"com/example/s/BJob.java": '''package com.example.s;
import org.springframework.batch.core.Job; import org.springframework.batch.core.job.builder.JobBuilder; import org.springframework.context.annotation.*;
@Configuration public class BJob { @Bean Job nightlyBatch() { return new JobBuilder("nightlyBatch", null).build(); } }'''}
_bj = _single('@Scheduled(cron = "0 0 3 * * *")', extra_src=_BATCH_JOB)
check("REQ-108a: Spring Batch Job 도 coexisting 에 기록", [(c["kind"], c["name"]) for c in _bj["coexisting"]], [("batch_job", "nightlyBatch")])

# REQ-110c 호출 트리 1단계
_SVC = {"com/example/s/Svc.java": '''package com.example.s;
import org.springframework.jdbc.core.JdbcTemplate; import org.springframework.stereotype.Service;
@Service public class Svc { private final JdbcTemplate jdbc; public Svc(JdbcTemplate j){jdbc=j;} public void go() { jdbc.update("UPDATE AUDIT SET n = n + 1"); } public void other() { jdbc.update("DELETE FROM NOISE"); } }''',
        "com/example/s/Caller.java": '''package com.example.s;
import org.springframework.scheduling.annotation.Scheduled; import org.springframework.stereotype.Component;
@Component public class Caller { private final Svc svc; public Caller(Svc s){svc=s;}
  @Scheduled(cron = "0 0 3 * * *") public void run() { svc.go(); } }'''}
_cp = _sched(_SVC, "com.example.s.Caller#run", app_yml=APP_YML)["parallel_safety"]
check("REQ-110c: 서비스 1단계 호출의 테이블 포함(호출 안 한 메서드 제외)", (_cp["verdict"], sorted(t["name"] for t in _cp["tables"])), ("shared_scan", ["AUDIT"]))

# REQ-113 fixedDelay / initialDelay 결정표
_r = _single('@Scheduled(fixedDelayString = "${a.delay}", initialDelayString = "${a.init}")')["trigger"]
check("REQ-113a: initialDelay 외부화 → supported + FIRE_INITIAL_DELAY + PT1H", (_r["property_path"], "--a.init=${FIRE_INITIAL_DELAY}" in _r["overrides"], "--a.delay=PT1H" in _r["overrides"]), ("supported", True, True))
check("REQ-164b: refresh 형(fixedDelay+initialDelay 외부화) overrides", {"--a.delay=PT1H", "--a.init=${FIRE_INITIAL_DELAY}"} <= set(_r["overrides"]), True)
_r = _single('@Scheduled(fixedDelayString = "${a.delay}")')["trigger"]
check("REQ-113b: initialDelay 부재 → delay=PT1H 만", (_r["property_path"], "--a.delay=PT1H" in _r["overrides"], any("FIRE_INITIAL_DELAY" in o for o in _r["overrides"])), ("supported", True, False))
_r = _single('@Scheduled(fixedDelayString = "${a.delay}", initialDelay = 0)')["trigger"]
check("REQ-113b: initialDelay 리터럴 0 → supported", (_r["property_path"], _r["extra_await_seconds"]), ("supported", 0))
_r = _single('@Scheduled(fixedDelayString = "${a.delay}", initialDelay = 30000)')["trigger"]
check("REQ-113c: 리터럴 30000 → supported + extra_await 30", (_r["property_path"], _r["extra_await_seconds"]), ("supported", 30))
_r = _single('@Scheduled(fixedDelayString = "${a.delay}", initialDelay = 31000)')["trigger"]
check("REQ-113c: 리터럴 31000 → unsupported", (_r["property_path"], _r["overrides"]), ("unsupported", []))
_r = _single('@Scheduled(fixedDelay = 60000)')["trigger"]
check("REQ-113d: fixedDelay 리터럴 → unsupported", (_r["kind"], _r["property_path"]), ("scheduled.hardcoded", "unsupported"))
_r = _single('@Scheduled(fixedRateString = "${a.rate}")')["trigger"]
check("REQ-113a: fixedRate 외부화도 동일 규칙", (_r["attribute"], "--a.rate=PT1H" in _r["overrides"], _r["property_path"]), ("fixedRate", True, "supported"))

# REQ-163 경로 선택
_probe_t, _probe_f = {"injection_ok": True}, {"injection_ok": False}
_ext, _hard = '@Scheduled(cron = "${app.x.cron}")', '@Scheduled(cron = "0 0 3 * * *")'
check("REQ-163a: 주입 불가 + externalized → [property]", _single(_ext, probe=_probe_f)["trigger"]["paths"], ["property"])
_h = _single(_hard, probe=_probe_f)
check("REQ-163b: 주입 불가 + hardcoded → [] + 사유", (_h["trigger"]["paths"], "하드코딩 + 주입 불가" in (_h["trigger"]["unsupported_reason"] or "")), ([], True))
check("REQ-163b: 외부화 가이드 문구", any('@Scheduled(cron = "${app.run.cron:0 0 3 * * *}")' in w for w in _h["warnings"]), True)
_qj = _quartz({**_NO_CLEAN, **QUARTZ_SRC}, "settle.nightly", app_yml=APP_YML, probe=_probe_f)
check("REQ-163c: 주입 불가 + quartz.jdbc + cron 외부화 → [property, jdbc_nudge]", _qj["trigger"]["paths"], ["property", "jdbc_nudge"])
check("REQ-163c: 주입 불가 + quartz.jdbc 하드코딩 → [jdbc_nudge]", _quartz(_PING, "health.ping", app_yml=APP_YML, probe=_probe_f)["trigger"]["paths"], ["jdbc_nudge"])
_qr = _quartz(_PING, "health.ping", probe=_probe_f)
check("REQ-163d: 주입 불가 + quartz.ram 하드코딩 → [] + 가이드", (_qr["trigger"]["paths"], any("cronSchedule" in w and "app.health-ping.cron" in w for w in _qr["warnings"])), ([], True))
check("REQ-163e: supported + hardcoded → [inject]", _single(_hard, probe=_probe_t)["trigger"]["paths"], ["inject"])
check("REQ-163e: supported + quartz.jdbc + cron 외부화 → [inject, property, jdbc_nudge]", _quartz({**_NO_CLEAN, **QUARTZ_SRC}, "settle.nightly", app_yml=APP_YML, probe=_probe_t)["trigger"]["paths"], ["inject", "property", "jdbc_nudge"])
check("REQ-163e: supported + quartz.ram 하드코딩 → [inject]", _quartz(_PING, "health.ping", probe=_probe_t)["trigger"]["paths"], ["inject"])
_f = _single('@Scheduled(fixedDelayString = "${a.d}", initialDelay = 60000)', probe=_probe_t)["trigger"]
check("REQ-163f: property_path unsupported → paths 에서 property 제거", (_f["property_path"], _f["paths"]), ("unsupported", ["inject"]))
_f = _single('@Scheduled(fixedDelayString = "${a.d}", initialDelay = 60000)', probe=_probe_f)["trigger"]
check("REQ-163f: 주입 불가 + property unsupported → []", _f["paths"], [])
_g = _single(_ext)
check("REQ-163g: unknown + externalized → [property] + probe 필요", (_g["trigger"]["paths"], any("probe 필요" in w for w in _g["warnings"])), (["property"], True))
check("REQ-163g: unknown + hardcoded → []", _single(_hard)["trigger"]["paths"], [])
check("REQ-163h: prefer property 여도 paths 불변", _single(_ext, probe=_probe_t, prefer_property=True)["trigger"]["paths"], ["inject", "property"])

# REQ-164 overrides
_ov4 = _quartz({**_NO_CLEAN, **QUARTZ_SRC, "com/example/q/OtherJob.java": QUARTZ_SRC["com/example/q/NightlyJob.java"].replace("NightlyJob", "OtherJob"),
                "com/example/q/OtherCfg.java": QUARTZ_SRC["com/example/q/QuartzCfg.java"].replace("QuartzCfg", "OtherCfg").replace("NightlyJob", "OtherJob").replace("nightly", "other").replace("Nightly", "Other").replace("app.quartz.cron", "app.other.cron")},
               "settle.nightly", app_yml=APP_YML)["trigger"]["overrides"]
check("REQ-164c: quartz 대상 → FIRE_CRON_QUARTZ + 다른 quartz cron 먼 미래", ("--app.quartz.cron=${FIRE_CRON_QUARTZ}" in _ov4, "--app.other.cron=0 0 0 1 1 ? 2099" in _ov4), (True, True))
check("REQ-164c: quartz 대상은 quartz.auto-startup=false 미포함, batch job 차단은 포함", ("--spring.quartz.auto-startup=false" in _ov4, "--spring.batch.job.enabled=false" in _ov4), (False, True))
check("REQ-164c: quartz 대상 → 외부화 @Scheduled 동거 무력화", "--app.report.cron=-" in _ov4, True)
_ov5 = _single('@Scheduled(cron = "${app.x.cron}", zone = "${app.zone}")')["trigger"]["overrides"]
check("REQ-164a: zone_property → UTC 덮어쓰기", "--app.zone=UTC" in _ov5, True)
_ov6 = _single('@Scheduled(fixedDelay = 60000)', extra_src={"com/example/s/Bar.java": '''package com.example.s;
import org.springframework.scheduling.annotation.Scheduled; import org.springframework.stereotype.Component;
@Component public class Bar { @Scheduled(fixedDelayString = "${b.delay}", initialDelayString = "${b.init}") public void bar() {} }'''})["trigger"]["overrides"]
check("REQ-164d: 하드코딩 대상 → overrides []", _ov6, [])
_ov7 = _single('@Scheduled(cron = "${app.x.cron}")', extra_src={"com/example/s/Bar.java": '''package com.example.s;
import org.springframework.scheduling.annotation.Scheduled; import org.springframework.stereotype.Component;
@Component public class Bar { @Scheduled(fixedRateString = "${b.rate}", initialDelayString = "${b.init}") public void bar() {} }'''})["trigger"]["overrides"]
check("REQ-164a: 동거 fixedRate 외부화 → PT24H (+initial PT24H)", {"--b.rate=PT24H", "--b.init=PT24H", "--app.x.cron=${FIRE_CRON}"} <= set(_ov7), True)

_ov8 = _single('@Scheduled(cron = "${t.cron}")', extra_src={"com/example/s/Bar.java": """package com.example.s;
import org.springframework.scheduling.annotation.Scheduled; import org.springframework.stereotype.Component;
@Component public class Bar { @Scheduled(fixedDelay = 3600000, initialDelayString = "${o.init}") public void bar() {} }"""})["trigger"]
check("REQ-108b: 동거 하드코딩 delay + 외부화 initialDelay → initial PT24H 무력화", (_ov8["property_path"], "--o.init=PT24H" in _ov8["overrides"]), ("supported", True))
# 최종 리뷰 #2: 동거 하드코딩 cron "-"(CRON_DISABLED) → coexisting cron null (런타임 가드 대상 아님)
_BAR = """package com.example.s;
import org.springframework.scheduling.annotation.Scheduled; import org.springframework.stereotype.Component;
@Component public class Bar { %s public void bar() {} }"""
_dis = _single('@Scheduled(cron = "${t.cron}")', extra_src={"com/example/s/Bar.java": _BAR % '@Scheduled(cron = "-")'})
check("REQ-108f: 동거 cron \"-\"(CRON_DISABLED) → coexisting cron null + property_path supported",
      ([c["cron"] for c in _dis["coexisting"] if c["name"] == "com.example.s.Bar#bar"], _dis["trigger"]["property_path"]), ([None], "supported"))
# 최종 리뷰 #3: 외부화 fixedDelay/fixedRate 동거 작업의 initialDelay 가 없거나 리터럴 ≤ 관측 창 → 기동 직후 발화 → property unsupported
_i0 = _single('@Scheduled(cron = "${t.cron}")', extra_src={"com/example/s/Bar.java": _BAR % '@Scheduled(fixedDelayString = "${b.delay}")'})
check("REQ-108g: 동거 외부화 fixedDelay + initialDelay 없음 → property_path unsupported + 작업명·initialDelay 외부화 안내 경고",
      (_i0["trigger"]["property_path"], "property" in _i0["trigger"]["paths"],
       any("com.example.s.Bar#bar" in w and "initialDelay" in w and "외부화" in w and "기동 직후 발화" in w for w in _i0["warnings"]),
       "initialDelay" in (_i0["trigger"]["unsupported_reason"] or "")), ("unsupported", False, True, True))
_i1 = _single('@Scheduled(cron = "${t.cron}")', extra_src={"com/example/s/Bar.java": _BAR % '@Scheduled(fixedRateString = "${b.rate}", initialDelay = 5000)'})
check("REQ-108g: 동거 외부화 fixedRate + 리터럴 initialDelay 5s(≤ 창) → unsupported", _i1["trigger"]["property_path"], "unsupported")
_i2 = _single('@Scheduled(cron = "${t.cron}")', extra_src={"com/example/s/Bar.java": _BAR % '@Scheduled(fixedDelayString = "${b.delay}", initialDelay = 3600000)'})
check("REQ-108g: 동거 외부화 fixedDelay + 리터럴 initialDelay 1h(> 창) → supported + --b.delay=PT24H",
      (_i2["trigger"]["property_path"], "--b.delay=PT24H" in _i2["trigger"]["overrides"]), ("supported", True))
_i3 = _single('@Scheduled(cron = "${t.cron}")', extra_src={"com/example/s/Bar.java": _BAR % '@Scheduled(fixedDelayString = "${b.delay}", initialDelayString = "${b.init}")'})
check("REQ-108g: 동거 외부화 fixedDelay + 외부화 initialDelay → supported + 둘 다 PT24H",
      (_i3["trigger"]["property_path"], {"--b.delay=PT24H", "--b.init=PT24H"} <= set(_i3["trigger"]["overrides"])), ("supported", True))
_iq = _quartz({**QUARTZ_SRC, "com/example/s/Bar.java": _BAR % '@Scheduled(fixedDelayString = "${b.delay}")'}, "settle.nightly", app_yml=APP_YML)
check("REQ-108g: Quartz 대상도 같은 규칙(동거 외부화 fixedDelay + initialDelay 없음 → unsupported)", _iq["trigger"]["property_path"], "unsupported")
# 최종 리뷰 #5 미러: Quartz initialize-schema=always 는 업무 스키마 전략을 바꾸지 않는다 (자체 탐지)
check("REQ-107d: 자체 탐지 — spring.quartz.jdbc.initialize-schema=always 만 → ddl_strategy files",
      _sched(SCHED_SRC, _SETTLE, app_props="spring.quartz.jdbc.initialize-schema=always\n")["isolation"]["ddl_strategy"], "files")
check("REQ-107d: 자체 탐지 — spring.sql.init.mode=always → app_migration",
      _sched(SCHED_SRC, _SETTLE, app_props="spring.sql.init.mode=always\n")["isolation"]["ddl_strategy"], "app_migration")
_hp = _sched({"com/example/s/HTTPPoller.java": """package com.example.s;
import org.springframework.scheduling.annotation.Scheduled;
public class HTTPPoller { @Scheduled(cron = "0 0 5 * * *") public void run() {} }"""}, "com.example.s.HTTPPoller#run")
check("REQ-144d: file_stem 공용 규칙 (HTTPPoller#run → http-poller-run)", _hp["file_stem"], "http-poller-run")
_gm = _sched({"com/example/s/Gen.java": """package com.example.s;
import java.util.*; import org.springframework.scheduling.annotation.Scheduled;
public class Gen { @Scheduled(cron = "0 0 5 * * *") public <T extends Comparable<T>> List<T> multi(Map<String, List<T>> m) { return null; } }"""}, "com.example.s.Gen#multi")
check("REQ-101c: 중첩 제네릭 signature", _gm["start_method"]["signature"], "List<T> multi(Map<String, List<T>> m)")

# 렌더링 (Markdown)
_md = render.to_markdown(s2)
check("REQ-101a: Markdown 스케줄 섹션", all(h in _md for h in ("## 트리거", "## 격리", "## 동거 작업", "## 경고")), True)
check("REQ-101a: Markdown 에 스케줄 진입점은 Step 구조 섹션 없음", "## Step 구조" in _md, False)
check("REQ-104a: quartz Markdown 렌더", all(h in render.to_markdown(q) for h in ("## 트리거", "settle.nightlyTrigger")), True)

# CLI: --list 집계 / exit 계약 / 상호배타 (REQ-109)
_CLI = _SKILL / "cli.py"


def _cli(args, root):
    return _subprocess.run([sys.executable, str(_CLI), "--path", str(root)] + args, capture_output=True, text=True)


def _json_of(text):
    return _json.JSONDecoder().raw_decode(text[text.index("{"):])[0]


_lroot = _project({**SCHED_SRC, **QUARTZ_SRC}, app_yml=APP_YML)
_lr = _cli(["--list", "--no-save"], _lroot)
_ld = _json_of(_lr.stdout)
check("REQ-109a: --list kinds 집계 + exit 0 (스케줄 진입점만 있어도)", (_lr.returncode, _ld["kinds"]), (0, {"batch_job": 0, "runner": 0, "scheduled_method": 4, "quartz_job": 1}))
_lr2 = _cli(["--list"], _lroot)
check("REQ-109a: index.json 에 kinds 저장", _json.loads((_lroot / ".bbtg" / "artifacts" / "batch-map" / "index.json").read_text(encoding="utf-8"))["kinds"]["scheduled_method"], 4)
_eroot = _project({"com/example/s/Empty.java": "package com.example.s; public class Empty {}"}, app_yml=APP_YML)
_er = _cli(["--list", "--no-save"], _eroot)
check("REQ-109b: 진입점이 전혀 없으면 exit 2 + 진입점 없음", (_er.returncode, "진입점 없음" in _er.stderr), (2, True))
_mr = _cli(["--list", "--quartz", "x"], _lroot)
check("REQ-109c: --list 와 --quartz 상호배타", (_mr.returncode, "not allowed with" in _mr.stderr), (2, True))
_cr = _cli(["--scheduled", _SETTLE, "--no-save"], _lroot)
check("REQ-101a: CLI --scheduled 출력", (_cr.returncode, _json_of(_cr.stdout)["kind"]), (0, "scheduled_method"))
_cq = _cli(["--quartz", "settle.nightly", "--no-save", "--isolation", "lock"], _lroot)
check("REQ-106d: CLI --quartz --isolation lock", (_cq.returncode, _json_of(_cq.stdout)["isolation"]["mode"]), (0, "lock"))
_cp = _cli(["--scheduled", _SETTLE, "--no-save", "--prefer-property"], _lroot)
check("REQ-111a: CLI --prefer-property", _json_of(_cp.stdout)["trigger"]["prefer"], "property")
_cn = _cli(["--scheduled", "com.example.s.Nope#x", "--no-save"], _lroot)
check("REQ-101a: 없는 진입점 → exit 1", _cn.returncode, 1)
_cs = _cli(["--scheduled", _SETTLE], _lroot)
check("REQ-101a: CLI 저장 산출물 .json/.md", ((_lroot / ".bbtg" / "artifacts" / "batch-map" / "settle-scheduler-settle-daily.json").exists(), (_lroot / ".bbtg" / "artifacts" / "batch-map" / "settle-scheduler-settle-daily.md").exists()), (True, True))
_cov = _cli(["--scheduled", _SETTLE, "--parallel-override", "unknown"], _lroot)
check("REQ-110a: CLI --parallel-override 적용", _json_of(_cov.stdout)["parallel_safety"]["verdict"], "unknown")
_cfp = _cli(["--scheduled", _SETTLE], _lroot)
check("REQ-110a: Fast path — 이전 override 보존", _json_of(_cfp.stdout)["parallel_safety"]["verdict"], "unknown")

# ─── 메시지 리스너 탐지 (3a차 REQ-201~207, 213) ───────────────────────────────
from common_lib import spring_props as _sprops  # noqa: E402
try:
    detect_listener = _load("detect_listener")
except (FileNotFoundError, OSError):
    detect_listener = None
_REPO = _SKILL.parent.parent
_LFIX = _REPO / "tests" / "springboot-listener"
_LSTATIC = _REPO / "tests" / "validate-fixtures" / "listener-static"
_LPKG = "com.example.order.listener."


def _lis(root, name, profiles=(), cli_props=None, isolation=None):
    if detect_listener is None:
        return {}
    root = Path(root)
    build = (root / "pom.xml").read_text(encoding="utf-8") if (root / "pom.xml").exists() else ""
    props = _sprops.resolve(root, list(profiles), cli_props or {})
    try:
        return detect_listener.analyze_listener(name, root / "src" / "main" / "java", PARSER, build, root, detect_sched, props, isolation=isolation)
    except Exception as exc:                  # 미구현(red) 단계에서도 나머지 체크가 돌도록
        return {"_error": repr(exc)}


def _lscan(root, profiles=(), cli_props=None):
    if detect_listener is None:
        return []
    root = Path(root)
    try:
        return detect_listener.scan_listeners(root / "src" / "main" / "java", PARSER, root, detect_sched, _sprops.resolve(root, list(profiles), cli_props or {}))
    except Exception as exc:
        return [{"_error": repr(exc)}]


def _dig(d, *keys):
    for k in keys:
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def _sub(d, keys):
    return {k: d.get(k) for k in keys} if isinstance(d, dict) else None


_KIMP = "package com.example.k;\nimport org.springframework.kafka.annotation.*; import org.springframework.stereotype.Component; import org.springframework.messaging.handler.annotation.*;\n"
_RIMP = "package com.example.r;\nimport org.springframework.amqp.rabbit.annotation.*; import org.springframework.stereotype.Component;\n"

# REQ-201 / REQ-202: --list 행 (fixture)
_lrows = _lscan(_LFIX)
_lk = sorted(r.get("name", "") for r in _lrows if r.get("kind") == "message_listener" and r.get("broker") == "kafka")
check("REQ-201a: fixture Kafka 리스너 6건 message_listener/kafka", _lk, sorted(_LPKG + n for n in (
    "OrderEventListener#onOrderCreated", "PaymentListener#onPayment", "StatsListener#onPageView",
    "AuditListener#onAudit", "CouponListener#onCoupon", "SlowListener#onSlow")))
_lrb = sorted(r.get("name", "") for r in _lrows if r.get("kind") == "message_listener" and r.get("broker") == "rabbitmq")
check("REQ-202a: fixture Rabbit 리스너 3건 message_listener/rabbitmq", _lrb, sorted(_LPKG + n for n in (
    "InventoryListener#onStock", "TallyListener#onTally", "SlowRabbitListener#onSlow")))
check("REQ-201a: --list 행에 destination", next((r.get("destination") for r in _lrows if r.get("name") == _LPKG + "OrderEventListener#onOrderCreated"), None), "orders")

# REQ-201b: 클래스 수준 @KafkaListener + @KafkaHandler 2개
_mh_root = _project({"com/example/k/Multi.java": _KIMP + """@Component
@KafkaListener(topics = "t", groupId = "g-multi")
public class Multi {
    @KafkaHandler public void onString(String message) { }
    @KafkaHandler public void onInteger(Integer number) { }
    public void helper() { }
}"""}, app_yml="")
_mh_rows = sorted(r.get("name", "") for r in _lscan(_mh_root))
check("REQ-201b: 클래스 수준 리스너 + @KafkaHandler 2개 → 진입점 2건", _mh_rows, ["com.example.k.Multi#onInteger", "com.example.k.Multi#onString"])
_mh_a, _mh_b = _lis(_mh_root, "com.example.k.Multi#onString"), _lis(_mh_root, "com.example.k.Multi#onInteger")
check("REQ-201b: 두 진입점 모두 destination.name == t, group 상속, competing_peers 비어 있음",
      (_dig(_mh_a, "destination", "name"), _dig(_mh_b, "destination", "name"), _dig(_mh_a, "group", "id"), _mh_a.get("competing_peers"), _mh_b.get("competing_peers")),
      ("t", "t", "g-multi", [], []))
check("REQ-201b: @KafkaHandler 페이로드 타입", (_dig(_mh_a, "payload", "type"), _dig(_mh_b, "payload", "type")), ("String", "Integer"))
check("REQ-201b: 정적 MultiHandler 도 2건", sorted(n for n in (r.get("name", "") for r in _lscan(_LSTATIC)) if "MultiHandler" in n),
      ["com.example.stat.MultiHandler#onInteger", "com.example.stat.MultiHandler#onString"])

# REQ-201c: batch-map 이름 규칙 (fixture)
_lo = _lis(_LFIX, _LPKG + "OrderEventListener#onOrderCreated")
check("REQ-201c: kind/broker/name", (_lo.get("kind"), _lo.get("broker"), _lo.get("name")), ("message_listener", "kafka", _LPKG + "OrderEventListener#onOrderCreated"))
check("REQ-201c: file_stem / pascal_name", (_lo.get("file_stem"), _lo.get("pascal_name")), ("order-event-listener-on-order-created", "OrderEventListenerOnOrderCreated"))
check("REQ-201c: start_method.signature + transactional", (_dig(_lo, "start_method", "signature"), _dig(_lo, "start_method", "transactional"), _dig(_lo, "start_method", "async")),
      ("void onOrderCreated(OrderCreated event)", True, False))
check("REQ-201c: payload record 컴포넌트", (_dig(_lo, "payload", "type"), _dig(_lo, "payload", "fields")),
      (_LPKG + "OrderCreated", [{"name": "orderId", "java_type": "String"}, {"name": "amount", "java_type": "BigDecimal"}]))
check("REQ-201c: container 기본 팩토리·ack_mode", (_dig(_lo, "container", "factory"), _dig(_lo, "container", "ack_mode")), ("kafkaListenerContainerFactory", "BATCH"))

# REQ-201d: 다중 토픽 (정적 소스 MultiTopic)
_lmt = _lis(_LSTATIC, "com.example.stat.MultiTopic#onMulti")
check("REQ-201d: topics={m1,m2} → name m1, extra_topics [m2]", (_dig(_lmt, "destination", "name"), _dig(_lmt, "destination", "extra_topics")), ("m1", ["m2"]))

# REQ-202b: @QueueBinding route + DLQ (fixture InventoryListener)
_li = _lis(_LFIX, _LPKG + "InventoryListener#onStock")
check("REQ-202b: broker rabbitmq, destination.name = 해석된 큐", (_li.get("broker"), _dig(_li, "destination", "name"), _dig(_li, "destination", "property")), ("rabbitmq", "stock.q", "app.rabbit.stock-queue"))
check("REQ-202b: routes.input", _dig(_li, "rabbit", "routes", "input"),
      {"vhost": "/", "exchange": "inventory", "exchange_type": "topic", "routing_key": "stock.updated", "queue": "stock.q", "binding_arguments": {}})
check("REQ-202b: queue_arguments 에 x-dead-letter-exchange", _dig(_li, "rabbit", "queue_arguments"),
      {"x-dead-letter-exchange": "inventory.dlx", "x-dead-letter-routing-key": "stock.dead"})
check("REQ-202b: routes.dlq (Binding 빈으로 큐 대응)", _dig(_li, "rabbit", "routes", "dlq"),
      {"vhost": "/", "exchange": "inventory.dlx", "exchange_type": "direct", "routing_key": "stock.dead", "queue": "stock.dlq", "binding_arguments": {}})
check("REQ-202b: ack_mode 기본 AUTO, container.factory", (_dig(_li, "rabbit", "ack_mode"), _dig(_li, "container", "factory")), ("AUTO", "retryingFactory"))

# REQ-202c: queuesToDeclare / queues → 기본 exchange
_lt = _lis(_LFIX, _LPKG + "TallyListener#onTally")
check("REQ-202c: queuesToDeclare=@Queue(${…}) → exchange '' + routing_key 큐", (_dig(_lt, "rabbit", "routes", "input", "exchange"), _dig(_lt, "rabbit", "routes", "input", "routing_key"), _dig(_lt, "destination", "name")),
      ("", "tally.q", "tally.q"))
_lsr = _lis(_LFIX, _LPKG + "SlowRabbitListener#onSlow")
check("REQ-202c: queues=\"slow.q\" → exchange '' + routing_key slow.q", (_dig(_lsr, "rabbit", "routes", "input", "exchange"), _dig(_lsr, "rabbit", "routes", "input", "routing_key"), _dig(_lsr, "rabbit", "routes", "dlq")),
      ("", "slow.q", None))

# REQ-202d: @SendTo 기본 exchange 회신
_ldr = _lis(_LSTATIC, "com.example.stat.DefaultExchangeReply#onRequest")
check("REQ-202d: @SendTo(\"replyQueue\") → routes.reply.observe unsupported", (_dig(_ldr, "rabbit", "routes", "reply", "observe"), _dig(_ldr, "rabbit", "routes", "reply", "routing_key")), ("unsupported", "replyQueue"))
check("REQ-202d: 기본 exchange 회신 경고", any("기본 exchange" in w for w in _ldr.get("warnings") or []), True)
_rx_root = _project({"com/example/r/Rx.java": _RIMP + """import org.springframework.messaging.handler.annotation.SendTo;
@Component public class Rx {
    @RabbitListener(queues = {"in.q"}) @SendTo("out.ex/out.key") public String on(String s) { return s; }
    @RabbitListener(queues = "plain.q") public void plain(org.springframework.amqp.core.Message m) { }
}"""}, app_yml="")
_rx = _lis(_rx_root, "com.example.r.Rx#on")
check("REQ-202d: @SendTo(\"ex/key\") → reply route 분해 (observe 없음)", (_dig(_rx, "rabbit", "routes", "reply", "exchange"), _dig(_rx, "rabbit", "routes", "reply", "routing_key"), _dig(_rx, "rabbit", "routes", "reply", "observe")),
      ("out.ex", "out.key", None))
check("REQ-202c: queues = {\"in.q\"} 배열 + Rabbit Message 페이로드는 String", (_dig(_rx, "destination", "name"), _dig(_lis(_rx_root, "com.example.r.Rx#plain"), "payload", "type")), ("in.q", "String"))

# REQ-203: 목적지·group 해석
check("REQ-203a: ${app.kafka.order-topic} → orders, externalized, application", _sub(_lo.get("destination"), ("name", "externalized", "property", "source")),
      {"name": "orders", "externalized": True, "property": "app.kafka.order-topic", "source": "application"})
check("REQ-203a: group order-svc / groupId", (_dig(_lo, "group", "id"), _dig(_lo, "group", "source")), ("order-svc", "groupId"))
_lp = _lis(_LFIX, _LPKG + "PaymentListener#onPayment")
check("REQ-203b: topics=\"payments\" → externalized false", (_dig(_lp, "destination", "name"), _dig(_lp, "destination", "externalized")), ("payments", False))
_gr_root = _project({"com/example/k/G.java": _KIMP + """@Component public class G {
    @KafkaListener(topics = "g1", groupId = "by-attr", id = "by-id") public void a(String m) { }
    @KafkaListener(topics = "g2", id = "by-id") public void b(String m) { }
    @KafkaListener(topics = "g3") public void c(String m) { }
    @KafkaListener(topics = "g4", properties = {"group.id=by-prop"}) public void d(String m) { }
    @KafkaListener(topics = "g5", id = "not-group", idIsGroup = false) public void e(String m) { }
}"""}, app_yml="spring:\n  kafka:\n    consumer:\n      group-id: by-default\n")
check("REQ-203c: groupId 우선", _sub(_lis(_gr_root, "com.example.k.G#a").get("group"), ("id", "source")), {"id": "by-attr", "source": "groupId"})
check("REQ-203c: id (idIsGroup 기본 true)", _sub(_lis(_gr_root, "com.example.k.G#b").get("group"), ("id", "source")), {"id": "by-id", "source": "id"})
check("REQ-203c: spring.kafka.consumer.group-id", _sub(_lis(_gr_root, "com.example.k.G#c").get("group"), ("id", "source")), {"id": "by-default", "source": "consumer-group-id"})
check("REQ-203c: properties group.id", _sub(_lis(_gr_root, "com.example.k.G#d").get("group"), ("id", "source")), {"id": "by-prop", "source": "properties"})
check("REQ-203c: idIsGroup=false 면 id 를 건너뜀", _sub(_lis(_gr_root, "com.example.k.G#e").get("group"), ("id", "source")), {"id": "by-default", "source": "consumer-group-id"})
check("REQ-203c: container.id 기록", _dig(_lis(_gr_root, "com.example.k.G#e"), "container", "id"), "not-group")
_lmg = _lis(_LSTATIC, "com.example.stat.MissingGroupListener#onMissing")
check("REQ-203d: groupId=${missing.group} 미해석 → unsupported + 사유에 키", (_lmg.get("generation"), any("missing.group" in r for r in _lmg.get("generation_reasons") or [])), ("unsupported", True))
check("REQ-203d: 미해석 group.id 는 unknown", _dig(_lmg, "group", "id"), "unknown")
_nt_root = _project({"com/example/k/N.java": _KIMP + """@Component public class N {
    @KafkaListener(topics = "${no.such.topic}", groupId = "g") public void a(String m) { }
}"""}, app_yml="")
_nt = _lis(_nt_root, "com.example.k.N#a")
check("REQ-203d: 미해석 목적지 → unsupported + 사유에 키", (_nt.get("generation"), any("no.such.topic" in r for r in _nt.get("generation_reasons") or []), _dig(_nt, "destination", "name")), ("unsupported", True, "unknown"))
check("REQ-203d: --prop 으로 해석하면 supported", (_lis(_nt_root, "com.example.k.N#a", cli_props={"no.such.topic": "x"}).get("generation")), "supported")
_CONST_L = {"com/example/k/C.java": _KIMP + """@Component public class C {
    @KafkaListener(topics = Topics.ORDERS, groupId = Topics.G) public void a(String m) { }
}"""}
_cu = _lis(_project(dict(_CONST_L), app_yml=""), "com.example.k.C#a")
check("REQ-203d: 다른 클래스 상수 미해석 → unknown + unsupported + 사유 '상수 … 미해석'",
      (_dig(_cu, "destination", "name"), _dig(_cu, "group", "id"), _cu.get("generation"),
       any("상수 Topics.ORDERS 미해석" in r for r in _cu.get("generation_reasons") or []), any("상수 Topics.G 미해석" in r for r in _cu.get("generation_reasons") or [])),
      ("unknown", "unknown", "unsupported", True, True))
_cr_files = dict(_CONST_L)
_cr_files["com/example/k/Topics.java"] = 'package com.example.k;\npublic final class Topics { public static final String ORDERS = "orders"; public static final String G = "g-orders"; }'
_cr = _lis(_project(_cr_files, app_yml=""), "com.example.k.C#a")
check("REQ-203d: 다른 클래스 static final String 상수 1단계 해석", (_dig(_cr, "destination", "name"), _dig(_cr, "destination", "externalized"), _dig(_cr, "group", "id"), _cr.get("generation")),
      ("orders", False, "g-orders", "supported"))
_lgp = _lis(_LSTATIC, "com.example.stat.GroupPropListener#onAttr")
check("REQ-203e: groupId 가 properties group.id 보다 우선", _sub(_lgp.get("group"), ("id", "source")), {"id": "g-attr", "source": "groupId"})
_ao_root = _project({"com/example/k/A.java": _KIMP + """@Component public class A {
    @KafkaListener(topics = "ao1", groupId = "g1", properties = "auto.offset.reset=latest") public void a(String m) { }
    @KafkaListener(topics = "ao2", groupId = "g2") public void b(String m) { }
}"""}, app_yml="spring:\n  kafka:\n    consumer:\n      auto-offset-reset: earliest\n")
_ao_none = _project({"com/example/k/A.java": _KIMP + """@Component public class A {
    @KafkaListener(topics = "ao3", groupId = "g3") public void c(String m) { }
}"""}, app_yml="")
check("REQ-203f: auto.offset.reset 우선순위 (리스너 properties > consumer 프로퍼티 > latest)",
      (_dig(_lis(_ao_root, "com.example.k.A#a"), "group", "auto_offset_reset"), _dig(_lis(_ao_root, "com.example.k.A#b"), "group", "auto_offset_reset"),
       _dig(_lis(_ao_none, "com.example.k.A#c"), "group", "auto_offset_reset")), ("latest", "earliest", "latest"))
check("REQ-203f: 정적 EarliestListener → earliest", _dig(_lis(_LSTATIC, "com.example.stat.EarliestListener#onEarly"), "group", "auto_offset_reset"), "earliest")

# REQ-204a: --spring-profile 이 목적지 해석에 반영된다
_pf_root = _project({"com/example/k/P.java": _KIMP + """@Component public class P {
    @KafkaListener(topics = "${a.t}", groupId = "g") public void a(String m) { }
    @KafkaListener(topics = "${a.none:fallback}", groupId = "g2") public void b(String m) { }
}"""}, app_yml="a:\n  t: base\n")
(_pf_root / "src/main/resources/application-dev.yml").write_text("a:\n  t: dev\n", encoding="utf-8")
check("REQ-204a: --spring-profile dev → destination dev/profile:dev", _sub(_lis(_pf_root, "com.example.k.P#a", profiles=["dev"]).get("destination"), ("name", "source")), {"name": "dev", "source": "profile:dev"})
check("REQ-204b: --prop a.t=cli → cli/prop", _sub(_lis(_pf_root, "com.example.k.P#a", profiles=["dev"], cli_props={"a.t": "cli"}).get("destination"), ("name", "source")), {"name": "cli", "source": "prop"})
check("REQ-204c: ${a.none:fallback} → fallback/default", _sub(_lis(_pf_root, "com.example.k.P#b").get("destination"), ("name", "source", "default")), {"name": "fallback", "source": "default", "default": "fallback"})

# REQ-205: 오류 처리
check("REQ-205a: Order DefaultErrorHandler + FixedBackOff(200,2) → max_attempts 3 + orders.DLT",
      (_dig(_lo, "error_handling", "handler"), _dig(_lo, "error_handling", "backoff"), _dig(_lo, "error_handling", "dlt", "topic")),
      ("DefaultErrorHandler", {"kind": "fixed", "interval_ms": 200, "max_attempts": 3}, "orders.DLT"))
check("REQ-205a: non_retryable 에 InvalidOrderException FQN", _dig(_lo, "error_handling", "non_retryable"), [_LPKG + "InvalidOrderException"])
check("REQ-205a: Payment 도 같은 빈 → max_attempts 3, payments.DLT", (_dig(_lp, "error_handling", "backoff", "max_attempts"), _dig(_lp, "error_handling", "dlt", "topic")), (3, "payments.DLT"))
_lam_root = _project({"com/example/k/L.java": _KIMP + """@Component public class L {
    @KafkaListener(topics = "lam", groupId = "g") public void a(String m) { }
}""", "com/example/k/Cfg.java": """package com.example.k;
import org.springframework.context.annotation.*; import org.springframework.kafka.listener.*; import org.springframework.util.backoff.*;
@Configuration public class Cfg {
    @Bean public DefaultErrorHandler eh(org.springframework.kafka.core.KafkaTemplate<Object, Object> t) {
        return new DefaultErrorHandler(new DeadLetterPublishingRecoverer(t, (rec, ex) -> new org.apache.kafka.common.TopicPartition(rec.topic() + ".bad", rec.partition())),
                new ExponentialBackOff(100L, 2.0));
    }
}"""}, app_yml="")
_lam = _lis(_lam_root, "com.example.k.L#a")
check("REQ-205b: DLPR 목적지 리졸버 람다 → dlt.topic unknown + 경고", (_dig(_lam, "error_handling", "dlt", "topic"), any("리졸버" in w for w in _lam.get("warnings") or [])), ("unknown", True))
check("REQ-205b: ExponentialBackOff → kind exponential", _sub(_dig(_lam, "error_handling", "backoff"), ("kind", "interval_ms")), {"kind": "exponential", "interval_ms": 100})
check("REQ-205c: Inventory retry 3 + RejectAndDontRequeueRecoverer", _sub(_dig(_li, "error_handling", "retry"), ("max_attempts", "recoverer")), {"max_attempts": 3, "recoverer": "RejectAndDontRequeueRecoverer"})
check("REQ-205c: Inventory error_handling.dlq 큐", _dig(_li, "error_handling", "dlq", "queue"), "stock.dlq")
_rr_root = _project({"com/example/r/P.java": _RIMP + """@Component public class P {
    @RabbitListener(queues = "p.q") public void on(String s) { }
}"""}, app_yml="spring:\n  rabbitmq:\n    listener:\n      simple:\n        retry:\n          enabled: true\n          max-attempts: 4\n")
check("REQ-205c: spring.rabbitmq.listener.simple.retry.* 프로퍼티", _sub(_dig(_lis(_rr_root, "com.example.r.P#on"), "error_handling", "retry"), ("max_attempts", "recoverer", "source")),
      {"max_attempts": 4, "recoverer": "RejectAndDontRequeueRecoverer", "source": "properties"})
_lc = _lis(_LFIX, _LPKG + "CouponListener#onCoupon")
check("REQ-205a: @RetryableTopic → retryable_topic + dlt coupons-dlt", (_sub(_dig(_lc, "error_handling", "retryable_topic"), ("attempts", "backoff_ms", "dlt_topic_suffix")), _dig(_lc, "error_handling", "dlt", "topic")),
      ({"attempts": 2, "backoff_ms": 200, "dlt_topic_suffix": "-dlt"}, "coupons-dlt"))

# REQ-206a: 회신
check("REQ-206a: Payment @SendTo → reply.destination payment-results", _dig(_lp, "reply", "destination"), "payment-results")
check("REQ-206a: @SendTo 없으면 reply null", _lo.get("reply", "missing"), None)

# REQ-207: 직렬화
check("REQ-207a: ErrorHandlingDeserializer + delegate JsonDeserializer", _sub(_lo.get("serialization"), ("format", "error_handling_deserializer", "type_header")),
      {"format": "json", "error_handling_deserializer": True, "type_header": None})
_sd_root = _project({"com/example/k/S.java": _KIMP + """@Component public class S {
    @KafkaListener(topics = "s", groupId = "g") public void a(String m) { }
}"""}, app_yml="spring:\n  kafka:\n    consumer:\n      value-deserializer: org.apache.kafka.common.serialization.StringDeserializer\n")
check("REQ-207b: StringDeserializer → string", _sub(_lis(_sd_root, "com.example.k.S#a").get("serialization"), ("format", "error_handling_deserializer")), {"format": "string", "error_handling_deserializer": False})
_th_root = _project({"com/example/k/T.java": _KIMP + """import org.apache.kafka.clients.consumer.ConsumerRecord;
@Component public class T {
    @KafkaListener(topics = "th", groupId = "g") public void a(ConsumerRecord<String, Evt> rec, @Header("x") String h) { }
}""", "com/example/k/Evt.java": "package com.example.k;\npublic class Evt { private String code; private static final long X = 1; private Long count; }"},
    app_yml="spring:\n  kafka:\n    consumer:\n      value-deserializer: org.springframework.kafka.support.serializer.JsonDeserializer\n")
_th = _lis(_th_root, "com.example.k.T#a")
check("REQ-207c: JsonDeserializer + 기본 타입 없음 + type header → type_header DTO FQN", _sub(_th.get("serialization"), ("format", "type_header", "type_headers")),
      {"format": "json", "type_header": "com.example.k.Evt", "type_headers": True})
check("REQ-207c: ConsumerRecord<K,V> → V, @Header 제외, 클래스 필드(static 제외)", (_dig(_th, "payload", "type"), _dig(_th, "payload", "fields")),
      ("com.example.k.Evt", [{"name": "code", "java_type": "String"}, {"name": "count", "java_type": "Long"}]))
check("REQ-207d: Rabbit Jackson2JsonMessageConverter 빈 → json", _dig(_li, "serialization", "format"), "json")
check("REQ-207d: 변환기 빈 없음 → string", _dig(_lis(_rr_root, "com.example.r.P#on"), "serialization", "format"), "string")

# REQ-213a: JMS/SQS 정적 탐지
_srows = {r.get("name"): r for r in _lscan(_LSTATIC)}
_jr, _sr = _srows.get("com.example.stat.JmsLegacyListener#onLegacy") or {}, _srows.get("com.example.stat.SqsListenerX#onMessage") or {}
check("REQ-213a: --list JMS 행", (_jr.get("broker"), _jr.get("destination"), _jr.get("runtime_verified"), _jr.get("generation")), ("jms", "legacy", False, "unsupported"))
check("REQ-213a: --list SQS 행", (_sr.get("broker"), _sr.get("destination"), _sr.get("runtime_verified"), _sr.get("generation")), ("sqs", "q", False, "unsupported"))
_lj = _lis(_LSTATIC, "com.example.stat.JmsLegacyListener#onLegacy")
check("REQ-213a: JMS batch-map 사유", (_lj.get("broker"), _dig(_lj, "destination", "name"), _lj.get("runtime_verified"), _lj.get("generation"), any("런타임 미검증" in r for r in _lj.get("generation_reasons") or [])),
      ("jms", "legacy", False, "unsupported", True))
check("REQ-213a: Kafka 행은 runtime_verified true", next((r.get("runtime_verified") for r in _lrows if r.get("broker") == "kafka"), None), True)
_lpat = _lis(_LSTATIC, "com.example.stat.PatternListener#onPattern")
check("REQ-201a: topicPattern → unsupported 등재", (_lpat.get("generation"), any("topicPattern" in r for r in _lpat.get("generation_reasons") or [])), ("unsupported", True))
check("REQ-201a: 없는 리스너 → JobNotFound", "not found" in _lis(_LFIX, _LPKG + "Nope#x").get("_error", ""), True)

# CLI: --listener / --listener-isolation / --spring-profile / --prop / --list kinds
_lcli = _cli(["--listener", _LPKG + "PaymentListener#onPayment", "--no-save"], _LFIX)
check("REQ-201c: CLI --listener exit 0 + message_listener", (_lcli.returncode, _json_of(_lcli.stdout).get("kind") if _lcli.returncode == 0 else _lcli.stderr[-300:]), (0, "message_listener"))
_li_cli = _cli(["--list", "--listener-isolation", "serialized", "--no-save"], _LFIX)
check("REQ-204d: --listener-isolation 을 --listener 없이 → exit 2", _li_cli.returncode, 2)
_pcli = _cli(["--listener", "com.example.k.P#a", "--spring-profile", "dev", "--prop", "a.t=cli", "--no-save"], _pf_root)
check("REQ-204b: CLI --spring-profile + --prop", _dig(_json_of(_pcli.stdout), "destination", "source") if _pcli.returncode == 0 else _pcli.stderr[-300:], "prop")
_bad_prop = _cli(["--listener", "com.example.k.P#a", "--prop", "noequals", "--no-save"], _pf_root)
check("REQ-204b: --prop 형식 오류 → exit 2", _bad_prop.returncode, 2)
_iso_cli = _cli(["--listener", "com.example.k.P#a", "--listener-isolation", "isolated_instance", "--no-save"], _pf_root)
check("REQ-204d: --listener 와 --listener-isolation 함께 → exit 0", _iso_cli.returncode, 0)
_lst = _cli(["--list", "--no-save"], _LFIX)
check("REQ-201a: CLI --list kinds.message_listener 9 + exit 0", (_lst.returncode, _json_of(_lst.stdout).get("kinds", {}).get("message_listener") if _lst.returncode == 0 else None), (0, 9))
_lonly = _cli(["--list", "--no-save"], _mh_root)
check("REQ-201a: 리스너만 있는 앱도 --list exit 0", _lonly.returncode, 0)

# ─── 리스너 판정 (3a차 Task 4: REQ-208~216, 274) ──────────────────────────────
import shutil as _shutil  # noqa: E402

_STARTUP_OK = {"injection_ok": True, "isolation_ok": True, "grant_ok": True, "recommended_allowance_seconds": 27}
_MYSQL_YML = "spring:\n  datasource:\n    url: jdbc:mysql://localhost:13307/appdb\n"


def _stage_startup(root, startup):
    d = Path(root) / ".bbtg" / "artifacts" / "test-env"
    d.mkdir(parents=True, exist_ok=True)
    (d / "listener-startup.json").write_text(_json.dumps(startup), encoding="utf-8")


def _lcopy(startup=None):
    """fixture 를 임시 디렉터리로 복사한다(.bbtg 산출물 제외) — 하네스가 남긴 listener-startup.json 에 영향받지 않게."""
    dst = Path(tempfile.mkdtemp()) / "springboot-listener"
    _shutil.copytree(_LFIX, dst, ignore=_shutil.ignore_patterns(".bbtg", "target"))
    if startup is not None:
        _stage_startup(dst, startup)
    return dst


def _lproj(java, app_yml="", ddl=None, startup=None):
    root = _project(java, app_yml=app_yml)
    if ddl is not None:
        (root / "db").mkdir(parents=True, exist_ok=True)
        (root / "db" / "schema.sql").write_text(ddl, encoding="utf-8")
    if startup is not None:
        _stage_startup(root, startup)
    return root


def _warned(entry, text):
    return any(text in w for w in (entry or {}).get("warnings") or [])


def _reasoned(entry, text):
    return any(text in r for r in (entry or {}).get("generation_reasons") or [])


def _peer_names(entry, key="competing_peers"):
    return sorted((p.get("name") if isinstance(p, dict) else p) for p in (entry or {}).get(key) or [])


_LF_S, _LF_N, _LF_BAD = _lcopy(_STARTUP_OK), _lcopy(), _lcopy({"injection_ok": True, "isolation_ok": False})

# REQ-208a / 210a / 209a / 216 / batch-map 산출 필드 — OrderEventListener
_jo = _lis(_LF_S, _LPKG + "OrderEventListener#onOrderCreated")
check("REQ-208a: orderId 가 mapper insert 인자로 흐름 → payload_field orderId", (_dig(_jo, "correlation", "mode"), _dig(_jo, "correlation", "field")), ("payload_field", "orderId"))
check("REQ-208a: candidates / numeric_fields", (_dig(_jo, "correlation", "candidates"), _dig(_jo, "correlation", "numeric_fields")), (["orderId"], []))
check("REQ-208a: 상관 컬럼 ORDER_LEDGER.order_id 를 근거에 기록", "ORDER_LEDGER.order_id" in (_dig(_jo, "correlation", "reason") or ""), True)
check("REQ-210a: payload_field + 경쟁 소비자 없음 → shared_correlated", (_dig(_jo, "isolation", "mode"), _dig(_jo, "isolation", "pending_choice")), ("shared_correlated", False))
check("REQ-209a: 기본 설정 → offset_commit", (_dig(_jo, "completion", "mode"), _dig(_jo, "completion", "extra_timeout_ms")), ("offset_commit", 0))
check("REQ-216b: shared_correlated → partitioned + partition_keys [orderId]", (_dig(_jo, "parallel_safety", "verdict"), _dig(_jo, "parallel_safety", "partition_keys")), ("partitioned", ["orderId"]))
check("REQ-216b: parallel_safety.tables = _method_tables (ORDER_LEDGER)", [t.get("name") for t in _dig(_jo, "parallel_safety", "tables") or []], ["ORDER_LEDGER"])
check("REQ-216a: coexisting 에 OutboxPublisher + shared_overrides 에 --app.outbox.cron=-",
      (any(c.get("name", "").endswith("OutboxPublisher#publishPending") for c in _jo.get("coexisting") or []), "--app.outbox.cron=-" in (_jo.get("shared_overrides") or [])), (True, True))
check("REQ-216a: run_schema true (MySQL) + schema_template", (_dig(_jo, "isolation", "run_schema"), _dig(_jo, "isolation", "schema_template")), (True, "orderdb_${TID}"))
check("REQ-248a: batch-map validation_branch / idempotent (Order: throw + ON DUPLICATE KEY)", (_jo.get("validation_branch"), _jo.get("idempotent")), (True, True))
check("REQ-248a: Order external_calls 없음", _jo.get("external_calls"), [])
_jp = _lis(_LF_S, _LPKG + "PaymentListener#onPayment")
check("REQ-248a: Payment external_calls [partner], validation_branch false", (_jp.get("external_calls"), _jp.get("validation_branch")), (["partner"], False))
check("REQ-208a: Payment paymentId → payload_field, 하드코딩 목적지여도 shared_correlated", (_dig(_jp, "correlation", "field"), _dig(_jp, "isolation", "mode")), ("paymentId", "shared_correlated"))
check("REQ-201c: 판정 필드 (judge 결과)", (_dig(_lo, "correlation", "mode"), _dig(_lo, "completion", "mode"), _lo.get("competing_peers"), _lo.get("fanout_peers")),
      ("payload_field", "offset_commit", [], []))

# REQ-208c / 210b~e — StatsListener, AuditListener, TallyListener
_js = _lis(_LF_S, _LPKG + "StatsListener#onPageView")
check("REQ-208c: 집계형 upsert(view_count = view_count + 1) → none", (_dig(_js, "correlation", "mode"), "집계" in (_dig(_js, "correlation", "reason") or "")), ("none", True))
check("REQ-210b: none + 외부화 + injection_ok·isolation_ok → isolated_instance", (_dig(_js, "isolation", "mode"), _dig(_js, "injection", "supported"), _dig(_js, "injection", "isolation_ok")),
      ("isolated_instance", True, True))
check("REQ-216b: isolated_instance → partitioned", _dig(_js, "parallel_safety", "verdict"), "partitioned")
_jsb = _lis(_LF_BAD, _LPKG + "StatsListener#onPageView")
check("REQ-210c: isolation_ok == false → serialized", (_dig(_jsb, "isolation", "mode"), "isolation_ok" in (_dig(_jsb, "isolation", "reason") or "")), ("serialized", True))
_jsn = _lis(_LF_N, _LPKG + "StatsListener#onPageView")
check("REQ-210e: listener-startup.json 없음 → injection.supported unknown + 경고 + serialized",
      (_dig(_jsn, "injection", "supported"), _warned(_jsn, "listener-startup.json"), _dig(_jsn, "isolation", "mode")), ("unknown", True, "serialized"))
_ja = _lis(_LF_S, _LPKG + "AuditListener#onAudit")
check("REQ-208c: Audit UPDATE … SET total = total + #{n} → none", _dig(_ja, "correlation", "mode"), "none")
check("REQ-210d: none + 하드코딩 목적지 → serialized", (_dig(_ja, "isolation", "mode"), "하드코딩" in (_dig(_ja, "isolation", "reason") or "")), ("serialized", True))
check("REQ-216b: serialized → shared_scan", _dig(_ja, "parallel_safety", "verdict"), "shared_scan")
_jt = _lis(_LF_S, _LPKG + "TallyListener#onTally")
check("REQ-210b: Rabbit queuesToDeclare 집계 + 외부화 → isolated_instance", (_dig(_jt, "correlation", "mode"), _dig(_jt, "isolation", "mode")), ("none", "isolated_instance"))
_jinv = _lis(_LF_S, _LPKG + "InventoryListener#onStock")
check("REQ-208a: Inventory sku → payload_field (Rabbit) + shared_correlated", (_dig(_jinv, "correlation", "field"), _dig(_jinv, "isolation", "mode")), ("sku", "shared_correlated"))
check("REQ-209a: Rabbit AUTO → offset_commit(큐 소진 장벽)", (_dig(_jinv, "completion", "mode"), "큐 소진" in (_dig(_jinv, "completion", "reason") or "")), ("offset_commit", True))
_jc = _lis(_LF_S, _LPKG + "CouponListener#onCoupon")
check("REQ-209b: @RetryableTopic(dltTopicSuffix=-dlt) → terminal_topic + dlt coupons-dlt", (_dig(_jc, "completion", "mode"), _dig(_jc, "error_handling", "dlt", "topic")), ("terminal_topic", "coupons-dlt"))

# REQ-208f / 209 / 211 / 214 — 정적 소스
def _sx(name):
    return _lis(_LSTATIC, "com.example.stat." + name)


_jsc = _sx("ShortColListener#onShort")
check("REQ-208f: 상관 후보 컬럼 VARCHAR(20) → 건너뛰고 경고, 다른 후보 없음 → none", (_dig(_jsc, "correlation", "mode"), _warned(_jsc, "컬럼 폭 20")), ("none", True))
check("REQ-209c: @Async → poll_only", _dig(_sx("AsyncListener#onA1"), "completion", "mode"), "poll_only")
check("REQ-209c: enable.auto.commit=true → poll_only", _dig(_sx("AutoCommitListener#onA2"), "completion", "mode"), "poll_only")
check("REQ-209c: Acknowledgment 를 실행기에 넘김 → poll_only", _dig(_sx("AsyncAckListener#onAck"), "completion", "mode"), "poll_only")
_jsm = _sx("SyncManualAck#onAck")
check("REQ-209g: MANUAL + 동기 ack.acknowledge() → offset_commit + 경고 'ack 미호출 가능성'", (_dig(_jsm, "completion", "mode"), _warned(_jsm, "ack 미호출 가능성")), ("offset_commit", True))
_jta = _sx("TimeAck#onTime")
check("REQ-209h: AckMode.TIME → offset_commit + extra_timeout_ms 5000", (_dig(_jta, "completion", "mode"), _dig(_jta, "completion", "extra_timeout_ms")), ("offset_commit", 5000))
check("REQ-209i: Rabbit MANUAL + basicAck 실행기 위임 → poll_only", _dig(_sx("RabbitAsyncAck#onAck"), "completion", "mode"), "poll_only")
_jca, _jcb = _sx("CompetingA#onShared"), _sx("CompetingB#onShared")
check("REQ-211a: 같은 토픽·같은 group 두 메서드 → 서로를 competing_peers 에 기록", (_peer_names(_jca), _peer_names(_jcb)),
      (["com.example.stat.CompetingB#onShared"], ["com.example.stat.CompetingA#onShared"]))
_jra, _jrb = _sx("RabbitCompetingA#onShared"), _sx("RabbitCompetingB#onShared")
check("REQ-211b: 같은 큐 두 Rabbit 메서드 → competing_peers", (_peer_names(_jra), _peer_names(_jrb)),
      (["com.example.stat.RabbitCompetingB#onShared"], ["com.example.stat.RabbitCompetingA#onShared"]))
check("REQ-211c: 경쟁 소비자 + 폴백 불가(startup 없음·하드코딩) → unsupported + 사유 '경쟁 소비자'", (_jca.get("generation"), _reasoned(_jca, "경쟁 소비자"), _jra.get("generation")),
      ("unsupported", True, "unsupported"))
_jbl = _sx("BatchListener#onBatch")
check("REQ-214a: 배치 리스너(List<…>) → unsupported + 사유", (_jbl.get("generation"), _reasoned(_jbl, "배치 리스너")), ("unsupported", True))
check("REQ-214b: transaction-id-prefix → 'Kafka 트랜잭션 — 원자성은 검증하지 않음' 경고", _warned(_sx("MultiTopic#onMulti"), "Kafka 트랜잭션 — 원자성은 검증하지 않음"), True)
_srows2 = _lscan(_LSTATIC)


def _srow(fragment):
    return next((r for r in _srows2 if fragment in (r.get("name") or "")), {})


check("REQ-214a: Kafka Streams → --list 행 broker kafka-streams + unsupported", (_srow("StreamsConfig").get("kind"), _srow("StreamsConfig").get("broker"), _srow("StreamsConfig").get("generation")),
      ("message_listener", "kafka-streams", "unsupported"))
check("REQ-214a: topicPattern / 배치 리스너 --list 행 unsupported", (_srow("PatternListener").get("generation"), _srow("BatchListener").get("generation")), ("unsupported", "unsupported"))
check("REQ-214b: Cloud Stream 함수형 바인딩 → --list 행 unsupported", (_srow("StreamFn").get("broker"), _srow("StreamFn").get("generation"), _srow("StreamFn").get("destination")), ("cloud-stream", "unsupported", "x"))
check("REQ-214b: Reactor Kafka(KafkaReceiver) → --list 행 unsupported", (_srow("ReactorRx").get("broker"), _srow("ReactorRx").get("generation")), ("reactor-kafka", "unsupported"))
check("REQ-215b: --list 리스너 행에 isolation.mode / completion.mode / runtime_verified 열",
      (_srow("AsyncListener").get("completion.mode"), "isolation.mode" in _srow("AsyncListener"), _srow("JmsLegacyListener").get("runtime_verified")), ("poll_only", True, False))
check("REQ-211c: --list 행에도 경쟁 소비자 unsupported", (_srow("CompetingA").get("generation"), _srow("RabbitCompetingB").get("generation")), ("unsupported", "unsupported"))
check("REQ-215b: --list 경고(LAST_WARNINGS)에 리스너 경고 포함", any("DefaultExchangeReply" in w and "기본 exchange" in w for w in detect_listener.LAST_WARNINGS) if detect_listener else False, True)

# REQ-208b: 숫자 상관
_NUM_SRC = _KIMP + """import org.apache.ibatis.annotations.*;
@Component public class Num {
    public record NumEvt(Long orderId) { }
    public record IntEvt(Integer id) { }
    @Mapper public interface NumMapper {
        @Insert("INSERT INTO NUM_T (order_id) VALUES (#{orderId})") void insert(@Param("orderId") Long orderId);
        @Insert("INSERT INTO INT_T (id) VALUES (#{id})") void insertInt(@Param("id") Integer id);
        @Insert("INSERT INTO NARROW_T (order_id) VALUES (#{orderId})") void insertNarrow(@Param("orderId") Long orderId);
    }
    private final NumMapper mapper;
    public Num(NumMapper mapper) { this.mapper = mapper; }
    @KafkaListener(topics = "n1", groupId = "g1") public void big(NumEvt e) { mapper.insert(e.orderId()); }
    @KafkaListener(topics = "n2", groupId = "g2") public void small(IntEvt e) { mapper.insertInt(e.id()); }
    @KafkaListener(topics = "n3", groupId = "g3") public void narrow(NumEvt e) { mapper.insertNarrow(e.orderId()); }
}"""
_num_root = _lproj({"com/example/k/Num.java": _NUM_SRC}, ddl="CREATE TABLE NUM_T (order_id BIGINT PRIMARY KEY);\nCREATE TABLE INT_T (id INT);\nCREATE TABLE NARROW_T (order_id INT);\n")
_jnb = _lis(_num_root, "com.example.k.Num#big")
check("REQ-208b: Long orderId + BIGINT 컬럼 → numeric_range", (_dig(_jnb, "correlation", "mode"), _dig(_jnb, "correlation", "field"), _dig(_jnb, "correlation", "numeric_fields")),
      ("numeric_range", "orderId", ["orderId"]))
check("REQ-210a: numeric_range → shared_correlated", _dig(_jnb, "isolation", "mode"), "shared_correlated")
_jns = _lis(_num_root, "com.example.k.Num#small")
check("REQ-208b: Integer id → none + 경고", (_dig(_jns, "correlation", "mode"), _warned(_jns, "Integer")), ("none", True))
_jnn = _lis(_num_root, "com.example.k.Num#narrow")
check("REQ-208b: Long 이지만 INT 컬럼 → none + 경고", (_dig(_jnn, "correlation", "mode"), _warned(_jnn, "INT")), ("none", True))

# REQ-208a: 상관 필드가 SELECT 로만 흐르고 쓰기에는 쓰이지 않음 → payload_field 금지 (fix round 1)
_sel_root = _lproj({"com/example/k/Sel.java": _KIMP + """import org.apache.ibatis.annotations.*;
@Component public class Sel {
    public record Evt(String orderId) { }
    @Mapper public interface SelMapper {
        @Select("SELECT msg FROM AUDIT_LOG WHERE order_id = #{orderId}") String find(@Param("orderId") String orderId);
        @Insert("INSERT INTO AUDIT_LOG (msg) VALUES ('seen')") void log();
        @Delete("DELETE FROM AUDIT_LOG WHERE order_id = #{orderId}") void purge(@Param("orderId") String orderId);
    }
    private final SelMapper mapper;
    public Sel(SelMapper mapper) { this.mapper = mapper; }
    @KafkaListener(topics = "sel", groupId = "g1") public void on(Evt e) { mapper.find(e.orderId()); mapper.log(); }
    @KafkaListener(topics = "del", groupId = "g2") public void del(Evt e) { mapper.purge(e.orderId()); }
}"""}, ddl="CREATE TABLE AUDIT_LOG (order_id VARCHAR(64), msg VARCHAR(64));")
_jsel = _lis(_sel_root, "com.example.k.Sel#on")
check("REQ-208a: 상관 후보가 SELECT 로만 흐름(쓰기 없음) → uncertain + 사유 '상관 필드가 DB 쓰기에 쓰이지 않음'",
      (_dig(_jsel, "correlation", "mode"), "상관 필드가 DB 쓰기에 쓰이지 않음" in (_dig(_jsel, "correlation", "reason") or ""), _dig(_jsel, "isolation", "mode")),
      ("uncertain", True, "serialized"))
check("REQ-208a: DELETE WHERE 키로 쓰이면 쓰기 접근 → payload_field", (_dig(_lis(_sel_root, "com.example.k.Sel#del"), "correlation", "mode")), "payload_field")
check("REQ-208a: fixture 판정 유지 (Order/Payment/Inventory/Coupon payload_field, Stats/Audit/Tally none)",
      [_dig(_lis(_LF_S, _LPKG + n), "correlation", "mode") for n in ("OrderEventListener#onOrderCreated", "PaymentListener#onPayment", "InventoryListener#onStock",
                                                                     "CouponListener#onCoupon", "StatsListener#onPageView", "AuditListener#onAudit", "TallyListener#onTally")],
      ["payload_field"] * 4 + ["none"] * 3)

# REQ-208d: String 페이로드 + objectMapper.readValue
_rv_root = _lproj({"com/example/k/Rv.java": _KIMP + """import com.fasterxml.jackson.databind.ObjectMapper; import org.apache.ibatis.annotations.*;
@Component public class Rv {
    public record Evt(String code, int n) { }
    @Mapper public interface RvMapper { @Insert("INSERT INTO RV_T (code) VALUES (#{code})") void save(@Param("code") String code); }
    private final RvMapper mapper; private final ObjectMapper objectMapper = new ObjectMapper();
    public Rv(RvMapper mapper) { this.mapper = mapper; }
    @KafkaListener(topics = "rv", groupId = "g") public void on(String payload) throws Exception {
        Evt evt = objectMapper.readValue(payload, Evt.class);
        mapper.save(evt.code());
    }
}"""}, ddl="CREATE TABLE RV_T (code VARCHAR(64));")
_jrv = _lis(_rv_root, "com.example.k.Rv#on")
check("REQ-208d: String 페이로드 + readValue(payload, Evt.class) → Evt 필드에서 후보", (_dig(_jrv, "correlation", "mode"), _dig(_jrv, "correlation", "field")), ("payload_field", "code"))

# REQ-209d/e/f/h/i: 완료 모드 (selftest 소스)
_ACK_SRC = _KIMP + """import org.springframework.context.annotation.*; import org.springframework.kafka.config.*; import org.springframework.kafka.listener.ContainerProperties;
@Configuration public class Ack {
    @Bean public ConcurrentKafkaListenerContainerFactory<String, String> ctFactory() {
        ConcurrentKafkaListenerContainerFactory<String, String> f = new ConcurrentKafkaListenerContainerFactory<>();
        f.getContainerProperties().setAckMode(ContainerProperties.AckMode.COUNT_TIME); return f; }
    @Bean public ConcurrentKafkaListenerContainerFactory<String, String> cFactory() {
        ConcurrentKafkaListenerContainerFactory<String, String> f = new ConcurrentKafkaListenerContainerFactory<>();
        f.getContainerProperties().setAckMode(ContainerProperties.AckMode.COUNT); return f; }
    @Bean public ConcurrentKafkaListenerContainerFactory<String, String> tFactory() {
        ConcurrentKafkaListenerContainerFactory<String, String> f = new ConcurrentKafkaListenerContainerFactory<>();
        f.getContainerProperties().setAckMode(ContainerProperties.AckMode.TIME); f.getContainerProperties().setAckTime(3000); return f; }
    @Bean public ConcurrentKafkaListenerContainerFactory<String, String> neverFactory() {
        ConcurrentKafkaListenerContainerFactory<String, String> f = new ConcurrentKafkaListenerContainerFactory<>();
        f.getContainerProperties().setAssignmentCommitOption(ContainerProperties.AssignmentCommitOption.NEVER); return f; }
    @KafkaListener(topics = "ct", groupId = "g-ct", containerFactory = "ctFactory") public void ct(String m) { }
    @KafkaListener(topics = "c", groupId = "g-c", containerFactory = "cFactory") public void c(String m) { }
    @KafkaListener(topics = "t", groupId = "g-t", containerFactory = "tFactory") public void t(String m) { }
    @KafkaListener(topics = "nv", groupId = "g-nv", containerFactory = "neverFactory") public void nv(String m) { }
}"""
_ack_root = _lproj({"com/example/k/Ack.java": _ACK_SRC})
_jct = _lis(_ack_root, "com.example.k.Ack#ct")
check("REQ-209d: AckMode.COUNT_TIME → offset_commit + extra_timeout_ms 5000", (_dig(_jct, "completion", "mode"), _dig(_jct, "completion", "extra_timeout_ms")), ("offset_commit", 5000))
check("REQ-209h: AckMode.COUNT → offset_commit + extra_timeout_ms 5000", (_dig(_lis(_ack_root, "com.example.k.Ack#c"), "completion", "mode"), _dig(_lis(_ack_root, "com.example.k.Ack#c"), "completion", "extra_timeout_ms")), ("offset_commit", 5000))
check("REQ-209h: AckMode.TIME + setAckTime(3000) → extra_timeout_ms 3000", _dig(_lis(_ack_root, "com.example.k.Ack#t"), "completion", "extra_timeout_ms"), 3000)
check("REQ-209f: assignmentCommitOption NEVER → 경고 '준비 게이트 휴리스틱'", _warned(_lis(_ack_root, "com.example.k.Ack#nv"), "준비 게이트 휴리스틱"), True)
check("REQ-209f: NEVER 가 없는 팩토리 리스너에는 경고 없음", _warned(_jct, "준비 게이트 휴리스틱"), False)
_rack_root = _lproj({"com/example/r/Rk.java": _RIMP + """import org.springframework.scheduling.annotation.Async; import com.rabbitmq.client.Channel;
@Component public class Rk {
    @RabbitListener(queues = "none.q", ackMode = "NONE") public void none(String s) { }
    @Async @RabbitListener(queues = "async.q", ackMode = "MANUAL") public void async(String s, Channel channel) throws Exception { channel.basicAck(1L, false); }
    @RabbitListener(queues = "sync.q", ackMode = "MANUAL") public void sync(String s, Channel channel) throws Exception { channel.basicAck(1L, false); }
}"""})
check("REQ-209e: Rabbit ackMode NONE → poll_only", _dig(_lis(_rack_root, "com.example.r.Rk#none"), "completion", "mode"), "poll_only")
check("REQ-209i: Rabbit MANUAL + @Async → poll_only", _dig(_lis(_rack_root, "com.example.r.Rk#async"), "completion", "mode"), "poll_only")
_jrsync = _lis(_rack_root, "com.example.r.Rk#sync")
check("REQ-209g: Rabbit MANUAL + 동기 basicAck → offset_commit + 'ack 미호출 가능성'", (_dig(_jrsync, "completion", "mode"), _warned(_jrsync, "ack 미호출 가능성")), ("offset_commit", True))

# REQ-210g: uncertain → serialized + pending_choice
_unc_root = _lproj({"com/example/k/U.java": _KIMP + """@Component public class U {
    public record Evt(String code) { }
    @KafkaListener(topics = "u", groupId = "g") public void on(Evt e) { System.out.println(e); }
}"""})
_ju = _lis(_unc_root, "com.example.k.U#on")
check("REQ-210g: uncertain → serialized + pending_choice true", (_dig(_ju, "correlation", "mode"), _dig(_ju, "isolation", "mode"), _dig(_ju, "isolation", "pending_choice")), ("uncertain", "serialized", True))

# REQ-210h: @QueueBinding Rabbit + 상관 none → serialized (공유 exchange 바인딩)
_qb_root = _lproj({"com/example/r/Qb.java": _RIMP + """import org.apache.ibatis.annotations.*;
@Component public class Qb {
    public record Evt(String name) { }
    @Mapper public interface QbMapper { @Insert("INSERT INTO QB_T (name, cnt) VALUES (#{name}, 1) ON DUPLICATE KEY UPDATE cnt = cnt + 1") void inc(@Param("name") String name); }
    private final QbMapper mapper;
    public Qb(QbMapper mapper) { this.mapper = mapper; }
    @RabbitListener(bindings = @QueueBinding(value = @Queue("${app.q}"), exchange = @Exchange("ex"), key = "k")) public void on(Evt e) { mapper.inc(e.name()); }
}"""}, app_yml=_MYSQL_YML + "app:\n  q: qb.q\n", ddl="CREATE TABLE QB_T (name VARCHAR(64) PRIMARY KEY, cnt INT);", startup=_STARTUP_OK)
_jqb = _lis(_qb_root, "com.example.r.Qb#on")
check("REQ-210h: @QueueBinding + 상관 none → serialized, 사유 '공유 exchange 바인딩'", (_dig(_jqb, "correlation", "mode"), _dig(_jqb, "isolation", "mode"), "공유 exchange 바인딩" in (_dig(_jqb, "isolation", "reason") or "")),
      ("none", "serialized", True))

# REQ-211c (폴백 가능) / REQ-212a
_cmp_root = _lproj({"com/example/k/Cmp.java": _KIMP + """@Component public class Cmp {
    @KafkaListener(topics = "${app.t}", groupId = "g-same") public void a(String m) { }
    @KafkaListener(topics = "${app.t}", groupId = "g-same") public void b(String m) { }
    @KafkaListener(topics = "${app.t}", groupId = "g-other") public void c(String m) { }
}"""}, app_yml=_MYSQL_YML + "app:\n  t: shared\n", startup=_STARTUP_OK)
_jcm = _lis(_cmp_root, "com.example.k.Cmp#a")
check("REQ-211c: 경쟁 소비자 + 외부화 + isolation_ok → isolated_instance (generation supported)", (_peer_names(_jcm), _dig(_jcm, "isolation", "mode"), _jcm.get("generation")),
      (["com.example.k.Cmp#b"], "isolated_instance", "supported"))
check("REQ-212a: 같은 토픽·다른 group → fanout_peers", (_peer_names(_jcm, "fanout_peers"), _peer_names(_lis(_cmp_root, "com.example.k.Cmp#c"), "fanout_peers")),
      (["com.example.k.Cmp#c"], ["com.example.k.Cmp#a", "com.example.k.Cmp#b"]))

# REQ-274a: PostgreSQL
_pg_root = _lproj({"com/example/k/Pg.java": _KIMP + """import org.apache.ibatis.annotations.*;
@Component public class Pg {
    public record Evt(String code) { }
    @Mapper public interface PgMapper { @Insert("INSERT INTO PG_T (code) VALUES (#{code})") void save(@Param("code") String code);
        @Update("UPDATE PG_CNT SET total = total + 1 WHERE id = 1") void inc(); }
    private final PgMapper mapper;
    public Pg(PgMapper mapper) { this.mapper = mapper; }
    @KafkaListener(topics = "${app.c}", groupId = "g1") public void corr(Evt e) { mapper.save(e.code()); }
    @KafkaListener(topics = "${app.n}", groupId = "g2") public void agg(Evt e) { mapper.inc(); }
}"""}, app_yml="spring:\n  datasource:\n    url: jdbc:postgresql://localhost:5432/app\napp:\n  c: pc\n  n: pn\n", ddl="CREATE TABLE PG_T (code VARCHAR(64));", startup=_STARTUP_OK)
_jpg = _lis(_pg_root, "com.example.k.Pg#corr")
check("REQ-274a: PostgreSQL + payload_field → shared_correlated + run_schema false + 경고", (_dig(_jpg, "isolation", "mode"), _dig(_jpg, "isolation", "run_schema"), _warned(_jpg, "PostgreSQL")),
      ("shared_correlated", False, True))
check("REQ-274a: PostgreSQL + 상관 none + 외부화 → serialized (isolated_instance 불가)", (_dig(_lis(_pg_root, "com.example.k.Pg#agg"), "correlation", "mode"), _dig(_lis(_pg_root, "com.example.k.Pg#agg"), "isolation", "mode")),
      ("none", "serialized"))

# REQ-210f: 강제 표 (--listener-isolation)
_ISO_WARN = ("강제", "조건 불충족", "거짓 실패")
_f_ser_ok = _lis(_LF_S, _LPKG + "OrderEventListener#onOrderCreated", isolation="serialized")
_f_ser_bad = _lis(_LF_S, _LPKG + "StatsListener#onPageView", isolation="serialized")
check("REQ-210f: serialized 강제 · 조건 충족 → 적용, 경고 없음", (_dig(_f_ser_ok, "isolation", "mode"), _dig(_f_ser_ok, "isolation", "forced"), any(_warned(_f_ser_ok, t) for t in _ISO_WARN)), ("serialized", "serialized", False))
check("REQ-210f: serialized 강제 · 조건 불충족 → 적용, 경고 없음", (_dig(_f_ser_bad, "isolation", "mode"), any(_warned(_f_ser_bad, t) for t in _ISO_WARN)), ("serialized", False))
_f_ser_peer = _lis(_LSTATIC, "com.example.stat.CompetingA#onShared", isolation="serialized")
check("REQ-210f: serialized 강제 + 경쟁 소비자 → generation unsupported 유지 + 경고", (_dig(_f_ser_peer, "isolation", "mode"), _f_ser_peer.get("generation"), _warned(_f_ser_peer, "경쟁 소비자")),
      ("serialized", "unsupported", True))
_f_iso_ok = _lis(_LF_S, _LPKG + "StatsListener#onPageView", isolation="isolated_instance")
_f_iso_bad = _lis(_LF_S, _LPKG + "AuditListener#onAudit", isolation="isolated_instance")
check("REQ-210f: isolated_instance 강제 · 조건 충족 → 적용, 경고 없음", (_dig(_f_iso_ok, "isolation", "mode"), _warned(_f_iso_ok, "조건 불충족")), ("isolated_instance", False))
check("REQ-210f: isolated_instance 강제 · 조건 불충족 → 적용 + 경고 '조건 불충족(<사유>)'", (_dig(_f_iso_bad, "isolation", "mode"), _warned(_f_iso_bad, "조건 불충족("), _warned(_f_iso_bad, "하드코딩")),
      ("isolated_instance", True, True))
_f_sh_ok = _lis(_LF_S, _LPKG + "OrderEventListener#onOrderCreated", isolation="shared_correlated")
_f_sh_bad = _lis(_LF_S, _LPKG + "AuditListener#onAudit", isolation="shared_correlated")
check("REQ-210f: shared_correlated 강제 · 조건 충족 → 적용, 경고 없음", (_dig(_f_sh_ok, "isolation", "mode"), _warned(_f_sh_ok, "거짓 실패")), ("shared_correlated", False))
check("REQ-210f: shared_correlated 강제 · 상관 none → 적용 + 경고 '상관 없음 — 거짓 실패 가능'", (_dig(_f_sh_bad, "isolation", "mode"), _warned(_f_sh_bad, "상관 없음 — 거짓 실패 가능")), ("shared_correlated", True))
_f_sh_peer = _lis(_LSTATIC, "com.example.stat.CompetingA#onShared", isolation="shared_correlated")
check("REQ-210f: shared_correlated 강제 + 경쟁 소비자 → 거부(IsolationRejected)", "IsolationRejected" in _f_sh_peer.get("_error", ""), True)
_f_sh_cli = _cli(["--listener", "com.example.stat.CompetingA#onShared", "--listener-isolation", "shared_correlated", "--no-save"], _LSTATIC)
check("REQ-210f: CLI shared_correlated 강제 + 경쟁 소비자 → exit 2", (_f_sh_cli.returncode, "경쟁 소비자" in _f_sh_cli.stderr), (2, True))

# REQ-215a/b/d: --list 계약 (CLI)
_ls_root = _lcopy(_STARTUP_OK)
_ls_cli = _cli(["--list"], _ls_root)
_ls_index = _json.loads((_ls_root / ".bbtg" / "artifacts" / "batch-map" / "index.json").read_text(encoding="utf-8")) if (_ls_root / ".bbtg" / "artifacts" / "batch-map" / "index.json").exists() else {}
check("REQ-215a: index.json kinds message_listener 9 + 1·2차 kind 집계 그대로", _ls_index.get("kinds"),
      {"batch_job": 0, "runner": 0, "scheduled_method": 1, "quartz_job": 0, "message_listener": 9})
_ls_line = next((ln for ln in _ls_cli.stdout.splitlines() if "StatsListener#onPageView" in ln), "")
check("REQ-215b: --list stdout 리스너 행은 한 줄 (kind·name·broker·destination·isolation.mode·completion.mode·runtime_verified)",
      all(t in _ls_line for t in ('"kind": "message_listener"', '"broker": "kafka"', '"destination": "page-views"', '"isolation.mode": "isolated_instance"',
                                  '"completion.mode": "offset_commit"', '"runtime_verified": true')), True)
check("REQ-215b: --list stdout 은 여전히 JSON 하나", (_ls_cli.returncode, len(_json_of(_ls_cli.stdout).get("entry_points", [])) if _ls_cli.returncode == 0 else None), (0, 10))
check("REQ-215d: 리스너만 있는 앱도 --list exit 0, 진입점 0건이면 exit 2", (_cli(["--list", "--no-save"], _mh_root).returncode, _cli(["--list", "--no-save"], _eroot).returncode), (0, 2))

# Task 3 리뷰 이월: 미해석 값 침묵 금지
_uv_root = _lproj({"com/example/k/Uv.java": _KIMP + """import org.springframework.messaging.handler.annotation.SendTo;
@Component public class Uv {
    @KafkaListener(topics = "uv1", groupId = "g1", properties = "auto.offset.reset=${no.reset}") public void a(String m) { }
    @KafkaListener(topics = "uv2", groupId = "g2") @SendTo("${no.reply}") public String b(String m) { return m; }
    @RetryableTopic(dltTopicSuffix = Consts.DLT, attempts = Consts.N)
    @KafkaListener(topics = "uv3", groupId = "g3", concurrency = Consts.C, autoStartup = Consts.A) public void c(String m) { }
}"""}, app_yml="")
_uva, _uvb, _uvc = _lis(_uv_root, "com.example.k.Uv#a"), _lis(_uv_root, "com.example.k.Uv#b"), _lis(_uv_root, "com.example.k.Uv#c")
check("REQ-203f: 미해석 auto.offset.reset → unknown + 경고", (_dig(_uva, "group", "auto_offset_reset"), _warned(_uva, "no.reset")), ("unknown", True))
check("REQ-206a: 미해석 @SendTo → reply.observe unsupported + 경고", (_dig(_uvb, "reply", "observe"), _warned(_uvb, "no.reply")), ("unsupported", True))
check("REQ-205a: 미해석 상수 dltTopicSuffix → dlt.topic unknown + 경고 (원문 문자열화 금지)", (_dig(_uvc, "error_handling", "dlt", "topic"), _warned(_uvc, "Consts.DLT"), "Consts" in _json.dumps(_dig(_uvc, "error_handling", "retryable_topic"))),
      ("unknown", True, False))
check("REQ-205a: 미해석 상수 concurrency/autoStartup → None + 경고", (_dig(_uvc, "container", "concurrency"), _dig(_uvc, "container", "auto_startup"), _warned(_uvc, "Consts.C"), _warned(_uvc, "Consts.A")),
      (None, None, True, True))
_udlq_root = _lproj({"com/example/r/Ud.java": _RIMP + """@Component public class Ud {
    @RabbitListener(bindings = @QueueBinding(value = @Queue(value = "ud.q", arguments = @Argument(name = "x-dead-letter-exchange", value = "${no.dlx}")),
            exchange = @Exchange("ud"), key = "k"), ackMode = Consts.ACK) public void on(String s) { }
}"""}, app_yml="")
_jud = _lis(_udlq_root, "com.example.r.Ud#on")
check("REQ-202b: 미해석 DLX 이름 → routes.dlq.observe unsupported + 경고", (_dig(_jud, "rabbit", "routes", "dlq", "observe"), _warned(_jud, "no.dlx")), ("unsupported", True))
check("REQ-209e: 미해석 상수 ackMode → 경고 + poll_only(보수적)", (_warned(_jud, "Consts.ACK"), _dig(_jud, "completion", "mode")), (True, "poll_only"))

# render: 리스너 Markdown 섹션
_md = render.to_markdown(_jo) if _jo.get("kind") else ""
check("REQ-215b: render.to_markdown 리스너 섹션(목적지·group·격리·완료·상관)", all(h in _md for h in ("## 목적지", "## 격리", "## 완료 장벽", "## tid 상관", "orderId", "shared_correlated")), True)

# -*- coding: utf-8 -*-
# ─── DB 저장 잡(3b차) 탐지·버전·설정 해석·인코딩 (REQ-306~316, 399, 400) ─────────────────
import contextlib  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402

_FX = _REPO / "tests/springboot-dbjob"
_ST = _REPO / "tests/validate-fixtures/dbjob-static"
_FIXTURE_STARTUP = json.loads((_FX / ".bbtg-fixture/dbjob-startup.json").read_text(encoding="utf-8"))
_PG_FAKE = _REPO / "skills/common_lib/selftest_support/fake_dbjob"          # application.yml 의 datasource url 이 jdbc:postgresql
sys.path.insert(0, str(_REPO / "skills/common_lib/selftest_support/fake_dbjob"))


def _ib(*args):
    return subprocess.run([sys.executable, str(_SKILL / "cli.py")] + list(args), capture_output=True, text=True, timeout=300)


def _ib_inproc(*args):
    spec = importlib.util.spec_from_file_location("ib_cli_inproc", _SKILL / "cli.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            mod.main(list(args))
            rc = 0
        except SystemExit as exc:
            rc = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
    return rc, out.getvalue(), err.getvalue()


def _copy_project(src):
    d = Path(tempfile.mkdtemp(prefix="ib-dbjob-"))
    shutil.copytree(src, d / "p", ignore=shutil.ignore_patterns("target", ".bbtg"))
    return d / "p"


def _stage_dbjob_startup(proj, startup):
    env = Path(proj) / ".bbtg/artifacts/test-env"
    env.mkdir(parents=True, exist_ok=True)
    text = startup if isinstance(startup, str) else json.dumps(startup)
    (env / "dbjob-startup.json").write_text(text, encoding="utf-8")


def _dbjob(path, name, profiles=(), startup=None, extra=(), inproc=False, proj=None):
    """임시 사본에 dbjob-startup.json 을 놓고 --dbjob 을 실행해 JSON 을 돌려준다(실패하면 {"_error": …} — 나머지 check 가 돌도록)."""
    proj = proj or _copy_project(path)
    if startup is not None:
        _stage_dbjob_startup(proj, startup)
    args = ["--path", str(proj), "--dbjob", name, "--no-save"] + sum((["--spring-profile", p] for p in profiles), []) + list(extra)
    if inproc:
        rc, out, err = _ib_inproc(*args)
    else:
        r = _ib(*args)
        rc, out, err = r.returncode, r.stdout, r.stderr
    if rc != 0:
        return {"_error": "inspect-batch rc=%d: %s" % (rc, err[-400:])}
    return json.loads(out)


def _reasons(path, name, **kw):
    d = _dbjob(path, name, **kw)
    return d.get("generation_reasons", [d.get("_error")])


@contextlib.contextmanager
def _registered(cls):
    from common_lib.dbjob_adapters import registry
    registry.register(cls)
    try:
        yield
    finally:
        registry.unregister(cls.id)


def _startup_with(lib, **changes):
    libs = dict(_FIXTURE_STARTUP["libs"])
    libs[lib] = dict(libs[lib], **changes)
    return dict(_FIXTURE_STARTUP, libs=libs)


def _list_rows(path, extra=()):
    r = _ib("--path", str(path), "--list", "--no-save", *extra)
    return r, [json.loads(l.strip().rstrip(",")) for l in r.stdout.splitlines() if '"kind": "db_job"' in l]


def _by_name(rows):
    return {x["name"]: x for x in rows}


_r, _rows = _list_rows(_FX)
check("REQ-311a/312a: db_job 9행", sorted(x["name"] for x in _rows), sorted([
    "jobrunr:settle-daily", "jobrunr:weekly-report", "jobrunr:chain-kickoff", "jobrunr:heartbeat",
    "dbscheduler:purge-expired", "dbscheduler:partner-sync", "dbscheduler:notify-user", "dbscheduler:send-mail", "dbscheduler:rebuild-cache"]))
check("REQ-314a: --list 열", all(set(x) >= {"kind", "name", "lib", "adapter", "trigger.kind", "trigger.path", "isolation.mode", "generation"} for x in _rows) and bool(_rows), True)
_rb = _by_name(_rows)
check("REQ-314a: 행 값(lib·adapter·trigger.kind·generation)",
      [(_rb.get(n, {}).get("lib"), _rb.get(n, {}).get("adapter"), _rb.get(n, {}).get("trigger.kind"), _rb.get(n, {}).get("generation"))
       for n in ("jobrunr:settle-daily", "dbscheduler:notify-user", "dbscheduler:purge-expired")],
      [("jobrunr", "jobrunr_v9", "jobrunr.recurring", "supported"), ("dbscheduler", "dbscheduler_v16", "dbscheduler.onetime", "supported"),
       ("dbscheduler", "dbscheduler_v16", "dbscheduler.recurring", "supported")])
check("REQ-314b: kinds.db_job == 9 (fixture)", json.loads(_r.stdout).get("kinds", {}).get("db_job") if _r.returncode == 0 else None, 9)
check("REQ-314b: 3a fixture 에 db_job 키 없음", "db_job" in json.loads(_ib("--path", str(_REPO / "tests/springboot-listener"), "--list", "--no-save").stdout)["kinds"], False)
check("REQ-314b: 1차 fixture 에도 db_job 키 없음",
      "db_job" in json.loads(_ib("--path", str(_REPO / "tests/springboot-batch"), "--list", "--no-save").stdout)["kinds"] if (_REPO / "tests/springboot-batch").exists() else False, False)
check("REQ-314d: --dbjob-isolation 단독 exit 2", _ib("--path", str(_FX), "--list", "--dbjob-isolation", "serialized").returncode, 2)
# (Task 7) jobrunr recurring 에 serialized 강제는 REQ-319b 로 exit 2 가 됐다 — 허용 여부는 재트리거 가능한 진입점으로 본다
check("REQ-314d: --dbjob-isolation 은 --dbjob 과 함께면 허용", _dbjob(_FX, "dbscheduler:rebuild-cache", extra=["--dbjob-isolation", "serialized"]).get("kind"), "db_job")

# REQ-306 버전 결정
_v = _dbjob(_FX, "jobrunr:settle-daily").get("version")
check("REQ-306a: pom 프로퍼티 참조 → build", _v, {"value": "9.0.1", "source": "build", "confirmed": False})
_gr = _copy_project(_ST / "gradle-catalog")
(_gr / "gradle/libs.versions.toml").unlink()
(_gr / "build.gradle").write_text("plugins {\n    id 'java'\n    id 'org.springframework.boot' version '3.5.16'\n}\ndependencies {\n"
                                  "    implementation \"com.github.kagkarlsson:db-scheduler-spring-boot-starter:16.12.0\"\n}\n", encoding="utf-8")
check("REQ-306b: build.gradle 좌표", _dbjob(None, "dbscheduler:catalog", proj=_gr).get("version"), {"value": "16.12.0", "source": "build", "confirmed": False})
check("REQ-306c: libs.versions.toml 카탈로그", _dbjob(_ST / "gradle-catalog", "dbscheduler:catalog").get("version"), {"value": "16.12.0", "source": "build", "confirmed": False})
_p901 = _startup_with("jobrunr", version="9.0.1")
_d306 = _dbjob(_ST / "jr900", "jobrunr:ver", startup=_p901)
check("REQ-306d: 빌드 9.0.0 vs 프로브 9.0.1", _d306.get("version"), {"value": "9.0.1", "source": "probe", "confirmed": True})
check("REQ-306d: 경고 '실측 우선'", any("실측 우선" in w for w in _d306.get("warnings", [])), True)

# REQ-307 registry.select
_d307a = _dbjob(_FX, "jobrunr:settle-daily")
check("REQ-307a: 9.0.1 → jobrunr_v9 + unverified 경고 없음", (_d307a.get("adapter"), any("adapter_unverified_minor" in w for w in _d307a.get("warnings", []))), ("jobrunr_v9", False))
_d307b = _dbjob(_ST / "jr91", "jobrunr:ver")
check("REQ-307b: 9.1.0 → jobrunr_v9 + 경고 + supported", (_d307b.get("adapter"), any("adapter_unverified_minor" in w for w in _d307b.get("warnings", [])), _d307b.get("generation")),
      ("jobrunr_v9", True, "supported"))
_d307c = _dbjob(_ST / "jr10", "jobrunr:ver")
check("REQ-307c: 10.0.0 → unsupported_version", (_d307c.get("generation"), (_d307c.get("generation_reasons") or [""])[0].startswith("unsupported_version: jobrunr 10.0.0")), ("unsupported", True))
_p10 = _startup_with("jobrunr", version="10.0.0", adapter="jobrunr_v9", nudge_ok=True)
_d307d = _dbjob(_ST / "jr10", "jobrunr:ver", startup=_p10, extra=["--adapter", "jobrunr=jobrunr_v9"])
check("REQ-307d: 범위 밖 + 강제 + 같은 id 실측 nudge_ok → 허용 + 경고",
      (_d307d.get("generation"), any("forced_adapter" in w for w in _d307d.get("warnings", []))), ("supported", True))
_d307e = _dbjob(_ST / "jr10", "jobrunr:ver", extra=["--adapter", "jobrunr=jobrunr_v9"])
check("REQ-307e: 실측 기록 없음 → unsupported + --probe-startup --adapter 안내",
      (_d307e.get("generation"), any("--probe-startup --adapter" in r for r in _d307e.get("generation_reasons", []))), ("unsupported", True))
_d307f = _dbjob(_ST / "boot4", "jobrunr:b4")
_r307f, _rows307f = _list_rows(_ST / "boot4")
check("REQ-307f: Boot 4 → --list 등재 + unsupported_version: spring-boot 4",
      (_by_name(_rows307f).get("jobrunr:b4", {}).get("generation"), (_d307f.get("generation_reasons") or [""])[0].startswith("unsupported_version: spring-boot 4")), ("unsupported", True))
_nov = _copy_project(_ST / "jr900")
(_nov / "pom.xml").write_text("<project><parent><artifactId>spring-boot-starter-parent</artifactId><version>3.5.16</version></parent></project>", encoding="utf-8")
_d307g = _dbjob(None, "jobrunr:ver", proj=_nov)
check("REQ-307g: 버전 미상 → 잠정 최신 어댑터 + confirmed false + 경고",
      (_d307g.get("adapter"), (_d307g.get("version") or {}).get("confirmed"), any("version_unknown" in w for w in _d307g.get("warnings", []))), ("jobrunr_v9", False, True))

# REQ-311 JobRunr 탐지
_d311 = _dbjob(_FX, "jobrunr:settle-daily")
check("REQ-311b: file_stem·pascal_name·start_method",
      (_d311.get("file_stem"), _d311.get("pascal_name"), _d311.get("kind"), _d311.get("lib"), _d311.get("adapter_java_class"),
       (_d311.get("start_method") or {}).get("class"), (_d311.get("start_method") or {}).get("method")),
      ("jobrunr-settle-daily", "JobrunrSettleDaily", "db_job", "jobrunr", "JobRunr9Adapter", "com.example.dbjob.jobs.SettlementJobs", "settleDaily"))
check("#4: pascal_name 은 scan-test-assets 와 같은 단일 정의(entry_point.dbjob_pascal_name, 대문자 스네이크 id 포함)",
      (_d311.get("pascal_name") == __import__("common_lib.entry_point", fromlist=["x"]).dbjob_pascal_name("jobrunr", "settle-daily"),
       'entry_point.dbjob_pascal_name(raw["lib"], raw["id"])' in (Path(__file__).resolve().parent / "detect_dbjob.py").read_text(encoding="utf-8"),
       __import__("common_lib.entry_point", fromlist=["x"]).dbjob_pascal_name("dbscheduler", "SEND_MAIL")),
      (True, True, "DbschedulerSENDMAIL"))
_d311c = _dbjob(_ST / "dynamic", "jobrunr:dyn-a")
check("REQ-311c: scheduleRecurrently 람다 → svc.run, lambda true",
      ((_d311c.get("start_method") or {}).get("class"), (_d311c.get("start_method") or {}).get("method"), (_d311c.get("start_method") or {}).get("lambda")),
      ("com.example.stat.DynService", "run", True))
_sch311 = (_d311.get("trigger") or {}).get("schedule") or {}
check("REQ-311d: 외부화 cron 기록", (_sch311.get("externalized"), _sch311.get("property"), _sch311.get("raw")), (True, "app.jobs.settle-cron", "${app.jobs.settle-cron}"))
check("REQ-311d: schedule.effective(대상 오버라이드)·parsed", (_sch311.get("effective"), (_sch311.get("parsed") or {}).get("kind"), (_sch311.get("parsed") or {}).get("cron6")),
      ("0 0 1 1 *", "cron", ["0 0 2 * * *"]))
check("REQ-311d: 하드코딩은 effective == raw", ((_dbjob(_FX, "jobrunr:weekly-report").get("trigger") or {}).get("schedule") or {}).get("effective"), "0 3 * * MON")
check("REQ-311: job_retries 리터럴(@Job(retries=2))", (_dbjob(_FX, "jobrunr:weekly-report").get("trigger") or {}).get("job_retries"), 2)
check("REQ-311: 5필드 cron 이 아닌 interval 도 parsed", ((_dbjob(_FX, "jobrunr:chain-kickoff").get("trigger") or {}).get("schedule") or {}).get("parsed", {}).get("period_s"), 21600)

# REQ-312 db-scheduler 탐지
_d312b = _dbjob(_FX, "dbscheduler:notify-user")
check("REQ-312b: oneTime 람다 → NotifyService#notify, data.class String",
      ((_d312b.get("start_method") or {}).get("class"), (_d312b.get("start_method") or {}).get("method"), (_d312b.get("start_method") or {}).get("lambda"),
       (_d312b.get("data") or {}).get("class"), (_d312b.get("trigger") or {}).get("kind")),
      ("com.example.dbjob.service.NotifyService", "notify", True, "java.lang.String", "dbscheduler.onetime"))
check("REQ-312a: recurring 시작 메서드(매퍼)", ((_dbjob(_FX, "dbscheduler:purge-expired").get("start_method") or {}).get("class"),
                                        (_dbjob(_FX, "dbscheduler:purge-expired").get("start_method") or {}).get("method")),
      ("com.example.dbjob.mapper.ExpiringMapper", "deleteExpired"))
check("REQ-312a: 외부화 recurring 의 @Value 파라미터", ((_dbjob(_FX, "dbscheduler:partner-sync").get("trigger") or {}).get("schedule") or {}).get("property"), "app.dbs.sync-schedule")
_d312n, _d312o = _dbjob(_ST / "subclass", "dbscheduler:nightly"), _dbjob(_ST / "subclass", "dbscheduler:once")
check("REQ-312c: 하위 클래스 → executeRecurringly / executeOnce",
      [((x.get("trigger") or {}).get("kind"), (x.get("start_method") or {}).get("class"), (x.get("start_method") or {}).get("method")) for x in (_d312n, _d312o)],
      [("dbscheduler.recurring", "com.example.stat.Nightly", "executeRecurringly"), ("dbscheduler.onetime", "com.example.stat.Once", "executeOnce")])
_d312d = _dbjob(_ST / "complex-lambda", "dbscheduler:complex")
check("REQ-312d: 복합 람다 → 감싼 @Bean 메서드 + 경고",
      ((_d312d.get("start_method") or {}).get("class"), (_d312d.get("start_method") or {}).get("method"), bool(_d312d.get("warnings"))),
      ("com.example.stat.ComplexTasks", "complex", True))

# REQ-313 미지원 등재
check("REQ-313a: recurringWithPersistentSchedule", (_by_name(_list_rows(_ST / "persistent")[1]).get("dbscheduler:ps", {}).get("generation"),
                                                  (_reasons(_ST / "persistent", "dbscheduler:ps") or [""])[0].startswith("persistent_schedule:")), ("unsupported", True))
check("REQ-313b: 비-SQL StorageProvider", (_reasons(_ST / "mongo", "jobrunr:m1") or [""])[0].startswith("non_sql_storage:"), True)
check("REQ-313c: '-' 스케줄", (_reasons(_ST / "disabled", "jobrunr:off") or [""])[0].startswith("schedule_disabled:"), True)

# REQ-315 설정 해석 fail-closed
_r315 = _reasons(_ST / "missing", "jobrunr:mc")
check("REQ-315a: 미해석 ${missing.cron} → unsupported", (_dbjob(_ST / "missing", "jobrunr:mc").get("generation"), any(r.startswith("unresolved_property: missing.cron") for r in _r315)), ("unsupported", True))
check("REQ-315a: --list 행도 unsupported", _by_name(_list_rows(_ST / "missing")[1]).get("jobrunr:mc", {}).get("generation"), "unsupported")
_d315b = _dbjob(_ST / "missing", "jobrunr:mc", extra=["--prop", "missing.cron=0 0 1 * * *"])
check("REQ-315b: --prop 으로 해석 → supported", (_d315b.get("generation"), _d315b.get("generation_reasons")), ("supported", []))
check("REQ-315a: 플레이스홀더 기본값은 해석(@Value 기본)", _dbjob(_ST / "missing", "dbscheduler:dflt").get("generation"), "supported")
check("REQ-315: --prop 최우선 → schedule.resolved", _dbjob(_FX, "jobrunr:settle-daily", extra=["--prop", "app.jobs.settle-cron=0 5 * * *"]).get("trigger", {}).get("schedule", {}).get("resolved"), "0 5 * * *")
_pref = _copy_project(_ST / "prefix")
check("REQ-315: table-prefix 가 meta 에 반영", _dbjob(None, "jobrunr:pfx", proj=_pref).get("meta", {}).get("tables", {}).get("jobs"), "ops.jobrunr_jobs")
_unres = _copy_project(_ST / "prefix")
_yml = _unres / "src/main/resources/application.yml"
_yml.write_text(_yml.read_text(encoding="utf-8").replace("ops.", "${no.prefix}"), encoding="utf-8")
check("REQ-315: 미해석 테이블 접두 → unresolved_property", any(r.startswith("unresolved_property: no.prefix") for r in _reasons(None, "jobrunr:pfx", proj=_unres)), True)
_d315def = _dbjob(_FX, "jobrunr:weekly-report")
check("REQ-315: Review Focus 2 — 하드코딩 + 해석할 프로퍼티 없음 → supported", (_d315def.get("generation"), _d315def.get("generation_reasons")), ("supported", []))

# REQ-316 데이터 인코딩
check("REQ-316a: void", (_dbjob(_FX, "dbscheduler:rebuild-cache").get("data") or {}).get("encoding"), "void")
check("REQ-316b: java_builtin", (_d312b.get("data") or {}).get("encoding"), "java_builtin")
_d316c = _dbjob(_FX, "dbscheduler:send-mail")
check("REQ-316c: java_custom", ((_d316c.get("data") or {}).get("encoding"), (_d316c.get("data") or {}).get("class")), ("java_custom", "com.example.dbjob.mail.MailRequest"))
check("REQ-316d: json 프로필", [(_dbjob(_FX, n, profiles=["json"]).get("data") or {}).get("encoding") for n in ("dbscheduler:send-mail", "dbscheduler:notify-user")], ["json", "json"])
check("REQ-316e: JobRunr 는 n/a", (_d311.get("data") or {}).get("encoding"), "n/a")
check("REQ-312c/316: 하위 클래스 data.class", (_dbjob(_ST / "subclass", "dbscheduler:once").get("data") or {}).get("class"), "java.lang.String")
_GEN_SRC = """package com.example.g;
import com.github.kagkarlsson.scheduler.task.helper.OneTimeTask;
import org.springframework.stereotype.Component;
@Component
class GenA extends OneTimeTask<java.util.Map<String, String>> {
    GenA() { super("gen-a", java.util.Map.class); }
    public void executeOnce(TaskInstance<java.util.Map<String, String>> i, ExecutionContext c) { }
}
@Component
class GenB extends OneTimeTask<java.util.Map<String, OrderDto>> {
    GenB() { super("gen-b", java.util.Map.class); }
    public void executeOnce(TaskInstance<java.util.Map<String, OrderDto>> i, ExecutionContext c) { }
}
class OrderDto implements java.io.Serializable { }
"""
_genp = _project({"com/example/g/Gen.java": _GEN_SRC}, app_yml=APP_YML)
_ga, _gb = _dbjob(None, "dbscheduler:gen-a", proj=_genp), _dbjob(None, "dbscheduler:gen-b", proj=_genp)
check("REQ-316: 제네릭 data.type 기록 + 인자까지 JDK 타입일 때만 java_builtin",
      [((x.get("data") or {}).get("encoding"), (x.get("data") or {}).get("type")) for x in (_ga, _gb)],
      [("java_builtin", "java.util.Map<String, String>"), ("java_custom", "java.util.Map<String, OrderDto>")])

# REQ-399 dbjob-startup.json 손상·누락 필드
for _label, _bad in (("JSON 파싱 실패", "{not json"), ("필수 필드 누락", dict((k, v) for k, v in _FIXTURE_STARTUP.items() if k != "tables_ok"))):
    _d399 = _dbjob(_FX, "jobrunr:settle-daily", startup=_bad)
    check("REQ-399a: %s → 경고 + confirmed false" % _label,
          (any("dbjob-startup.json" in w for w in _d399.get("warnings", [])), (_d399.get("version") or {}).get("confirmed"), (_d399.get("version") or {}).get("source")),
          (True, False, "build"))

# REQ-400 종료 코드
_r400a = _ib("--path", str(_FX), "--dbjob", "jobrunr:nope", "--no-save")
check("REQ-400a: 없는 id exit 1 + ERROR:", (_r400a.returncode, "ERROR:" in _r400a.stderr), (1, True))
check("REQ-400a: lib 접두 없는 id 도 exit 1", _ib("--path", str(_FX), "--dbjob", "settle-daily", "--no-save").returncode, 1)
check("REQ-400b: 없는 adapter exit 2", _ib("--path", str(_FX), "--dbjob", "jobrunr:settle-daily", "--adapter", "jobrunr=nope_v1", "--no-save").returncode, 2)
check("REQ-400b: lib 불일치 adapter exit 2", _ib("--path", str(_FX), "--dbjob", "jobrunr:settle-daily", "--adapter", "jobrunr=dbscheduler_v16", "--no-save").returncode, 2)
check("REQ-400b: 형식 오류 adapter exit 2", _ib("--path", str(_FX), "--dbjob", "jobrunr:settle-daily", "--adapter", "jobrunr", "--no-save").returncode, 2)
check("fix: --adapter 단독(--list) exit 2", _ib("--path", str(_FX), "--list", "--adapter", "jobrunr=jobrunr_v9").returncode, 2)
check("REQ-314: --list 와 --dbjob 상호배타", _ib("--path", str(_FX), "--list", "--dbjob", "jobrunr:settle-daily").returncode, 2)

def _load_ep(path):
    from common_lib import entry_point as _ep
    try:
        ep = _ep.load_batch_map(path)
        return ep.kind, [(s.class_fqn, s.method_name) for s in ep.start_methods]
    except (OSError, ValueError) as exc:
        return "_error", repr(exc)


def _read_text(path):
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError:
        return ""


# 저장 산출물: .json/.md (file_stem)
_sv = _copy_project(_FX)
_rs = _ib("--path", str(_sv), "--dbjob", "dbscheduler:notify-user")
_bm = _sv / ".bbtg/artifacts/batch-map"
check("REQ-311b: 저장 산출물 .json/.md", (_rs.returncode, (_bm / "dbscheduler-notify-user.json").exists(), (_bm / "dbscheduler-notify-user.md").exists()), (0, True, True))
check("REQ-314c: entry_point.load_batch_map 이 db_job 을 읽는다",
      _load_ep(_bm / "dbscheduler-notify-user.json"),
      ("db_job", [("com.example.dbjob.service.NotifyService", "notify")]))
check("render: db_job Markdown 섹션", all(h in _read_text(_bm / "dbscheduler-notify-user.md") for h in ("## 트리거", "## 데이터", "dbscheduler_v16")), True)

# 어댑터 확장성: 레지스트리에 주입된 가짜 어댑터도 탐지된다 (REQ-305 연계)
import fake_v1  # noqa: E402
with _registered(fake_v1.FakeV1):
    _rc, _out, _err = _ib_inproc("--path", str(_PG_FAKE), "--list", "--no-save")
    _fnames = sorted(l.split('"name": "')[1].split('"')[0] for l in _out.splitlines() if '"kind": "db_job"' in l)
    _fd = _dbjob(_PG_FAKE, "fakesched:f1", inproc=True, extra=["--adapter", "fakesched=fake_v1"])
check("가짜 어댑터: --list 에 f1·o1 등재", (_rc, _fnames), (0, ["fakesched:f1", "fakesched:o1"]))
check("가짜 어댑터: --dbjob 판독", (_fd.get("adapter"), _fd.get("adapter_java_class"), (_fd.get("trigger") or {}).get("kind")), ("fake_v1", "FakeAdapter", "fakesched.recurring"))
check("가짜 어댑터: 등록 해제 후에는 --adapter exit 2", _ib("--path", str(_PG_FAKE), "--dbjob", "fakesched:f1", "--adapter", "fakesched=fake_v1", "--no-save").returncode, 2)

# C7: test-env 에 dbjob-startup.json 이 prepare-test-env 산출물과 함께 있어도 _isolation 이 '여러 개' 경고 없이 산출물을 읽는다
_c7 = _project({"com/example/s/Foo.java": "package com.example.s;\nimport org.springframework.scheduling.annotation.*; import org.springframework.stereotype.Component;\n"
                "@Component public class Foo { @Scheduled(cron = \"0 0 3 * * *\") public void run() { } }"},
               app_yml=APP_YML, test_env={"isolation": {"db_per_test": {"supported": True, "ddl_strategy": "files"}}})
_stage_dbjob_startup(_c7, _FIXTURE_STARTUP)
_c7r = detect_sched.analyze_scheduled("com.example.s.Foo#run", _c7 / "src/main/java", PARSER, (_c7 / "pom.xml").read_text(encoding="utf-8"), _c7)
check("C7: test-env 에 dbjob-startup.json 공존 시 '여러 개' 경고 없음 + 산출물 사용",
      (any("여러 개" in w for w in _c7r.get("warnings", [])), _c7r["isolation"]["ddl_strategy"]), (False, "files"))

# ─── Task 7: dbjob 판정 — 상관·격리·trigger.mode·동거·재실행·오버라이드 (REQ-304·305a·315c·317~326·404d) ─────
import re as _re  # noqa: E402
import fake_v2  # noqa: E402
import fake_v3  # noqa: E402

try:
    dbjob_judge = _load("dbjob_judge")
except (FileNotFoundError, OSError):                 # RED 단계: 판정기 파일이 아직 없음
    dbjob_judge = None
_PREFIXES = ("unsupported_version:", "nudge_failed:", "unresolved_property:", "no_isolation:", "injection_unavailable:", "coexisting_conflict:",
             "target_reexec:", "persistent_schedule:", "non_sql_storage:", "schedule_disabled:", "unsupported_time_type:")
_ALL_RESULTS = []                                    # REQ-324a: 사유 경로를 도는 모든 판정 결과


def _dj(path, name, **kw):
    d = _dbjob(path, name, **kw)
    _ALL_RESULTS.append((name, d))
    return d


def _pg_copy(src):
    """datasource URL 만 PostgreSQL 로 바꾼 사본(iso_ok=false)."""
    p = _copy_project(src)
    yml = p / "src/main/resources/application.yml"
    yml.write_text(_re.sub(r"jdbc:mysql://\S+", "jdbc:postgresql://localhost:5432/dbjobdb", yml.read_text(encoding="utf-8")), encoding="utf-8")
    return p


def _iso(d):
    return ((d.get("isolation") or {}).get("mode"), (d.get("trigger") or {}).get("path"))


def _tmode(d):
    return (d.get("trigger") or {}).get("mode")


def _ov(d):
    return (d.get("trigger") or {}).get("overrides") or []


def _gen(d):
    return d.get("generation"), [r.split(":")[0] for r in d.get("generation_reasons", [d.get("_error")]) or []]


def _corr(d):
    return ((d.get("correlation") or {}).get("mode"), (d.get("correlation") or {}).get("field"))


def _co(d, cid):
    return next((c for c in d.get("coexisting") or [] if c.get("id") == cid), {})


def _st(**changes):
    return dict(_FIXTURE_STARTUP, **changes)


check("REQ-324a: REASON_PREFIXES 닫힌 집합", tuple(getattr(dbjob_judge, "REASON_PREFIXES", ())), _PREFIXES)
check("REQ-319: IsolationRejected 는 Exception", isinstance(getattr(dbjob_judge, "IsolationRejected", None), type)
      and issubclass(dbjob_judge.IsolationRejected, Exception), True)

# fixture 9 진입점 (프로브 결과 있음)
_NAMES9 = ["jobrunr:settle-daily", "jobrunr:weekly-report", "jobrunr:chain-kickoff", "jobrunr:heartbeat", "dbscheduler:purge-expired",
           "dbscheduler:partner-sync", "dbscheduler:notify-user", "dbscheduler:send-mail", "dbscheduler:rebuild-cache"]
_J = {n: _dj(_FX, n, startup=_FIXTURE_STARTUP) for n in _NAMES9}
_settle, _purge, _psync = _J["jobrunr:settle-daily"], _J["dbscheduler:purge-expired"], _J["dbscheduler:partner-sync"]
_notify, _mail, _rebuild = _J["dbscheduler:notify-user"], _J["dbscheduler:send-mail"], _J["dbscheduler:rebuild-cache"]
check("REQ-318b: settle-daily isolated", _iso(_settle), ("isolated_instance", "db"))
check("REQ-318b: settle-daily supported", _gen(_settle), ("supported", []))
check("REQ-320a: JobRunr recurring → nudge", _tmode(_settle), "nudge")
check("REQ-320b/G4: purge-expired(DAILY) → nudge + isolated db", (_tmode(_purge), _iso(_purge)), ("nudge", ("isolated_instance", "db")))
check("REQ-320c/G4: partner-sync(FIXED_DELAY 외부화) → startup", _tmode(_psync), "startup")
check("REQ-320c: 대상 외부화 오버라이드", "--app.dbs.sync-schedule=FIXED_DELAY|86400s" in _ov(_psync), True)
check("REQ-320c/#14: effective", (((_dj(_FX, "dbscheduler:partner-sync", startup=_FIXTURE_STARTUP).get("trigger") or {}).get("schedule")) or {}).get("effective"),
      "FIXED_DELAY|86400s")
check("REQ-320d: one-time DB → insert, 주입 → inject", (_tmode(_notify), _tmode(_mail)), ("insert", "inject"))
check("REQ-318e: send-mail(java_custom, injection.supported) → isolated inject", _iso(_mail), ("isolated_instance", "inject"))
check("REQ-318g: notify-user → shared_correlated", _iso(_notify), ("shared_correlated", "db"))
check("REQ-318i: rebuild-cache(MySQL) → isolated db", _iso(_rebuild), ("isolated_instance", "db"))
check("REQ-318k: parallel_safety.verdict partitioned (shared·isolated)",
      [(_J[n].get("parallel_safety") or {}).get("verdict") for n in ("dbscheduler:notify-user", "dbscheduler:rebuild-cache", "jobrunr:settle-daily")],
      ["partitioned", "partitioned", "partitioned"])
check("REQ-318k: shared_correlated partition_keys = 상관 컬럼", (_notify.get("parallel_safety") or {}).get("partition_keys"), ["user_id"])
check("REQ-318: 대상 테이블 기록", sorted(t["name"] for t in (_notify.get("parallel_safety") or {}).get("tables") or []), ["NOTIFICATION"])
check("REQ-317a: notify-user payload_field $data", _corr(_notify), ("payload_field", "$data"))
check("REQ-317a: 상관 컬럼", (_notify.get("correlation") or {}).get("column"), {"table": "NOTIFICATION", "name": "user_id"})
check("REQ-317c: rebuild-cache(집계형) → none", _corr(_rebuild)[0], "none")
_mail_json = _dj(_FX, "dbscheduler:send-mail", profiles=["json"], startup=_FIXTURE_STARTUP)
check("REQ-317e: send-mail json → payload_field mailId", _corr(_mail_json), ("payload_field", "mailId"))
check("REQ-317e: json 이면 쓰기 가능 → shared_correlated db + insert", (_iso(_mail_json), _tmode(_mail_json)), (("shared_correlated", "db"), "insert"))
check("REQ-317e: data.fields 에 데이터 클래스 필드", [f.get("name") for f in (_mail_json.get("data") or {}).get("fields") or []], ["mailId", "to", "template"])
check("REQ-317b: inst.getId() INSERT → instance_id", _corr(_dj(_ST / "instance-id", "dbscheduler:byid", startup=_FIXTURE_STARTUP)), ("instance_id", "$instance"))
_sel = _dj(_ST / "selectonly", "dbscheduler:sel-only", startup=_FIXTURE_STARTUP)
check("REQ-317d: SELECT 전용 → uncertain", _corr(_sel)[0], "uncertain")
check("REQ-318h: uncertain → serialized + pending_choice", (_iso(_sel), (_sel.get("isolation") or {}).get("pending_choice")), (("serialized", "db"), True))
check("REQ-318k: serialized → shared_scan", (_sel.get("parallel_safety") or {}).get("verdict"), "shared_scan")
check("REQ-318: isolation 필드 집합", set(_notify.get("isolation") or {}) >= {"mode", "forced", "pending_choice", "reason", "supported_modes", "run_schema", "db",
                                                                      "schema_template", "ddl_strategy", "ddl"}, True)
check("REQ-318: supported_modes(notify-user)", (_notify.get("isolation") or {}).get("supported_modes"), ["shared_correlated", "isolated_instance", "serialized"])
check("REQ-318: run_schema·db(MySQL)", ((_notify.get("isolation") or {}).get("run_schema"), (_notify.get("isolation") or {}).get("db")), (True, "mysql"))

# 행 1: 앞 단계 사유·프로브·정적 가드 → 판정 없음
for _lbl, _d in (("어댑터 실패(unsupported_version)", _dj(_ST / "jr10", "jobrunr:ver")),
                 ("nudge_ok=false", _dj(_FX, "jobrunr:settle-daily", startup=_startup_with("jobrunr", nudge_ok=False))),
                 ("미해석 프로퍼티", _dj(_ST / "missing", "jobrunr:mc")),
                 ("coexisting_conflict", _dj(_ST / "conflict", "dbscheduler:notify2", startup=_FIXTURE_STARTUP)),
                 ("target_reexec", _dj(_ST / "fixed-target", "dbscheduler:fast", startup=_FIXTURE_STARTUP))):
    check("REQ-318a: 행 1 %s → unsupported, 모드 없음" % _lbl, (_d.get("generation"), _iso(_d), _tmode(_d)), ("unsupported", (None, "unsupported"), None))

# PostgreSQL(iso_ok=false)
_pg = {n: _dj(None, n, proj=_pg_copy(_FX), startup=_FIXTURE_STARTUP) for n in ("jobrunr:settle-daily", "dbscheduler:purge-expired",
                                                                                   "dbscheduler:partner-sync", "dbscheduler:rebuild-cache")}
check("REQ-318c: JobRunr recurring + PostgreSQL → unsupported no_isolation", _gen(_pg["jobrunr:settle-daily"]), ("unsupported", ["no_isolation"]))
check("REQ-318d: db-scheduler recurring + PostgreSQL → serialized nudge", (_iso(_pg["dbscheduler:purge-expired"]), _tmode(_pg["dbscheduler:purge-expired"])),
      (("serialized", "db"), "nudge"))
check("REQ-320e: serialized 외부화 FIXED_DELAY 도 nudge", (_iso(_pg["dbscheduler:partner-sync"]), _tmode(_pg["dbscheduler:partner-sync"])), (("serialized", "db"), "nudge"))
check("REQ-318j: 상관 none one-time + PostgreSQL → serialized", (_iso(_pg["dbscheduler:rebuild-cache"]), _tmode(_pg["dbscheduler:rebuild-cache"])),
      (("serialized", "db"), "insert"))
check("REQ-318k: PostgreSQL serialized → shared_scan", (_pg["dbscheduler:purge-expired"].get("parallel_safety") or {}).get("verdict"), "shared_scan")
check("REQ-318: PostgreSQL run_schema=false", ((_pg["dbscheduler:rebuild-cache"].get("isolation") or {}).get("run_schema"),
                                              (_pg["dbscheduler:rebuild-cache"].get("isolation") or {}).get("db")), (False, "postgresql"))
check("REQ-315c: jobrunr.database.datasource 별도 → iso_ok false + no_isolation",
      (lambda d: ((d.get("isolation") or {}).get("iso_ok"), _gen(d)))(_dj(_ST / "datasource-sep", "jobrunr:sep", startup=_FIXTURE_STARTUP)),
      (False, ("unsupported", ["no_isolation"])))

# REQ-318e/f·325 주입 가능성 + C11 하위 사유
check("REQ-325a: injection_ok ∧ json_ok → supported true", (_mail.get("injection") or {}).get("supported"), True)
_m_json = _dj(_FX, "dbscheduler:send-mail", startup=_st(injection_json_ok=False))
check("REQ-325b/318f: json 바인딩 불가 → unsupported json", ((_m_json.get("injection") or {}).get("supported"), _m_json.get("generation"), _m_json.get("generation_reasons")),
      (False, "unsupported", ["injection_unavailable: json"]))
_m_none = _dj(_FX, "dbscheduler:send-mail")
check("REQ-325c: 프로브 없음 → unknown + 경고", ((_m_none.get("injection") or {}).get("supported"), any("--probe-startup" in w for w in _m_none.get("warnings", []))),
      ("unknown", True))
check("REQ-325d: 잠정 java_custom", (_m_none.get("generation"), _m_none.get("generation_reasons")), ("unsupported", ["injection_unavailable: unprobed"]))
check("C11: loader_ok=false → loader", _dj(_FX, "dbscheduler:send-mail", startup=_st(injection_loader_ok=False, injection_ok=False)).get("generation_reasons"),
      ["injection_unavailable: loader"])
check("C11: override_ok=false → override", _dj(_FX, "dbscheduler:send-mail", startup=_st(injection_override_ok=False, injection_ok=False)).get("generation_reasons"),
      ["injection_unavailable: override"])
check("I1: ⑤ 미실행(override_ok·json_ok None, loader_ok true) → unprobed", _dj(_FX, "dbscheduler:send-mail", startup=_st(injection_ok=False, injection_override_ok=None, injection_json_ok=None)).get("generation_reasons"),
      ["injection_unavailable: unprobed"])
check("I1: 비-Boot (loader_ok false, override·json None) → loader", _dj(_FX, "dbscheduler:send-mail", startup=_st(injection_ok=False, injection_loader_ok=False, injection_override_ok=None, injection_json_ok=None)).get("generation_reasons"),
      ["injection_unavailable: loader"])
_d_fatal = _dbjob(_FX, "dbscheduler:send-mail", startup=_st(failed_step="grant", probe_fatal=True, error="x"))
check("I2: probe_fatal 기록 → 프로브 없음 + 경고 (confirmed false, unprobed)",
      (any("치명 실패" in w for w in _d_fatal.get("warnings", [])), (_d_fatal.get("version") or {}).get("confirmed"), _d_fatal.get("generation_reasons")),
      (True, False, ["injection_unavailable: unprobed"]))
_d_nonfatal = _dbjob(_FX, "jobrunr:settle-daily", startup=_startup_with("jobrunr", nudge_ok=False, error="e") | {"failed_step": "nudge", "probe_fatal": False})
check("I2: 비치명(nudge) 기록은 정상 소비 → 그 lib 만 nudge_failed", (_d_nonfatal.get("generation"), [r.split(":")[0] for r in _d_nonfatal.get("generation_reasons", [])]), ("unsupported", ["nudge_failed"]))
check("C11/#18: injection 근거 필드", {k: (_mail.get("injection") or {}).get(k) for k in ("loader_ok", "override_ok", "json_ok")},
      {"loader_ok": True, "override_ok": True, "json_ok": True})
check("REQ-325: 주입 가능 + PostgreSQL → no_isolation (거짓 json 사유 아님)",
      _gen(_dj(None, "dbscheduler:send-mail", proj=_pg_copy(_FX), startup=_FIXTURE_STARTUP)), ("unsupported", ["no_isolation"]))

# REQ-319 강제 플래그
_r319a = _ib("--path", str(_FX), "--dbjob", "jobrunr:settle-daily", "--dbjob-isolation", "shared_correlated", "--no-save")
check("REQ-319a: recurring 에 shared_correlated 강제 → exit 2", (_r319a.returncode, "recurring 은 tid 상관 불가" in _r319a.stderr), (2, True))
check("REQ-319a: db-scheduler recurring 도 거부", _ib("--path", str(_FX), "--dbjob", "dbscheduler:purge-expired", "--dbjob-isolation", "shared_correlated", "--no-save").returncode, 2)
check("REQ-319b: jobrunr serialized 강제 exit 2", _ib("--path", str(_FX), "--dbjob", "jobrunr:settle-daily", "--dbjob-isolation", "serialized", "--no-save").returncode, 2)
_d319c = _dj(None, "dbscheduler:rebuild-cache", proj=_pg_copy(_FX), startup=_FIXTURE_STARTUP, extra=["--dbjob-isolation", "isolated_instance"])
check("REQ-319c: !iso_ok 에 isolated_instance 강제 → 유지 + 경고", (_iso(_d319c), any("isolated_instance 강제" in w for w in _d319c.get("warnings", []))),
      (("isolated_instance", "db"), True))
_d319d = _dj(_FX, "dbscheduler:rebuild-cache", startup=_FIXTURE_STARTUP, extra=["--dbjob-isolation", "shared_correlated"])
check("REQ-319d: 상관 none 에 shared_correlated 강제 → 유지 + 경고", (_iso(_d319d), any("거짓 실패 가능" in w for w in _d319d.get("warnings", []))),
      (("shared_correlated", "db"), True))
_d319e = _dj(_FX, "dbscheduler:rebuild-cache", startup=_FIXTURE_STARTUP, extra=["--dbjob-isolation", "serialized"])
check("REQ-319e: rebuild-cache serialized 강제", ((_d319e.get("isolation") or {}).get("mode"), (_d319e.get("isolation") or {}).get("forced")), ("serialized", "serialized"))
check("REQ-319: 강제는 대상 진입점에만 적용(--list 비영향)", (_notify.get("isolation") or {}).get("forced"), None)

# REQ-321 동거 잡
_co_names = sorted("%s:%s" % (c.get("lib"), c.get("id")) for c in _settle.get("coexisting") or [])
check("REQ-321a: settle-daily coexisting = 나머지 recurring 전부", _co_names,
      sorted(["jobrunr:weekly-report", "jobrunr:chain-kickoff", "jobrunr:heartbeat", "dbscheduler:purge-expired", "dbscheduler:partner-sync"]))
check("REQ-321a: coexisting 항목 필드", all(set(c) >= {"lib", "id", "schedule", "externalized", "parkable", "window_risk", "tables"} for c in _settle.get("coexisting") or [])
      and bool(_settle.get("coexisting")), True)
_hb = _co(_settle, "heartbeat")
check("REQ-321b: heartbeat window_risk + 경고 1건 + 대상 supported",
      (_hb.get("window_risk"), _hb.get("tables"), sum(1 for w in _settle.get("warnings", []) if "heartbeat" in w), _settle.get("generation")),
      (True, ["HEARTBEAT"], 1, "supported"))
check("REQ-321: 외부화 동거는 오버라이드로 비활성", (_co(_settle, "partner-sync").get("disabled_by_override"), _co(_settle, "partner-sync").get("window_risk")), (True, False))
check("REQ-321: 서버를 끈 JobRunr 동거 기록", _co(_notify, "heartbeat").get("server_disabled"), True)
_d321c = _dj(_ST / "conflict", "dbscheduler:notify2", startup=_FIXTURE_STARTUP)
check("REQ-321c: 대상 테이블을 쓰는 동거 FixedDelay → coexisting_conflict", (_gen(_d321c), _co(_d321c, "sweeper").get("window_risk")),
      (("unsupported", ["coexisting_conflict"]), True))
_cinj = _copy_project(_ST / "conflict")
_cf = next(_cinj.rglob("ConflictTasks.java"))
_cf.write_text(_cf.read_text(encoding="utf-8").replace("OneTimeTask<String>", "OneTimeTask<Req>").replace('"notify2", String.class', '"notify2", Req.class')
               + "\nrecord Req(String userId) implements java.io.Serializable { }\n", encoding="utf-8")
_d321ci = _dj(None, "dbscheduler:notify2", proj=_cinj, startup=_FIXTURE_STARTUP)
check("REQ-321c/C-I11: 주입 경로 대상도 같다", ((_d321ci.get("data") or {}).get("encoding"), _gen(_d321ci)), ("java_custom", ("unsupported", ["coexisting_conflict"])))
_d318l = _dj(_ST / "persistent-coexist", "dbscheduler:notify3", startup=_FIXTURE_STARTUP)
check("REQ-321d: recurringWithPersistentSchedule 동거 → parkable false", _co(_d318l, "ps-sweep").get("parkable"), False)
check("REQ-318l: 주차 불가 동거와 테이블 중첩 → shared 아님, MySQL → isolated", (_corr(_d318l)[0], _iso(_d318l)), ("payload_field", ("isolated_instance", "db")))
_zh = _co(_dj(_ST / "zone-seoul", "jobrunr:z1", startup=_FIXTURE_STARTUP), "z-hard")
check("REQ-321e: 하드코딩 cron 동거 cron6·zone", (_zh.get("cron6"), _zh.get("zone")), (["0 0 3 * * *"], "Asia/Seoul"))

# REQ-322 target_reexec
check("REQ-322a: db-scheduler FixedDelay 10s 대상", _gen(_dj(_ST / "fixed-target", "dbscheduler:fast", startup=_FIXTURE_STARTUP)), ("unsupported", ["target_reexec"]))
check("REQ-322b: db-scheduler cron */5 대상", _gen(_dj(_ST / "cron-fast", "dbscheduler:cronfast", startup=_FIXTURE_STARTUP)), ("unsupported", ["target_reexec"]))
check("REQ-322c: JobRunr interval PT5M 대상", _gen(_dj(_ST / "cron-fast", "jobrunr:jrint", startup=_FIXTURE_STARTUP)), ("unsupported", ["target_reexec"]))
check("REQ-322d: JobRunr cron */10 대상", _gen(_dj(_ST / "cron-fast", "jobrunr:jrfast", startup=_FIXTURE_STARTUP)), ("unsupported", ["target_reexec"]))
check("REQ-322e: chain-kickoff PT6H → supported", _gen(_J["jobrunr:chain-kickoff"]), ("supported", []))

# REQ-323 오버라이드
check("REQ-323a: jobrunr 대상 인자", set(["--jobrunr.background-job-server.enabled=true", "--jobrunr.background-job-server.poll-interval-in-seconds=5",
      "--jobrunr.jobs.default-number-of-retries=0", "--jobrunr.jobs.retry-back-off-time-seed=3600", "--jobrunr.dashboard.enabled=false",
      "--jobrunr.miscellaneous.allow-anonymous-data-usage=false"]) <= set(_ov(_settle)), True)
check("REQ-323b: JobRunr 대상 없는 SUT", set(["--jobrunr.background-job-server.enabled=false", "--jobrunr.dashboard.enabled=false",
      "--jobrunr.miscellaneous.allow-anonymous-data-usage=false"]) <= set(_ov(_notify)), True)
check("REQ-323b: 대상 없는 SUT 에 enabled=true 없음", "--jobrunr.background-job-server.enabled=true" in _ov(_notify), False)
_COMMON = {"--db-scheduler.polling-interval=1s", "--db-scheduler.delay-startup-until-context-ready=true", "--spring.batch.job.enabled=false",
           "--spring.quartz.auto-startup=false"}
check("REQ-323c: 모든 진입점 공통 인자", [n for n in _NAMES9 if not _COMMON <= set(_ov(_J[n]))], [])
check("REQ-323d: 비대상 외부화 '-'", ("--app.dbs.sync-schedule=-" in _ov(_settle), "--app.jobs.settle-cron=-" in _ov(_notify), "--app.dbs.sync-schedule=-" in _ov(_notify)),
      (True, True, True))
check("REQ-323e: JobRunr 외부화 대상 cron", "--app.jobs.settle-cron=0 0 1 1 *" in _ov(_settle), True)
_ivp = _copy_project(_ST / "jobrunr-only")
_ivj = next(_ivp.rglob("OnlyJobs.java"))
_ivj.write_text(_ivj.read_text(encoding="utf-8").replace('cron = "0 2 * * *"', 'interval = "${app.only.every}"'), encoding="utf-8")
_ivy = _ivp / "src/main/resources/application.yml"
_ivy.write_text(_ivy.read_text(encoding="utf-8") + "app:\n  only:\n    every: PT1H\n", encoding="utf-8")
check("REQ-323e: JobRunr 외부화 대상 interval → P365D", "--app.only.every=P365D" in _ov(_dj(None, "jobrunr:only", proj=_ivp, startup=_FIXTURE_STARTUP)), True)
check("REQ-323: 앱에 없는 라이브러리 인자는 붙이지 않음", [o for o in _ov(_dj(_ST / "jobrunr-only", "jobrunr:only", startup=_FIXTURE_STARTUP)) if o.startswith("--db-scheduler.")], [])
check("REQ-323f: 공유 모드 진입점 shared_overrides(평탄 인자)", (_COMMON | {"--jobrunr.background-job-server.enabled=false"}) <= set(_notify.get("shared_overrides") or []),
      True)
check("REQ-323f: shared_overrides 에 dbjob 외부화 스케줄 인자 없음(구조화 기록으로 분리)", [o for o in _notify.get("shared_overrides") or [] if o.startswith("--app.")], [])
check("REQ-323f: shared_schedule_overrides 구조화 기록", sorted((r.get("property"), r.get("entry"), r.get("disable_value"), r.get("target_value"))
                                                           for r in _notify.get("shared_schedule_overrides") or []),
      [("app.dbs.sync-schedule", "dbscheduler:partner-sync", "-", None), ("app.jobs.settle-cron", "jobrunr:settle-daily", "-", None)])
check("REQ-323f: 테스트별 인스턴스 진입점 shared_schedule_overrides 비어 있음", _settle.get("shared_schedule_overrides"), [])
check("REQ-323f: 공유 SUT 에 JobRunr 서버를 켜지 않음", "--jobrunr.background-job-server.enabled=true" in (_notify.get("shared_overrides") or []), False)
check("REQ-323f: 테스트별 인스턴스 진입점 shared_overrides 비어 있음", _settle.get("shared_overrides"), [])
check("REQ-323: 오버라이드 키 중복 없음", [n for n in _NAMES9 if len({o.split("=", 1)[0] for o in _ov(_J[n])}) != len(_ov(_J[n]))], [])

# REQ-323f 합성 규칙: 공유 대상의 자기 값이 다른 진입점의 비활성 값을 이긴다 (외부화 recurring 2개 모두 serialized)
from common_lib import shared_sut  # noqa: E402
_two = _pg_copy(_FX)
(_two / "src/main/java/com/example/dbjob/tasks/OtherSyncTaskConfig.java").write_text(
    (_two / "src/main/java/com/example/dbjob/tasks/PartnerSyncTaskConfig.java").read_text(encoding="utf-8")
    .replace("PartnerSyncTaskConfig", "OtherSyncTaskConfig").replace("partnerSync(", "otherSync(").replace('"partner-sync"', '"other-sync"')
    .replace("app.dbs.sync-schedule", "app.dbs.other-schedule"), encoding="utf-8")
_twy = _two / "src/main/resources/application.yml"
_twy.write_text(_twy.read_text(encoding="utf-8").replace('  dbs:\n', '  dbs:\n    other-schedule: "FIXED_DELAY|7200s"\n'), encoding="utf-8")
_ps2 = _dj(None, "dbscheduler:partner-sync", proj=_two, startup=_FIXTURE_STARTUP)
_os2 = _dj(None, "dbscheduler:other-sync", proj=_two, startup=_FIXTURE_STARTUP)
check("REQ-323f: 외부화 recurring 2개 모두 serialized", (_iso(_ps2), _iso(_os2)), (("serialized", "db"), ("serialized", "db")))
check("REQ-323f: 자기 기록에만 target_value", sorted((r["entry"], r["target_value"]) for r in _ps2.get("shared_schedule_overrides") or []),
      [("dbscheduler:other-sync", None), ("dbscheduler:partner-sync", "FIXED_DELAY|86400s"), ("jobrunr:settle-daily", None)])
_m2 = [dict(_ps2, name="dbscheduler:partner-sync"), dict(_os2, name="dbscheduler:other-sync")]
_args2, _warn2 = shared_sut.compose_schedule_overrides(_m2)
check("REQ-323f: 합성 — 두 공유 대상 모두 자기 값, 비대상은 비활성", (sorted(_args2), _warn2),
      (sorted(["--app.dbs.sync-schedule=FIXED_DELAY|86400s", "--app.dbs.other-schedule=FIXED_DELAY|86400s", "--app.jobs.settle-cron=-"]), []))
_args1, _ = shared_sut.compose_schedule_overrides(_m2[:1])
check("REQ-323f: 합성 — run 에 없는 진입점의 스케줄은 비활성", sorted(_args1),
      sorted(["--app.dbs.sync-schedule=FIXED_DELAY|86400s", "--app.dbs.other-schedule=-", "--app.jobs.settle-cron=-"]))
check("REQ-323f: 합성 — 공유 one-time 만 있으면 전부 비활성", sorted(shared_sut.compose_schedule_overrides([_notify])[0]),
      ["--app.dbs.sync-schedule=-", "--app.jobs.settle-cron=-"])
check("REQ-323f: 합성 — 같은 키 다른 target_value 는 첫 값 + 경고",
      (lambda r: (r[0], len(r[1])))(shared_sut.compose_schedule_overrides([
          {"name": "a", "shared_schedule_overrides": [{"property": "k", "entry": "a", "disable_value": "-", "target_value": "X"}]},
          {"name": "b", "shared_schedule_overrides": [{"property": "k", "entry": "b", "disable_value": "-", "target_value": "Y"}]}])),
      (["--k=X"], 1))

# REQ-319f: 쓰기 불가 데이터(주입 경로)에 shared_correlated·serialized 강제 → exit 2
for _fm in ("shared_correlated", "serialized"):
    _p319f = _copy_project(_FX)
    _stage_dbjob_startup(_p319f, _FIXTURE_STARTUP)
    _r319f = _ib("--path", str(_p319f), "--dbjob", "dbscheduler:send-mail", "--dbjob-isolation", _fm, "--no-save")
    check("REQ-319f: java_custom 에 %s 강제 → exit 2" % _fm, (_r319f.returncode, "주입 경로는 isolated_instance 만" in _r319f.stderr), (2, True))

# REQ-405: --external-calls·--parallel-override 를 --dbjob 에도 적용 (spec §7 D3)
_FEC = {"class": "PartnerClient", "external_calls": [],
        "di_dependencies": [{"type": "RestClient", "class": "RestClient", "fqn": "org.springframework.web.client.RestClient", "field_name": "client",
                             "test_strategy": "stub_via_wiremock", "url_properties": ["app.partner.base-url"]}]}
_fec_path = Path(tempfile.mkdtemp(prefix="ib-fec-")) / "fec-partner-sync.json"
_fec_path.write_text(json.dumps(_FEC), encoding="utf-8")
check("REQ-405a: 기본 external_isolation pending", (_psync.get("external_isolation") or {}).get("mode"), "pending")
_d405 = _dj(_FX, "dbscheduler:partner-sync", startup=_FIXTURE_STARTUP, extra=["--external-calls", str(_fec_path)])
check("REQ-405b: --external-calls 병합(url_prefix)", ((_d405.get("external_isolation") or {}).get("mode"), (_d405.get("external_isolation") or {}).get("url_properties")),
      ("url_prefix", ["app.partner.base-url"]))
check("REQ-405b: 미적용 경고 없음", any("아직 적용되지 않음" in w for w in _d405.get("warnings", [])), False)
_d405c = _dj(_FX, "dbscheduler:notify-user", startup=_FIXTURE_STARTUP, extra=["--parallel-override", "shared_scan"])
check("REQ-405c: --parallel-override 적용", ((_d405c.get("parallel_safety") or {}).get("verdict"), ((_d405c.get("parallel_safety") or {}).get("override") or {}).get("by")),
      ("shared_scan", "user"))
_p405 = _copy_project(_FX)
_stage_dbjob_startup(_p405, _FIXTURE_STARTUP)
_ib("--path", str(_p405), "--dbjob", "dbscheduler:partner-sync", "--parallel-override", "shared_scan", "--external-calls", str(_fec_path))
_r405d = _ib("--path", str(_p405), "--dbjob", "dbscheduler:partner-sync", "--no-save")
_d405d = json.loads(_r405d.stdout) if _r405d.returncode == 0 else {}
check("REQ-405d: 재실행 시 이전 override·external_isolation 보존", ((_d405d.get("parallel_safety") or {}).get("verdict"), (_d405d.get("external_isolation") or {}).get("mode")),
      ("shared_scan", "url_prefix"))

# REQ-326 프로브 반영 재판정
_d326a = _dj(_FX, "jobrunr:settle-daily", startup=_startup_with("jobrunr", nudge_ok=False))
check("REQ-326a: nudge_ok=false → nudge_failed", _gen(_d326a), ("unsupported", ["nudge_failed"]))
check("REQ-326b: 프로브 기록 → confirmed·probe", ((_settle.get("version") or {}).get("confirmed"), (_settle.get("version") or {}).get("source")), (True, "probe"))
check("REQ-326c: far_future 프로브 값", (_dj(_FX, "dbscheduler:notify-user", startup=_startup_with("dbscheduler", far_future="TIMESTAMP '2037-12-31 00:00:00'")).get("meta") or {})
      .get("far_future"), "TIMESTAMP '2037-12-31 00:00:00'")
_d326d = _dj(_FX, "dbscheduler:notify-user", startup=_startup_with("dbscheduler", time_type="bigint"))
check("REQ-326d: time_type bigint → unsupported_time_type", _gen(_d326d), ("unsupported", ["unsupported_time_type"]))
check("REQ-326d: timestamp(PostgreSQL 형 포함)은 허용", _gen(_dj(_FX, "dbscheduler:notify-user", startup=_startup_with("dbscheduler", time_type="timestamp with time zone"))),
      ("supported", []))

# REQ-324b 필드
check("REQ-324b: adapter·adapter_java_class·version·meta", all(k in _settle for k in ("adapter", "adapter_java_class", "version", "meta"))
      and set(_settle.get("version") or {}) == {"value", "source", "confirmed"}, True)
check("REQ-324: 판정 필드 존재", all(k in _notify for k in ("correlation", "isolation", "trigger", "shared_overrides", "coexisting", "injection", "parallel_safety",
                                                           "generation", "generation_reasons", "warnings")), True)

# REQ-304·305a 가짜 어댑터 (런타임 등록 → inproc)
with _registered(fake_v1.FakeV1):
    _f1 = _dbjob(_PG_FAKE, "fakesched:f1", inproc=True)
    _ALL_RESULTS.append(("f1/v1", _f1))
check("REQ-304a: fake_v1 + PG → unsupported", (_f1.get("generation"), (_f1.get("generation_reasons") or [""])[0].split(":")[0]), ("unsupported", "no_isolation"))
check("REQ-305a: adapter·meta·overrides 가 가짜 어댑터 값", (_f1.get("adapter"), "fake_runs" in ((_f1.get("meta") or {}).get("tables") or {}).values(),
                                                    any(o.startswith("--fake.") for o in _ov(_f1))), ("fake_v1", True, True))
check("REQ-305c: 가짜 batch-map 에 실 라이브러리 문자열 0건", [t for t in ("jobrunr", "scheduled_tasks", "db-scheduler.") if t in json.dumps(_f1)], [])
with _registered(fake_v2.FakeV2):
    _f2 = _dbjob(_PG_FAKE, "fakesched:f1", inproc=True)
    _o2 = _dbjob(_PG_FAKE, "fakesched:o1", inproc=True)
    _o2p = _dbjob(_PG_FAKE, "fakesched:o1", inproc=True, startup=_FIXTURE_STARTUP)
    _ALL_RESULTS.extend([("f1/v2", _f2), ("o1/v2", _o2), ("o1/v2p", _o2p)])
check("REQ-304b: fake_v2 + PG → serialized", _iso(_f2), ("serialized", "db"))
check("REQ-304b: fake_v2 serialized → nudge", _tmode(_f2), "nudge")
check("REQ-304c: fake_v2 one-time 쓰기 불가 데이터 → injection_unavailable", (_o2.get("generation"), (_o2.get("generation_reasons") or [""])[0].split(":")[0]),
      ("unsupported", "injection_unavailable"))
check("C11: fake_v2(supports_inject=false) + 프로브 → override", _o2p.get("generation_reasons"), ["injection_unavailable: override"])

# REQ-404d: non_target_probe=false 어댑터의 하드코딩 동거 잡이 대상 테이블을 씀
_PG_FAKE_HARD_COEXIST = _copy_project(_PG_FAKE)
_fkj = next(_PG_FAKE_HARD_COEXIST.rglob("FakeJobs.java"))
_fkt = _fkj.read_text(encoding="utf-8")
_fkj.write_text(_fkt[:_fkt.rstrip().rfind("}")] + '\n    @FakeRecurring("sweep")\n    public void sweep() {\n        jdbc.update("DELETE FROM FAKE_T");\n    }\n}\n', encoding="utf-8")
with _registered(fake_v3.FakeV3):
    _f3 = _dbjob(None, "fakesched:f1", inproc=True, proj=_PG_FAKE_HARD_COEXIST)
    _ALL_RESULTS.append(("f1/v3", _f3))
check("REQ-404d: non_target_probe=false + 대상 테이블 동거 → coexisting_conflict", (_f3.get("generation_reasons") or [""])[0].startswith("coexisting_conflict:"), True)
with _registered(fake_v1.FakeV1):
    _f1h = _dbjob(None, "fakesched:f1", inproc=True, proj=_PG_FAKE_HARD_COEXIST)
check("REQ-404d: non_target_probe=true 면 같은 동거는 충돌 아님", any(r.startswith("coexisting_conflict:") for r in _f1h.get("generation_reasons", [])), False)

# 방어: 미등록 어댑터·어댑터가 모르는 kind → 크래시 대신 unsupported_version
for _lbl, _ad, _kd in (("미등록 어댑터", "nope_v0", "x.recurring"), ("모르는 kind", "jobrunr_v9", "x.unknown")):
    _gd = dbjob_judge.judge({"name": "x:y", "lib": "x", "adapter": _ad, "trigger": {"kind": _kd}, "generation_reasons": [], "warnings": []}, {}) if dbjob_judge else {}
    _ALL_RESULTS.append((_lbl, _gd))
    check("방어: %s → unsupported_version" % _lbl, (_gd.get("generation"), _gen(_gd)[1], (_gd.get("trigger") or {}).get("path")),
          ("unsupported", ["unsupported_version"], "unsupported"))

# REQ-324a·c: 모든 사유 경로에서 닫힌 집합 밖 접두 0건
_reasons_all = [(n, r) for n, d in _ALL_RESULTS for r in (d["generation_reasons"] if "generation_reasons" in d else ["_error: %s" % d.get("_error")])]
check("REQ-324a: 닫힌 집합 밖 접두 0건", [x for x in _reasons_all if not x[1].startswith(_PREFIXES)], [])
check("REQ-324a: 순회한 사유 접두 종류(≥ 8)", len({r.split(":")[0] for _n, r in _reasons_all}) >= 8, True)
check("REQ-324c: injection_unavailable 하위 사유", sorted({r.split(": ", 1)[1] for _n, r in _reasons_all if r.startswith("injection_unavailable:")}),
      ["json", "loader", "override", "unprobed"])
check("lint: dbjob_judge.py 격리 lint 0건", [h for h in __import__("common_lib.dbjob_adapters.lint", fromlist=["scan"]).scan(_REPO, __import__(
    "common_lib.dbjob_adapters.registry", fromlist=["ADAPTERS"]).ADAPTERS) if h[0].endswith(("dbjob_judge.py", "detect_dbjob.py"))], [])

# ─── 4a: runtime·form 주석 (REQ-501·502·513b·c·594) ───
import json as _json, shutil as _shutil, subprocess as _subprocess  # noqa: E402
_FX_PLAIN = _REPO / "tests" / "spring-batch-plain"
_FX_RES = _REPO / "tests" / "springboot-resident"
_FX_STATIC = _REPO / "tests" / "forms-static"


def _copy_fx(src: Path) -> Path:
    d = Path(tempfile.mkdtemp(prefix="ib-forms-")) / src.name
    _shutil.copytree(src, d, ignore=_shutil.ignore_patterns("target", ".bbtg"))
    return d


def _ib(*args) -> tuple:
    """inspect-batch CLI 서브프로세스 → (rc, stdout JSON 또는 {}, stderr)."""
    p = _subprocess.run([sys.executable, str(_SKILL / "cli.py")] + list(args), capture_output=True, text=True, timeout=300)
    try:
        data = _json.JSONDecoder().raw_decode(p.stdout.lstrip())[0] if p.stdout.strip() else {}
    except ValueError:
        data = {}
    return p.returncode, data, p.stderr


def _rows(path: Path) -> dict:
    """--list 행을 이름 → 행 dict 로."""
    _rc, data, _err = _ib("--path", str(path), "--list", "--no-save")
    return {e["name"]: e for e in data.get("entry_points", [])}


_rows_b = _rows(_REPO / "tests" / "springboot-batch")
check("REQ-502a: 1차 fixture 행에 runtime/form/lifecycle", sorted({(r["kind"], r.get("runtime"), r.get("form"), r.get("lifecycle")) for r in _rows_b.values()}),
      [("batch_job", "boot", "F1", "terminating"), ("runner", "boot", "F1r", "terminating")])
check("REQ-513c: 종료형 Runner(PurgeRunner)는 terminating", _rows_b["PurgeRunner"].get("lifecycle"), "terminating")
check("REQ-594a: 기존 행에 generation 키를 붙이지 않는다", any("generation" in r for r in _rows_b.values()), False)
_rc, _purge, _e = _ib("--path", str(_REPO / "tests/springboot-batch"), "--runner", "com.example.settle.runner.PurgeRunner", "--no-save")
check("REQ-502a: 진입점 분석에도 form/runtime (generation 없음)", (_purge.get("form"), _purge.get("runtime"), "generation" in _purge), ("F1r", "boot", False))
_rows_s = _rows(_REPO / "tests" / "springboot-scheduled")
check("REQ-513b: @Scheduled·Quartz 는 resident (form 불변)",
      sorted({(r["kind"], r.get("lifecycle")) for r in _rows_s.values() if r["kind"] in ("scheduled_method", "quartz_job")}),
      [("quartz_job", "resident"), ("scheduled_method", "resident")])
_rows_d = _rows(_REPO / "tests" / "springboot-dbjob")
check("REQ-502a: 3b 진입점은 form=ext, lifecycle=resident", sorted({(r.get("form"), r.get("lifecycle")) for r in _rows_d.values()}), [("ext", "resident")])
_rc, _dj, _e = _ib("--path", str(_REPO / "tests/springboot-dbjob"), "--dbjob", next(iter(_rows_d.values()))["name"], "--no-save")
check("REQ-502a: --dbjob 진입점 분석도 3b 선언 형식 form 을 4a form=ext 로 덮는다 (spec E-11)", _dj.get("form"), "ext")
_rc, _d, _err = _ib("--path", str(_FX_STATIC / "plain-java"), "--list", "--no-save")
check("REQ-501c: 진입점 없는 plain 앱 → exit 2 + runtime=plain", (_rc, "runtime=plain" in _err), (2, True))


# ─── 4a: forms-probe 소비기 (REQ-525d, S-I5 fail-closed) ───
import hashlib as _hashlib  # noqa: E402
_spec_cli = importlib.util.spec_from_file_location("ib_cli_probe", _SKILL / "cli.py")
_cli = importlib.util.module_from_spec(_spec_cli)
_spec_cli.loader.exec_module(_cli)


def _probe_app(jar_bytes=b"jar-v1", probe=None, raw=None) -> Path:
    root = Path(tempfile.mkdtemp(prefix="ib-probe-"))
    env = root / ".bbtg" / "artifacts" / "test-env"
    env.mkdir(parents=True)
    (root / "app.jar").write_bytes(jar_bytes)
    (env / "runtime.json").write_text(_json.dumps({"jar": "app.jar"}), encoding="utf-8")
    if raw is not None:
        (env / "forms-probe.json").write_text(raw, encoding="utf-8")
    elif probe is not None:
        (env / "forms-probe.json").write_text(_json.dumps(probe), encoding="utf-8")
    return root


_SHA_V1 = _hashlib.sha256(b"jar-v1").hexdigest()
_RT_BOOT = {"runtime": "boot", "adapter": "boot3", "score": 10, "reasons": ["r"], "reason": None}


def _probe_run(root: Path) -> dict:
    return _cli._finish({"kind": "runner", "name": "A", "probe": {"verified": None}}, _RT_BOOT, _cli._load_probe(root))


_pr = _probe_run(_probe_app(probe={"jar_sha256": _SHA_V1, "entries": {"A": {"verified": True, "exit_code": 0}}}))
check("REQ-525d: verified:true → probe.verified True, 사유 없음", (_pr["probe"]["verified"], [r for r in _pr.get("generation_reasons", []) if r.startswith("override_unverified:")]), (True, []))
_pr = _probe_run(_probe_app(probe={"jar_sha256": _SHA_V1, "entries": {"A": {"verified": False, "exit_code": 3, "external_checked": False}}}))
check("REQ-525d: verified:false → False + override_unverified: 사유", (_pr["probe"]["verified"], [r[:20] for r in _pr.get("generation_reasons", []) if r.startswith("override_unverified:")]),
      (False, ["override_unverified:"]))
_pr = _probe_run(_probe_app(probe={"jar_sha256": _SHA_V1, "entries": {"A": {"verified": False, "exit_code": 3, "external_checked": False,
                                                                             "reason": "override_unverified: one_shot overrides did not take effect"}}}))
check("REQ-534d: probe reason (one_shot) → that override_unverified: text in generation_reasons; non-prefixed reason ignored",
      ([r for r in _pr.get("generation_reasons", []) if r.startswith("override_unverified:")],
       [r.startswith("override_unverified: forms-probe did not confirm overrides (exit 1,")
        for r in _probe_run(_probe_app(probe={"jar_sha256": _SHA_V1, "entries": {"A": {"verified": False, "exit_code": 1, "reason": "free text"}}}))
        .get("generation_reasons", []) if r.startswith("override_unverified:")]),
      (["override_unverified: one_shot overrides did not take effect"], [True]))
_pr = _probe_run(_probe_app(jar_bytes=b"jar-v2", probe={"jar_sha256": _SHA_V1, "entries": {"A": {"verified": True}}}))
check("REQ-525d(S-I5): jar 해시 불일치(프로브 뒤 재빌드) → verified False + stale 사유",
      (_pr["probe"]["verified"], any("application jar changed since forms-probe" in r for r in _pr.get("generation_reasons", []))), (False, True))
_pr = _probe_run(_probe_app(probe={"jar_sha256": _SHA_V1, "entries": {"B": {"verified": True}}}))
check("REQ-525d: 프로브에 없는 진입점 → verified 그대로 None, 사유 없음", (_pr["probe"]["verified"], [r for r in _pr.get("generation_reasons", []) if r.startswith("override_unverified:")]), (None, []))
check("REQ-525d: forms-probe.json 이 깨졌으면 {}", _cli._load_probe(_probe_app(raw="{not json")), {})
check("REQ-525d: forms-probe.json 이 없으면 {}", _cli._load_probe(_probe_app()), {})


# 내용 다이제스트 (fix round 1 #2): 타임스탬프만 다른 재빌드는 stale 이 아니고, 클래스가 바뀌면 stale 이다
import io as _io, zipfile as _zipfile  # noqa: E402
from common_lib.coverage_tools import jar_content_digest as _jcd  # noqa: E402


def _zip_bytes(entries: dict, date=(2024, 1, 1, 0, 0, 0)) -> bytes:
    buf = _io.BytesIO()
    with _zipfile.ZipFile(buf, "w") as z:
        for n, b in entries.items():
            z.writestr(_zipfile.ZipInfo(n, date_time=date), b)
    return buf.getvalue()


_Z1 = _zip_bytes({"a/Main.class": b"v1", "META-INF/MANIFEST.MF": b"m"})
_zroot = _probe_app(jar_bytes=_Z1, probe={"entries": {"A": {"verified": True}}})
_zdig = _jcd(_zroot / "app.jar")
(_zroot / ".bbtg/artifacts/test-env/forms-probe.json").write_text(_json.dumps({"jar_sha256": _zdig, "entries": {"A": {"verified": True}}}), encoding="utf-8")
check("REQ-525d(#2): 프로브가 기록한 내용 다이제스트와 같으면 stale 아님", _probe_run(_zroot)["probe"]["verified"], True)
(_zroot / "app.jar").write_bytes(_zip_bytes({"a/Main.class": b"v1", "META-INF/MANIFEST.MF": b"m"}, (2033, 3, 3, 3, 3, 2)))
check("REQ-525d(#2): 타임스탬프만 다른 재빌드 → stale 아님", _probe_run(_zroot)["probe"]["verified"], True)
(_zroot / "app.jar").write_bytes(_zip_bytes({"a/Main.class": b"v2", "META-INF/MANIFEST.MF": b"m"}))
_zr = _probe_run(_zroot)
check("REQ-525d(#2): 클래스 내용이 바뀌면 stale → verified False + 사유", (_zr["probe"]["verified"], any("jar changed since forms-probe" in r for r in _zr.get("generation_reasons", []))), (False, True))
# Task 12 fix round 1 (리뷰 §B ii): 폴백(copy_dependencies)으로 verified 된 결과는, 뒤에 runnable_jar 로 재판정된 runtime.json 과 함께 쓰지 않는다
_cs = _probe_app(probe={"jar_sha256": _SHA_V1, "entries": {"A": {"verified": True, "classpath_strategy": "copy_dependencies"}}})
(_cs / ".bbtg/artifacts/test-env/runtime.json").write_text(_json.dumps({"jar": "app.jar", "strategy": "runnable_jar"}), encoding="utf-8")
_csr = _probe_run(_cs)
check("REQ-525d: forms-probe classpath_strategy ≠ runtime.json strategy → verified False + override_unverified: 사유",
      (_csr["probe"]["verified"], any(r.startswith("override_unverified:") and "classpath" in r for r in _csr.get("generation_reasons", []))), (False, True))
(_cs / ".bbtg/artifacts/test-env/runtime.json").write_text(_json.dumps({"jar": "app.jar", "strategy": "copy_dependencies"}), encoding="utf-8")
check("REQ-525d: classpath_strategy 가 같으면 verified 유지", _probe_run(_cs)["probe"]["verified"], True)
_cs2 = _probe_app(probe={"jar_sha256": _SHA_V1, "entries": {"A": {"verified": True, "classpath_strategy": "copy_dependencies"}, "B": {"verified": True}}})
(_cs2 / ".bbtg/artifacts/test-env/runtime.json").write_text(_json.dumps({"jar": "app.jar", "strategy": "runnable_jar"}), encoding="utf-8")
check("REQ-525d: classpath_strategy 를 기록하지 않은 entry 는 이 검사로 바꾸지 않는다(커밋된 이전 형식 호환)",
      _cli._finish({"kind": "runner", "name": "B", "probe": {"verified": None}}, _RT_BOOT, _cli._load_probe(_cs2))["probe"]["verified"], True)


# ─── 4a F2 탐지 (REQ-510, 503, 504, 521, 525d, 540c, 541a, 594) ───
_pl = _copy_fx(_FX_PLAIN)
_rc, _settle, _e = _ib("--path", str(_pl), "--job", "settle", "--no-save")
check("REQ-510a: settle — main·인자 형식·job_arg", (_settle.get("launch") or {}).get("runtime_main"),
      {"main": "com.example.plain.SettleMain", "style": "annotation_context", "args_format": "<jobName> k=v...", "job_arg": "settle"})
check("REQ-510c: settle — Job 파라미터 이름 목록", (_settle.get("launch") or {}).get("job_parameters"), ["batchKey"])
check("REQ-510a: settle — 종료 코드 매핑·식별 파라미터·스텝", ((_settle.get("exit_code") or {}).get("mapping"), ((_settle.get("launch") or {}).get("identity_param") or {}).get("name"),
      [s["name"] for s in _settle.get("steps", [])]), ({"COMPLETED": 0, "otherwise": 1}, "bbtg.tid", ["settleStep"]))
check("REQ-541a: settle — partner.base-url 재정의 → url_prefix", ((_settle.get("external_isolation") or {}).get("mode"), (_settle.get("external_isolation") or {}).get("url_properties")),
      ("url_prefix", ["partner.base-url"]))
check("REQ-540a: F2 는 1차 공유 DB + bbtg.tid 모델 (db_per_test 필드 없음)", ("isolation" in _settle, (_settle.get("parallel_safety") or {}).get("verdict")), (False, "unknown"))
_rc, _arch, _e = _ib("--path", str(_pl), "--job", "archiveJob", "--no-save")
_arm = (_arch.get("launch") or {}).get("runtime_main") or {}
check("REQ-510b: archiveJob — XML·CommandLineJobRunner·이름 규칙", (_arm.get("style"), _arm.get("xml"), _arch.get("file_stem"), _arch.get("pascal_name")),
      ("command_line_job_runner", "jobs/archive-job.xml", "archiveJob", "ArchiveJob"))
check("REQ-510b: archiveJob — tasklet 클래스·테이블", ([(s.get("tasklet") or {}).get("class") for s in _arch.get("steps", [])],
      sorted(t["name"] for t in (_arch.get("parallel_safety") or {}).get("tables", []))), (["com.example.plain.tasklet.ArchiveTasklet"], ["ARCHIVE_SOURCE", "ARCHIVE_TARGET"]))
check("REQ-510b: archiveJob — 종료 코드는 매퍼 문서값을 기록하되 2 를 단언하지 말라고 적는다 (실측: 없는 Job → exit 1)",
      ((_arch.get("exit_code") or {}).get("generator"), (_arch.get("exit_code") or {}).get("mapping"), "exit 2 를 단언하지 않는다" in (_arch.get("exit_code") or {}).get("note", "")),
      ("CommandLineJobRunner", {"COMPLETED": 0, "FAILED": 1, "JOB_NOT_PROVIDED": 2, "NO_SUCH_JOB": 2, "default": 1}, True))
_rc, _leg, _e = _ib("--path", str(_pl), "--job", "legacyExport", "--no-save")
check("REQ-521a: legacyExport — classpath 파일 → overlay_file", sorted((o["key"], o["via"], o["role"]) for o in _leg.get("overrides", [])),
      [("legacy.db.password", "overlay_file", "db_password"), ("legacy.db.url", "overlay_file", "db_url"), ("legacy.db.user", "overlay_file", "db_user")])
# 4b Task 6 fix: F2 실행기(run-batch-job·probe)는 env 주입을 하지 않는다 → getenv 출처를 재정의 가능으로 보면 fail-open
_ge = _copy_fx(_FX_PLAIN)
_gef = _ge / "src/main/java/com/example/plain/config/LegacyJobConfig.java"
_get = _gef.read_text(encoding="utf-8")
_get = _get.replace('@Value("${legacy.db.url}") String url, ', "").replace(
    "dataSource.setJdbcUrl(url);",
    'dataSource.setJdbcUrl(java.util.Optional.ofNullable(System.getenv("LEGACY_DB_URL")).orElse("jdbc:mysql://prod-db:3306/legacy"));\n'
    '        String partner = System.getenv("PARTNER_BASE_URL") != null ? System.getenv("PARTNER_BASE_URL") : "http://partner.example:8080";')
_gef.write_text(_get, encoding="utf-8")
_rc, _gleg, _e = _ib("--path", str(_ge), "--job", "legacyExport", "--no-save")
check("REQ-524b: F2 getenv DB URL stays unsupported (no silent env via)",
      (_gleg.get("generation"), sorted(r.split(":")[0] for r in _gleg.get("generation_reasons", [])),
       sorted(o["key"] for o in _gleg.get("overrides", [])), any(o.get("via") == "env" for o in _gleg.get("overrides", []))),
      ("unsupported", ["external_url_hardcoded", "jdbc_url_hardcoded"], ["legacy.db.password", "legacy.db.user"], False))
_rc, _fix, _e = _ib("--path", str(_pl), "--job", "fixedMain", "--no-save")
check("REQ-510a: fixedMain — 고정 키만 → trigger_unavailable:", (_fix.get("generation"), [r.split(":")[0] for r in _fix.get("generation_reasons", [])]),
      ("unsupported", ["trigger_unavailable"]))
_rc, _none, _e = _ib("--path", str(_pl), "--job", "noSuchJob", "--no-save")
check("REQ-510a: 없는 Job → exit 1", _rc, 1)
(_pl / ".bbtg/artifacts/test-env").mkdir(parents=True, exist_ok=True)
(_pl / ".bbtg/artifacts/test-env/forms-probe.json").write_text(_json.dumps({"jar_sha256": None, "resources": {},   # runtime.json·jar 없음 → 지금 해시도 None (stale 아님)
                                                                            "entries": {"settle": {"verified": True, "exit_code": 0},
                                                                                        "strictExport": {"verified": False, "exit_code": 1}}}), encoding="utf-8")
_rc, _s2, _e = _ib("--path", str(_pl), "--job", "settle", "--no-save")
_rc, _x2, _e = _ib("--path", str(_pl), "--job", "strictExport", "--no-save")
check("REQ-525d: forms-probe 소비 — verified true 는 유지, false 는 override_unverified:",
      (_s2.get("probe"), _s2.get("generation"), _x2.get("probe"), [r.split(":")[0] for r in _x2.get("generation_reasons", [])]),
      ({"required": True, "verified": True}, "supported", {"required": True, "verified": False}, ["override_unverified"]))
check("REQ-525d: --list 도 프로브를 반영", _rows(_pl)["strictExport"].get("generation"), "unsupported")
# 4b Task 14: 프로브 overlay_file 폴백 소비 (spec §8.3 — 검증된 via 가 overlay_file 이면 classpath 파일 출처의 jvm_sysprop 키를 overlay_file 로)
_fbp = _copy_fx(_FX_PLAIN)
(_fbp / ".bbtg/artifacts/test-env").mkdir(parents=True, exist_ok=True)
(_fbp / ".bbtg/artifacts/test-env/forms-probe.json").write_text(_json.dumps({"jar_sha256": None, "resources": {}, "entries": {
    "strictExport": {"verified": True, "exit_code": 0, "via": "overlay_file", "via_fallback_from": "jvm_sysprop"},
    "settle": {"verified": True, "exit_code": 0, "via": "jvm_sysprop"}}}), encoding="utf-8")
_rc, _fbx, _e = _ib("--path", str(_fbp), "--job", "strictExport", "--no-save")
_rc, _fbs, _e = _ib("--path", str(_fbp), "--job", "settle", "--no-save")
_fbrow = _rows(_fbp)["strictExport"]
check("REQ-525d: inspect consumes fallback via → no override_unverified:",
      (sorted((o["key"], o["via"]) for o in _fbx.get("overrides", [])), _fbx.get("generation"), _fbx.get("generation_reasons"), _fbx.get("probe"),
       sorted({o["via"] for o in _fbrow.get("overrides", [])}), _fbrow.get("generation"), _fbrow.get("generation_reasons"),
       sorted({o["via"] for o in _fbs.get("overrides", [])})),
      ([("strict.db.password", "overlay_file"), ("strict.db.url", "overlay_file"), ("strict.db.user", "overlay_file")], "supported", [],
       {"required": True, "verified": True}, ["overlay_file"], "supported", [], ["jvm_sysprop"]))
(_fbp / ".bbtg/artifacts/test-env/forms-probe.json").write_text(_json.dumps({"jar_sha256": None, "resources": {}, "entries": {
    "strictExport": {"verified": False, "exit_code": 1, "via": "jvm_sysprop", "fallback": {"via": "overlay_file", "verified": False, "exit_code": 1}}}}), encoding="utf-8")
_rc, _fbu, _e = _ib("--path", str(_fbp), "--job", "strictExport", "--no-save")
check("REQ-525d: 폴백도 미검증이면 via 는 정적 판정 그대로 + override_unverified:",
      (sorted({o["via"] for o in _fbu.get("overrides", [])}), [r.split(":")[0] for r in _fbu.get("generation_reasons", [])]), (["jvm_sysprop"], ["override_unverified"]))
(_fbp / ".bbtg/artifacts/test-env/forms-probe.json").write_text(_json.dumps({"jar_sha256": "0" * 64, "resources": {}, "entries": {
    "strictExport": {"verified": True, "exit_code": 0, "via": "overlay_file", "via_fallback_from": "jvm_sysprop"}}}), encoding="utf-8")
_rc, _fbt, _e = _ib("--path", str(_fbp), "--job", "strictExport", "--no-save")
check("REQ-525d: stale 프로브(jar 해시 불일치)의 overlay 폴백은 소비하지 않는다",
      (sorted({o["via"] for o in _fbt.get("overrides", [])}), (_fbt.get("probe") or {}).get("verified")), (["jvm_sysprop"], False))
_st = _copy_fx(_FX_PLAIN)
(_st / ".bbtg/artifacts/test-env").mkdir(parents=True, exist_ok=True)
(_st / "target").mkdir(exist_ok=True)
(_st / "target/app.jar").write_bytes(b"rebuilt")
(_st / ".bbtg/artifacts/test-env/runtime.json").write_text(_json.dumps({"runtime": "spring", "jar": "target/app.jar"}), encoding="utf-8")
(_st / ".bbtg/artifacts/test-env/forms-probe.json").write_text(_json.dumps({"jar_sha256": "0" * 64, "resources": {},
                                                                            "entries": {"settle": {"verified": True, "exit_code": 0}}}), encoding="utf-8")
_rc, _s3, _e = _ib("--path", str(_st), "--job", "settle", "--no-save")
check("REQ-525d: 프로브 뒤 jar 가 바뀌면(sha256 불일치) verified=false + override_unverified: (S-I5)",
      ((_s3.get("probe") or {}).get("verified"), any("jar changed since forms-probe" in r for r in _s3.get("generation_reasons", []))), (False, True))
_gr = _copy_fx(_FX_PLAIN)
(_gr / "build.gradle").write_text("plugins { id 'java' }\n", encoding="utf-8")
_rc, _gj, _e = _ib("--path", str(_gr), "--job", "settle", "--no-save")
check("REQ-503a: Gradle 빌드 F2 → build_unsupported 없음 (4d Task 15: 지원 집합 Maven·Gradle·Ant·Eclipse — G-I1 갱신)",
      [r.split(":")[0] for r in _gj.get("generation_reasons", []) if r.startswith("build_")], [])
_pd = _copy_fx(_FX_PLAIN)
_bp = _pd / "src/main/resources/batch.properties"
_bp.write_text(_bp.read_text(encoding="utf-8").replace("jdbc:mysql://localhost:3306/plaindb?connectionTimeZone=UTC", "jdbc:postgresql://localhost:5432/plaindb"), encoding="utf-8")
_rc, _pj, _e = _ib("--path", str(_pd), "--job", "settle", "--no-save")
check("REQ-503a: PostgreSQL F2 → dialect_unsupported: (G-I2)", [r.split(":")[0] for r in _pj.get("generation_reasons", []) if r.startswith("dialect_")], ["dialect_unsupported"])
for _app, _prefix in (("job-operator", "form_unknown"), ("hardcoded-jdbc", "jdbc_url_hardcoded"), ("fs-config", "config_source_dynamic"),
                      ("remote-config", "config_source_dynamic"), ("runtime-conflict", "runtime_unknown")):
    _r = list(_rows(_FX_STATIC / _app).values())
    check("REQ-503a: %s → %s:" % (_app, _prefix), sorted({(str(x.get("generation")), any(g.startswith(_prefix + ":") for g in x.get("generation_reasons", []))) for x in _r}),
          [("unsupported", True)])
_amb = Path(tempfile.mkdtemp()) / "amb"
_main_t = ("package a;\nimport org.springframework.context.annotation.AnnotationConfigApplicationContext;\n"
           "public class %s { public static void main(String[] args) throws Exception { AnnotationConfigApplicationContext ctx = new AnnotationConfigApplicationContext(Cfg.class); "
           "ctx.getBean(args[0], Job.class); for (int i = 1; i < args.length; i++) { b.addString(args[i], args[i]); } } }\n")
for _rel, _body in {"pom.xml": "<project><properties><spring.version>6.1.14</spring.version></properties><dependencies><dependency><artifactId>spring-context</artifactId>"
                               "</dependency><dependency><artifactId>spring-batch-core</artifactId></dependency></dependencies></project>",
                    "src/main/java/a/Cfg.java": "package a;\nimport org.springframework.context.annotation.*;\n@Configuration\npublic class Cfg {\n"
                                                "  @Bean(name = \"j\")\n  public Job j(JobRepository r) { return new JobBuilder(\"j\", r).build(); }\n}\n",
                    "src/main/java/a/M1.java": _main_t % "M1", "src/main/java/a/M2.java": _main_t % "M2"}.items():
    (_amb / _rel).parent.mkdir(parents=True, exist_ok=True)
    (_amb / _rel).write_text(_body, encoding="utf-8")
_rc, _ambj, _e = _ib("--path", str(_amb), "--job", "j", "--no-save")
check("REQ-501d: 같은 Job 을 실행하는 main 2개 → 그 진입점만 runtime_unknown:", [r.split(":")[0] for r in _ambj.get("generation_reasons", [])], ["runtime_unknown"])
_rc, _sj, _e = _ib("--path", str(_REPO / "tests/springboot-batch"), "--job", "settlementJob", "--no-save")
check("REQ-594a: Boot Job 은 F2 필드를 갖지 않고 launch.property 불변", ("runtime_main" in (_sj.get("launch") or {}), "overrides" in _sj, "probe" in _sj,
      (_sj.get("launch") or {}).get("property")), (False, False, False, "spring.batch.job.name"))

# ─── 4a F2 리뷰 1라운드 (Task 8 #1~#7) ───
_F2_POM = ("<project><properties><spring.version>6.1.14</spring.version></properties><dependencies><dependency><artifactId>spring-context</artifactId>"
           "</dependency><dependency><artifactId>spring-batch-core</artifactId></dependency></dependencies></project>")
_F2_CFG = ("package a;\nimport org.springframework.context.annotation.*;\n@Configuration\npublic class Cfg {\n"
           "  @Bean(name = \"%s\")\n  public Job %s(JobRepository r) { return new JobBuilder(\"%s\", r).build(); }\n}\n")


def _f2_app(files: dict) -> Path:
    """{상대경로: 내용} → 임시 F2 앱 (pom 은 Spring 6 + spring-batch-core)."""
    root = Path(tempfile.mkdtemp(prefix="ib-f2r1-")) / "app"
    for rel, body in dict({"pom.xml": _F2_POM}, **files).items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(body, encoding="utf-8")
    return root


def _f2_main(body: str) -> str:
    return ("package a;\nimport org.springframework.context.annotation.AnnotationConfigApplicationContext;\n"
            "public class M { public static void main(String[] args) throws Exception { AnnotationConfigApplicationContext ctx = new AnnotationConfigApplicationContext(Cfg.class); "
            "%s JobParametersBuilder b = new JobParametersBuilder(); for (int i = 1; i < args.length; i++) { b.addString(args[i], args[i]); } } }\n" % body)


def _pfx(job: dict) -> list:
    return [r.split(":")[0] for r in job.get("generation_reasons", [])]


_cond = _f2_app({"src/main/java/a/Cfg.java": _F2_CFG % ("j", "j", "j"),
                 "src/main/java/a/M.java": _f2_main('Job job = args[0].equals("x") ? ctx.getBean("j", Job.class) : ctx.getBean("k", Job.class);')})
_rc, _cj, _e = _ib("--path", str(_cond), "--job", "j", "--no-save")
check("REQ-510a(리뷰 #1): 조건 분기로 Job 을 고르는 main → 고정 Job 으로 보지 않고 form_unknown:",
      ((_cj.get("launch") or {}).get("runtime_main"), _pfx(_cj)), (None, ["form_unknown"]))
_bn = _f2_app({"src/main/java/a/Cfg.java": _F2_CFG % ("nightlyBean", "nightly", "nightly"),
               "src/main/java/a/M.java": _f2_main('Job job = ctx.getBean("nightlyBean", Job.class);')})
_rc, _bj, _e = _ib("--path", str(_bn), "--job", "nightly", "--no-save")
check("REQ-510a(리뷰 #5): @Bean(name) 이 Job 이름과 다르면 job_arg 는 빈 이름",
      ((_bj.get("launch") or {}).get("runtime_main"), "form_unknown" in _pfx(_bj)),
      ({"main": "a.M", "style": "annotation_context", "args_format": "k=v...", "job_arg": "nightlyBean"}, False))
_fq = _f2_app({"src/main/java/a/Cfg.java": _F2_CFG % ("j", "j", "j"),
               "src/main/java/a/M.java": _f2_main("Job job = ctx.getBean(args[0], org.springframework.batch.core.Job.class);")})
_rc, _fj, _e = _ib("--path", str(_fq), "--job", "j", "--no-save")
check("REQ-510a(리뷰 #6): FQN Job.class 도 getBean 으로 인식",
      (((_fj.get("launch") or {}).get("runtime_main") or {}).get("args_format"), "form_unknown" in _pfx(_fj)), ("<jobName> k=v...", False))


def _f2_fwd(loop: str) -> list:
    app = _f2_app({"src/main/java/a/Cfg.java": _F2_CFG % ("j", "j", "j"),
                   "src/main/java/a/M.java": ("package a;\nimport org.springframework.context.annotation.AnnotationConfigApplicationContext;\n"
                                              "public class M { public static void main(String[] args) throws Exception { AnnotationConfigApplicationContext ctx = new AnnotationConfigApplicationContext(Cfg.class); "
                                              "Job job = ctx.getBean(\"j\", Job.class); JobParametersBuilder b = new JobParametersBuilder(); %s } }\n" % loop)})
    return [r for r in _pfx(_ib("--path", str(app), "--job", "j", "--no-save")[1]) if r == "trigger_unavailable"]


check("REQ-510a(리뷰 #3): 중괄호 없는 for 전달 루프 → 전달로 인정",
      _f2_fwd('for (String a : args) b.addString(a.split("=")[0], a.split("=")[1]);'), [])
check("REQ-510a(리뷰 #3): 중괄호 없는 무관 for 루프 뒤 블록의 고정 addString 은 전달이 아님",
      _f2_fwd('for (String a : args) System.out.println(a); if (true) { b.addString("runDate", "2026-01-01"); }'), ["trigger_unavailable"])
check("REQ-510a(리뷰 #4): DefaultJobParametersConverter().getJobParameters(…args…) → 전달로 인정",
      _f2_fwd('JobParameters p = new DefaultJobParametersConverter().getJobParameters(StringUtils.splitArrayElementsIntoProperties(args, "="));'), [])
_ex = _f2_app({"src/main/java/a/Cfg.java": _F2_CFG % ("j", "j", "j"),
               "src/main/java/a/M.java": _f2_main('Job job = ctx.getBean("j", Job.class); System.exit(e.getStatus().isUnsuccessful() ? 1 : 0);')})
_exj = _ib("--path", str(_ex), "--job", "j", "--no-save")[1].get("exit_code") or {}
check("REQ-510a(리뷰 #7): 인식하지 못한 종료 코드 식 → generator none + '정적으로 확인하지 못함'",
      (_exj.get("generator"), "정적으로 확인하지 못함" in (_exj.get("note") or "")), ("none", True))
_TASKLET_SRC = "package a;\npublic class T { public RepeatStatus execute(StepContribution c, ChunkContext x) { return null; } }\n"
_XML_HEAD = ('<?xml version="1.0"?>\n<beans:beans xmlns="http://www.springframework.org/schema/batch" '
             'xmlns:beans="http://www.springframework.org/schema/beans">\n')
_xd = _f2_app({"src/main/java/a/T.java": _TASKLET_SRC,
               "src/main/resources/jobs/d.xml": _XML_HEAD + '  <beans:bean id="t" class="a.T"/>\n'
                                                '  <job id="dJob"><step id="s1"><tasklet ref="t"/></step></job>\n</beans:beans>\n'})
_rc, _dj, _e = _ib("--path", str(_xd), "--job", "dJob", "--no-save")
check("REQ-510b(리뷰 #2): 기본 네임스페이스 <job> + <beans:bean> → tasklet 클래스 해석",
      ([(s.get("tasklet") or {}).get("class") for s in _dj.get("steps", [])], [r for r in _dj.get("generation_reasons", []) if "step bean class not resolved" in r]),
      (["a.T"], []))
_xi = _f2_app({"src/main/java/a/T.java": _TASKLET_SRC,
               "src/main/resources/jobs/beans.xml": _XML_HEAD + '  <beans:bean id="t" class="a.T"/>\n</beans:beans>\n',
               "src/main/resources/jobs/i.xml": _XML_HEAD + '  <beans:import resource="beans.xml"/>\n'
                                                '  <job id="iJob"><step id="s1"><tasklet ref="t"/></step></job>\n</beans:beans>\n'})
_rc, _ij, _e = _ib("--path", str(_xi), "--job", "iJob", "--no-save")
check("REQ-510b(리뷰 #2): tasklet 빈이 import 한 다른 XML 에 있어도 해석",
      [(s.get("tasklet") or {}).get("class") for s in _ij.get("steps", [])], ["a.T"])
_xu = _f2_app({"src/main/resources/jobs/u.xml": _XML_HEAD + '  <job id="uJob"><step id="s1"><tasklet ref="missing"/></step></job>\n</beans:beans>\n'})
_rc, _uj, _e = _ib("--path", str(_xu), "--job", "uJob", "--no-save")
check("REQ-510b(리뷰 #2 fail-closed): 스텝 빈 클래스를 끝내 못 풀면 supported 로 두지 않고 trigger_unavailable:",
      (_uj.get("generation"), [r.split(":")[0] for r in _uj.get("generation_reasons", []) if "step bean class not resolved" in r]),
      ("unsupported", ["trigger_unavailable"]))

# ─── 4a F6a 탐지 (REQ-513, 540, 541a, 542) ───
_RP = "com.example.resident.loop."
_res = _copy_fx(_FX_RES)
_rc, _hb, _e = _ib("--path", str(_res), "--resident", _RP + "HeartbeatRunner#run", "--no-save")
check("REQ-513a: HeartbeatRunner — Runner threaded 루프, heartbeat INSERT", ((_hb.get("loop") or {}).get("hook"), (_hb.get("loop") or {}).get("threading"),
      (_hb.get("start_method") or {}).get("loop_method"), (_hb.get("observe") or {}).get("target")),
      ("runner", "threaded", "beat", {"kind": "db_write", "table": "heartbeat", "access": "insert", "predicate": None}))
check("REQ-513d: 주기 = @Value 키", ((_hb.get("loop") or {}).get("period") or {}).get("source"), {"key": "app.heartbeat.period-ms", "default": "120000"})
check("REQ-542c: 무력화 불가·효과 안 겹침 → cohabitants_uncontrolled 기록, generation supported",
      (sorted(_hb.get("cohabitants_uncontrolled") or []), _hb.get("generation")), ([_RP + "MetricsReporter#onReady", _RP + "OutboxPoller#start"], "supported"))
check("REQ-542a: 외부화 @Scheduled 동거 → 무력화 인자 + trigger.overrides", ([(c.get("controllable"), c.get("disable_args")) for c in _hb.get("cohabitants", [])
      if c["name"].endswith("CleanupScheduler#purge")], "--app.cleanup.cron=-" in ((_hb.get("trigger") or {}).get("overrides") or [])), ([(True, ["--app.cleanup.cron=-"])], True))
check("REQ-540a: 상주형 = 테스트별 스키마(db_per_test)", ((_hb.get("isolation") or {}).get("mode"), _hb.get("file_stem"), _hb.get("pascal_name")),
      ("db_per_test", "heartbeat-runner-run", "HeartbeatRunnerRun"))
_rc, _ob, _e = _ib("--path", str(_res), "--resident", _RP + "OutboxPoller#start", "--no-save")
check("REQ-513e: OutboxPoller — @PostConstruct+submit, UPDATE 상수 조건, 외부 URL 프로퍼티",
      ((_ob.get("loop") or {}).get("hook"), (_ob.get("loop") or {}).get("threading"), (_ob.get("observe") or {}).get("target"), (_ob.get("effects") or {}).get("url_properties")),
      ("post_construct", "threaded", {"kind": "db_write", "table": "outbox", "access": "update", "predicate": "status = 'SENT'"}, ["partner.base-url"]))
check("REQ-541a: F6a 외부 URL → url_prefix + cli_arg 재정의", ((_ob.get("external_isolation") or {}).get("mode"),
      sorted((o["key"], o["via"]) for o in _ob.get("overrides", []))), ("url_prefix", [("partner.base-url", "cli_arg"), ("spring.datasource.url", "cli_arg")]))
_rc, _mr, _e = _ib("--path", str(_res), "--resident", _RP + "MetricsReporter#onReady", "--no-save")
check("REQ-513a: MetricsReporter — Ready inline 루프", ((_mr.get("loop") or {}).get("hook"), (_mr.get("loop") or {}).get("threading"), ((_mr.get("observe") or {}).get("target") or {}).get("table")),
      ("ready", "inline", "metrics_snapshot"))
_rr = _rows(_res)
check("REQ-505a·REQ-502b: --list — F6a 3 + F6b 1, runner 행 없음", sorted((r["kind"], r.get("form")) for r in _rr.values()),
      [("resident_loop", "F6a"), ("resident_loop", "F6a"), ("resident_loop", "F6a"), ("scheduled_method", "F6b")])
_rc, _rl, _e = _ib("--path", str(_res), "--list", "--no-save")
check("REQ-505a: kinds.resident_loop = 3, runner = 0", ((_rl.get("kinds") or {}).get("resident_loop"), (_rl.get("kinds") or {}).get("runner")), (3, 0))
for _app, _target, _prefix in (("overlap-loops", "*", "coexisting_conflict"), ("runner-inline", "com.example.st.TickerListener#onReady", "trigger_unavailable"),
                               ("postconstruct-inline", "*", "trigger_unavailable"), ("ready-ready-unordered", "*", "trigger_unavailable"),
                               ("read-only-loop", "*", "trigger_unavailable")):
    _r = _rows(_FX_STATIC / _app)
    _pick = list(_r.values()) if _target == "*" else [_r.get(_target, {})]
    check("REQ-503a·REQ-542b: %s → %s:" % (_app, _prefix), sorted({(str(x.get("generation")), any(g.startswith(_prefix + ":") for g in x.get("generation_reasons", []))) for x in _pick}),
          [("unsupported", True)])
check("REQ-513a: runner-inline — 앞선 inline Runner 자신은 지원", _rows(_FX_STATIC / "runner-inline").get("com.example.st.PumpRunner#run", {}).get("generation"), "supported")
_deep = Path(tempfile.mkdtemp()) / "deep"
for _rel, _body in {"pom.xml": "<project><parent><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-parent</artifactId><version>3.2.5</version></parent></project>",   # groupId 없으면 plain_java17 과 동점(runtime_unknown) — 실제 Maven pom 형태로
                    "src/main/java/a/App.java": "package a;\n@SpringBootApplication\npublic class App { public static void main(String[] args) { SpringApplication.run(App.class, args); } }\n",
                    "src/main/java/a/DeepRunner.java": "package a;\n@Component\npublic class DeepRunner implements ApplicationRunner {\n"
                    "  private final JdbcTemplate jdbcTemplate;\n  public DeepRunner(JdbcTemplate j) { this.jdbcTemplate = j; }\n"
                    "  @Override public void run(ApplicationArguments args) { helper(); }\n  private void helper() { deeper(); }\n"
                    "  private void deeper() { while (true) { jdbcTemplate.update(\"INSERT INTO t (x) VALUES (1)\"); } }\n}\n",
                    "src/main/java/a/Ticker.java": "package a;\n@Component\npublic class Ticker implements ApplicationRunner {\n"
                    "  private final JdbcTemplate jdbcTemplate;\n  public Ticker(JdbcTemplate j) { this.jdbcTemplate = j; }\n"
                    "  @Override public void run(ApplicationArguments args) { new Thread(this::tick).start(); }\n"
                    "  private void tick() { while (true) { jdbcTemplate.update(\"INSERT INTO tick_log (x) VALUES (1)\"); try { Thread.sleep(2000); } catch (InterruptedException e) { return; } } }\n}\n"}.items():
    (_deep / _rel).parent.mkdir(parents=True, exist_ok=True)
    (_deep / _rel).write_text(_body, encoding="utf-8")
_dr = _rows(_deep)
check("REQ-513c: 루프가 2단계 깊은 헬퍼에 있는 Runner 는 종료형 F1r 로 남는다 (Review Focus 5)",
      ((_dr.get("DeepRunner") or {}).get("kind"), (_dr.get("DeepRunner") or {}).get("form"), (_dr.get("DeepRunner") or {}).get("lifecycle"), "a.DeepRunner#run" in _dr),
      ("runner", "F1r", "terminating", False))
_rc, _tk, _e = _ib("--path", str(_deep), "--resident", "a.Ticker#run", "--no-save")
check("REQ-513d: 주기 하드코딩 → literal_ms", ((_tk.get("loop") or {}).get("period") or {}), {"source": None, "literal_ms": 2000})
_pg = _copy_fx(_FX_RES)
_yml = _pg / "src/main/resources/application.yml"
_yml.write_text(_yml.read_text(encoding="utf-8").replace("jdbc:mysql://localhost:3306/residentdb?connectionTimeZone=UTC", "jdbc:postgresql://localhost:5432/residentdb"), encoding="utf-8")
_rc, _pgj, _e = _ib("--path", str(_pg), "--resident", _RP + "HeartbeatRunner#run", "--no-save")
check("REQ-540b: PostgreSQL → lock 격리 + 사유 기록", ((_pgj.get("isolation") or {}).get("mode"), "postgresql" in ((_pgj.get("isolation") or {}).get("reason") or "")), ("lock", True))
_inj = _copy_fx(_FX_RES)
_cs = _inj / "src/main/java/com/example/resident/schedule/CleanupScheduler.java"
_cs.write_text(_cs.read_text(encoding="utf-8").replace('@Scheduled(cron = "${app.cleanup.cron}")', '@Scheduled(cron = "0 0 3 * * *")'), encoding="utf-8")
(_inj / ".bbtg/artifacts/test-env").mkdir(parents=True, exist_ok=True)
(_inj / ".bbtg/artifacts/test-env/scheduled-startup.json").write_text(_json.dumps({"injection_ok": True, "launcher_class": "x.L", "loader_path": "/bbtg"}), encoding="utf-8")
_rc, _ij, _e = _ib("--path", str(_inj), "--resident", _RP + "HeartbeatRunner#run", "--no-save")
check("REQ-542a: 하드코딩 @Scheduled 동거 + 주입 가능 → controllable, scheduled-inject 로 기동",
      ([c.get("controllable") for c in _ij.get("cohabitants", []) if c["name"].endswith("CleanupScheduler#purge")], (_ij.get("trigger") or {}).get("service")), ([True], "scheduled-inject"))
_BLK = ('package com.example.settle;\nimport org.springframework.boot.ApplicationArguments;\nimport org.springframework.boot.ApplicationRunner;\n'
        'import org.springframework.core.annotation.Order;\nimport org.springframework.jdbc.core.JdbcTemplate;\nimport org.springframework.stereotype.Component;\n'
        '@Component\n%s\npublic class BlockerRunner implements ApplicationRunner {\n  private final JdbcTemplate jdbcTemplate;\n'
        '  public BlockerRunner(JdbcTemplate j) { this.jdbcTemplate = j; }\n'
        '  @Override public void run(ApplicationArguments args) { while (true) { jdbcTemplate.update("INSERT INTO blocker_log (x) VALUES (1)"); } }\n}\n')
_bo = _copy_fx(_REPO / "tests/springboot-batch")
(_bo / "src/main/java/com/example/settle/BlockerRunner.java").write_text(_BLK % "@Order(-1)", encoding="utf-8")
_bor = [r for r in _rows(_bo).values() if r["kind"] == "batch_job"]
check("REQ-513a·REQ-503a: 순서 -1 inline Runner 루프 → 순서 0 Batch 자동 실행이 막혀 batch_job 전부 trigger_unavailable: (S-I4)",
      (bool(_bor), all(r.get("generation") == "unsupported" and any("blocked by inline runner loop" in g for g in r.get("generation_reasons", [])) for r in _bor)),
      (True, True))
_rc, _boj, _e = _ib("--path", str(_bo), "--job", _bor[0]["name"] if _bor else "x", "--no-save")
check("REQ-503a: 진입점 분석(--job)도 같은 차단 사유", any("blocked by inline runner loop" in g for g in _boj.get("generation_reasons", [])), True)
_bl = _copy_fx(_REPO / "tests/springboot-batch")
(_bl / "src/main/java/com/example/settle/BlockerRunner.java").write_text(_BLK % "", encoding="utf-8")
check("REQ-513a: @Order 없는(최저 순서) inline Runner 루프는 순서 0 Batch 자동 실행을 막지 않는다",
      sorted({r.get("generation", "supported") for r in _rows(_bl).values() if r["kind"] == "batch_job"}), ["supported"])   # 지원 행에는 generation 키가 없다 (T7 규칙, #3)
_INIT = ('package %s;\nimport jakarta.annotation.PostConstruct;\nimport org.springframework.jdbc.core.JdbcTemplate;\nimport org.springframework.stereotype.Component;\n'
         '@Component\npublic class InitLoop {\n  private final JdbcTemplate jdbcTemplate;\n  public InitLoop(JdbcTemplate j) { this.jdbcTemplate = j; }\n'
         '  @PostConstruct void init() { while (true) { jdbcTemplate.update("INSERT INTO init_log (x) VALUES (1)"); } }\n}\n')


def _with_init_loop(fixture: str) -> dict:
    """기존 fixture 사본 + inline 초기화 메서드 루프 클래스 하나 → --list 행 (원본 fixture·골든은 그대로)."""
    d = _copy_fx(_REPO / "tests" / fixture)
    pkg_dir = next(p for p in (d / "src/main/java").rglob("*.java")).parent
    (pkg_dir / "InitLoop.java").write_text(_INIT % pkg_dir.relative_to(d / "src/main/java").as_posix().replace("/", "."), encoding="utf-8")
    return _rows(d)


check("REQ-503a: inline 초기화 메서드 루프 → quartz_job·scheduled_method 전부 trigger_unavailable: (S-I4, 사전 점검 #4)",
      sorted({(r["kind"], r.get("generation")) for r in _with_init_loop("springboot-scheduled").values() if r["kind"] in ("quartz_job", "scheduled_method")}),
      [("quartz_job", "unsupported"), ("scheduled_method", "unsupported")])
check("REQ-503a: inline 초기화 메서드 루프 → batch_job·runner(F1·F1r)도 trigger_unavailable: (spec E-4)",
      sorted({(r["kind"], r.get("generation")) for r in _with_init_loop("springboot-batch").values() if r["kind"] in ("batch_job", "runner")}),
      [("batch_job", "unsupported"), ("runner", "unsupported")])
_rc, _b0, _e = _ib("--path", str(_REPO / "tests/springboot-batch"), "--list", "--no-save")
check("REQ-594a: 기존 Boot fixture 에 resident_loop 키·행 없음", ("resident_loop" in (_b0.get("kinds") or {}), any(r["kind"] == "resident_loop" for r in _b0.get("entry_points", []))), (False, False))


# ─── 4a F6a 관측 대상 규칙 보강 (Task 9 판정: wiremock 은 DB 쓰기가 없을 때만) ───
_PC_SRC = ('package a;\n@Component\npublic class PartnerClient {\n  @Value("${partner.base-url}")\n  private String baseUrl;\n'
           '  public boolean notify(String p) { return http.send(HttpRequest.newBuilder(URI.create(baseUrl + "/notify")).POST(null).build(), null) != null; }\n}\n')
_LOOP_SRC = ('package a;\n@Component\npublic class %s implements ApplicationRunner {\n  private final JdbcTemplate jdbcTemplate;\n  private final PartnerClient partnerClient;\n'
             '  public %s(JdbcTemplate j, PartnerClient c) { this.jdbcTemplate = j; this.partnerClient = c; }\n'
             '  @Override public void run(ApplicationArguments args) { new Thread(this::loop).start(); }\n'
             '  private void loop() { while (true) { %s partnerClient.notify("x"); } }\n}\n')


def _f6a_app(files: dict) -> Path:
    """최소 Boot 앱(App + PartnerClient) + files → 임시 프로젝트 루트."""
    d = Path(tempfile.mkdtemp()) / "f6a"
    base = {"pom.xml": "<project><parent><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-parent</artifactId><version>3.2.5</version></parent></project>",
            "src/main/java/a/App.java": "package a;\n@SpringBootApplication\npublic class App { public static void main(String[] args) { SpringApplication.run(App.class, args); } }\n",
            "src/main/java/a/PartnerClient.java": _PC_SRC}
    for rel, body in {**base, **files}.items():
        (d / rel).parent.mkdir(parents=True, exist_ok=True)
        (d / rel).write_text(body, encoding="utf-8")
    return d


_ext = _f6a_app({"src/main/java/a/Notifier.java": _LOOP_SRC % ("Notifier", "Notifier", "")})
_rc, _nt, _e = _ib("--path", str(_ext), "--resident", "a.Notifier#run", "--no-save")
check("REQ-513e: DB 쓰기 없이 외부 호출만 하는 루프 → observe.target = wiremock (url_property·method·path_suffix)",
      ((_nt.get("observe") or {}).get("target"), _nt.get("generation")),
      ({"kind": "wiremock", "url_property": "partner.base-url", "method": "POST", "path_suffix": "/notify"}, "supported"))
_upd = _f6a_app({"src/main/java/a/Counter.java": _LOOP_SRC % ("Counter", "Counter", 'jdbcTemplate.update("UPDATE hits SET n = n + 1");')})
_rc, _ct, _e = _ib("--path", str(_upd), "--resident", "a.Counter#run", "--no-save")
check("REQ-513e: 상수·시각 SET 없는 UPDATE + 외부 호출 → DB 쓰기가 있으므로 wiremock 으로 대체하지 않고 trigger_unavailable:",
      ((_ct.get("observe") or {}).get("target"), _ct.get("generation"),
       any(g.startswith("trigger_unavailable:") for g in _ct.get("generation_reasons", []))),
      (None, "unsupported", True))
_rc, _ts, _e = _ib("--path", str(_FX_STATIC / "postconstruct-inline"), "--scheduled", "com.example.st.TickScheduler#tick", "--no-save")
check("REQ-503a: 진입점 분석(--scheduled)도 inline 초기화 메서드 루프 차단 사유 (${app.delay} 미정의여도)",
      (_ts.get("generation"), any("blocks context refresh" in g and g.startswith("trigger_unavailable:") for g in _ts.get("generation_reasons", []))),
      ("unsupported", True))

# ─── 4a F6a 리뷰 1라운드 (Task 9 #1~#11) ───
def _cls_src(name: str, body: str, extra: str = "implements ApplicationRunner", ann: str = "") -> str:
    """JdbcTemplate 생성자 주입을 가진 a.<name> 컴포넌트 소스."""
    return ("package a;\n@Component\n%s\npublic class %s %s {\n  private final JdbcTemplate jdbcTemplate;\n  public %s(JdbcTemplate j) { this.jdbcTemplate = j; }\n%s\n}\n"
            % (ann, name, extra, name, body))


def _res_rows(files: dict) -> dict:
    """_f6a_app(최소 Boot 앱) + {클래스 이름: 소스} → --list 행."""
    return _rows(_f6a_app({"src/main/java/a/%s.java" % k: v for k, v in files.items()}))


_OTHER = _cls_src("Other", '  @Override public void run(ApplicationArguments a) { jdbcTemplate.update("INSERT INTO o (x) VALUES (1)"); }\n')
_INS = 'jdbcTemplate.update("INSERT INTO t (x) VALUES (1)");'


def _loop_of(rows: dict, name: str) -> tuple:
    r = rows.get(name) or {}
    return (r.get("kind"), (r.get("loop") or {}).get("threading"), (r.get("loop") or {}).get("pattern"))


_r1 = _res_rows({"Poller": _cls_src("Poller", "  private final ExecutorService ex = Executors.newSingleThreadExecutor();\n"
                                    "  @PostConstruct void start() {\n    ex.submit(() ->\n        pollForever());\n  }\n"
                                    "  private void pollForever() { while (true) { %s } }\n" % _INS, extra=""),
                 "Other": _OTHER})
check("REQ-513a(리뷰 #1): 식 람다 인계(submit(() -> m())) → threaded, 앱 전체를 막지 않는다",
      (_loop_of(_r1, "a.Poller#start"), ((_r1.get("a.Poller#start") or {}).get("loop") or {}).get("hook"), (_r1.get("Other") or {}).get("generation", "supported")),
      (("resident_loop", "threaded", "while_true"), "post_construct", "supported"))
_r2 = _res_rows({"Anon": _cls_src("Anon", "  @Override public void run(ApplicationArguments a) {\n    new Thread(new Runnable() {\n      @Override public void run() {\n"
                                  "        while (true) { %s }\n      }\n    }).start();\n  }\n" % _INS, ann="@Order(-5)"),
                 "AnonT": _cls_src("AnonT", "  @Override public void run(ApplicationArguments a) {\n    new Thread() {\n      public void run() { for (;;) { %s } }\n    }.start();\n  }\n" % _INS,
                                   ann="@Order(-4)"),
                 "Other": _OTHER})
check("REQ-513a(리뷰 #2): 익명 Runnable·Thread 하위 클래스의 run 본문 → threaded, 뒤 Runner 를 막지 않는다",
      (_loop_of(_r2, "a.Anon#run"), _loop_of(_r2, "a.AnonT#run"), (_r2.get("Other") or {}).get("generation", "supported")),
      (("resident_loop", "threaded", "while_true"), ("resident_loop", "threaded", "for_ever"), "supported"))
_r3 = _res_rows({"Pager": _cls_src("Pager", '  @Override public void run(ApplicationArguments a) {\n    while (true) {\n      int n = jdbcTemplate.update("UPDATE item SET done = 1 WHERE done = 0 LIMIT 100");\n'
                                   "      if (n == 0) break;\n    }\n  }\n"),
                 "Pager2": _cls_src("Pager2", '  @Override public void run(ApplicationArguments a) {\n    for (;;) {\n      int n = jdbcTemplate.update("UPDATE item SET done = 1 WHERE done = 0 LIMIT 100");\n'
                                    "      if (n == 0) { return; }\n    }\n  }\n"),
                 "Waiter": _cls_src("Waiter", "  @Override public void run(ApplicationArguments a) { new Thread(this::loop).start(); }\n"
                                    "  private void loop() { while (true) { %s for (int i = 0; i < 3; i++) { if (i == 1) break; }\n"
                                    "    switch (1) { case 1: break; default: break; }\n"
                                    "    try { Thread.sleep(10); } catch (InterruptedException e) { return; } } }\n" % _INS)})
check("REQ-513c(리뷰 #3): 루프 최상위 break·return → 종료형 F1r. 중첩 루프·switch 의 break, InterruptedException catch 의 return 은 상주형 유지",
      ([(_r3.get(n) or {}).get("form") for n in ("Pager", "Pager2")], "a.Pager#run" in _r3, "a.Pager2#run" in _r3, _loop_of(_r3, "a.Waiter#run")),
      (["F1r", "F1r"], False, False, ("resident_loop", "threaded", "while_true")))
_FLAG_LOOP = "  @Override public void run(ApplicationArguments a) { new Thread(() -> { while (running) { %s } }).start(); }\n" % _INS
_r4 = _res_rows({"FlagOk": _cls_src("FlagOk", "  private volatile boolean running = true;\n" + _FLAG_LOOP + "  @PreDestroy void stop() { running = false; }\n"),
                 "FlagHook": _cls_src("FlagHook", "  private volatile boolean running = true;\n"
                                      "  @Override public void run(ApplicationArguments a) {\n    Runtime.getRuntime().addShutdownHook(new Thread(() -> running = false));\n"
                                      "    new Thread(this::loop).start();\n  }\n  private void loop() { while (running) { %s } }\n" % _INS),
                 "FlagHalt": _cls_src("FlagHalt", "  private volatile boolean running = true;\n" + _FLAG_LOOP + "  public void halt() { running = false; }\n"),
                 "FlagLocal": _cls_src("FlagLocal", "  @Override public void run(ApplicationArguments a) {\n    boolean hasMore = true;\n    while (hasMore) {\n"
                                       '      int n = jdbcTemplate.update("UPDATE item SET done = 1 WHERE done = 0 LIMIT 100");\n      hasMore = n > 0;\n    }\n  }\n'),
                 "FlagInLoop": _cls_src("FlagInLoop", "  private boolean more = true;\n  @Override public void run(ApplicationArguments a) {\n    while (more) {\n"
                                        '      int n = jdbcTemplate.update("UPDATE item SET done = 1 WHERE done = 0 LIMIT 100");\n      more = n > 0;\n    }\n  }\n')})
check("REQ-513a(리뷰 #4): while(flag) — 필드 + @PreDestroy·shutdown 훅에서만 대입 → while_flag 상주형",
      (_loop_of(_r4, "a.FlagOk#run"), _loop_of(_r4, "a.FlagHook#run")),
      (("resident_loop", "threaded", "while_flag"), ("resident_loop", "threaded", "while_flag")))
check("REQ-513c(리뷰 #4): while(flag) — 일반 메서드 대입·지역 변수·루프 안 대입 → 상주형 아님(F1r)",
      [((_r4.get(n) or {}).get("form"), "a.%s#run" % n in _r4) for n in ("FlagHalt", "FlagLocal", "FlagInLoop")], [("F1r", False)] * 3)
_rc, _hr, _e = _ib("--path", str(_FX_RES), "--runner", _RP + "HeartbeatRunner", "--no-save")
check("REQ-503a(리뷰 #5): --runner <루프 Runner> → fail closed (kind runner 유지, unsupported + --resident 안내, exit 0)",
      (_rc, _hr.get("kind"), _hr.get("generation"), _hr.get("generation_reasons")),
      (0, "runner", "unsupported", ["trigger_unavailable: runner %sHeartbeatRunner starts a resident loop; analyze with --resident %sHeartbeatRunner#run" % (_RP, _RP)]))
_r6 = _res_rows({"Tx": _cls_src("Tx", "  private final TransactionTemplate tt = null;\n"
                                "  @Override public void run(ApplicationArguments a) { tt.execute(status -> { while (true) { %s } }); }\n" % _INS, ann="@Order(-1)"),
                 "Exe": _cls_src("Exe", "  private final TaskExecutor taskExecutor = null;\n"
                                 "  @Override public void run(ApplicationArguments a) { taskExecutor.execute(() -> { while (true) { %s } }); }\n" % _INS, ann="@Order(-2)"),
                 "Other": _OTHER})
check("REQ-513a(리뷰 #6): execute(…) 는 수신자가 Executor 계열일 때만 인계 — TransactionTemplate 콜백 루프는 inline 이라 뒤 Runner 를 막는다",
      (_loop_of(_r6, "a.Tx#run")[1], _loop_of(_r6, "a.Exe#run")[1], (_r6.get("Other") or {}).get("generation"),
       any("blocked by inline runner loop a.Tx#run" in g for g in (_r6.get("Other") or {}).get("generation_reasons", []))),
      ("inline", "threaded", "unsupported", True))
_r7 = _res_rows({"ReadyParam": _cls_src("ReadyParam", "  @EventListener\n  public void onReady(ApplicationReadyEvent event) { while (true) { %s } }\n" % _INS, extra="")})
check("REQ-513a(리뷰 #7): @EventListener + ApplicationReadyEvent 파라미터 → ready 후보",
      (_loop_of(_r7, "a.ReadyParam#onReady"), ((_r7.get("a.ReadyParam#onReady") or {}).get("loop") or {}).get("hook")),
      (("resident_loop", "inline", "while_true"), "ready"))
_r8 = _res_rows({"PreSleep": _cls_src("PreSleep", "  @Override public void run(ApplicationArguments a) { new Thread(this::loop).start(); }\n"
                                      "  private void loop() { try { Thread.sleep(5000); } catch (InterruptedException e) { return; }\n"
                                      "    while (true) { %s try { Thread.sleep(1000); } catch (InterruptedException e) { return; } } }\n" % _INS),
                 "Sec": _cls_src("Sec", "  @Override public void run(ApplicationArguments a) { new Thread(this::loop).start(); }\n"
                                 "  private void loop() { while (true) { %s try { TimeUnit.SECONDS.sleep(3); } catch (InterruptedException e) { return; } } }\n" % _INS),
                 "SecProp": _cls_src("SecProp", '  @Value("${app.tick-seconds:5}")\n  private long tickSeconds;\n'
                                     "  @Override public void run(ApplicationArguments a) { new Thread(this::loop).start(); }\n"
                                     "  private void loop() { while (true) { %s try { TimeUnit.SECONDS.sleep(tickSeconds); } catch (InterruptedException e) { return; } } }\n" % _INS),
                 "AnyUnit": _cls_src("AnyUnit", '  @Value("${app.tick:5}")\n  private long tick;\n  private final TimeUnit unit = TimeUnit.SECONDS;\n'
                                     "  @Override public void run(ApplicationArguments a) { new Thread(this::loop).start(); }\n"
                                     "  private void loop() { while (true) { %s try { unit.sleep(tick); } catch (InterruptedException e) { return; } } }\n" % _INS)})
_p8 = {n: ((_r8.get("a.%s#run" % n) or {}).get("loop") or {}).get("period") for n in ("PreSleep", "Sec", "SecProp", "AnyUnit")}
check("REQ-513d(리뷰 #8): sleep 은 루프 본문 안에서만, TimeUnit 단위 → ms 환산, 프로퍼티 키는 단위 기록, 단위를 모르면 source None",
      _p8, {"PreSleep": {"source": None, "literal_ms": 1000}, "Sec": {"source": None, "literal_ms": 3000},
            "SecProp": {"source": {"key": "app.tick-seconds", "default": "5", "unit": "SECONDS"}, "literal_ms": None},
            "AnyUnit": {"source": None, "literal_ms": None}})
_rc, _sp, _e = _ib("--path", str(_f6a_app({"src/main/java/a/SecProp.java": _cls_src("SecProp", '  @Value("${app.tick-seconds:5}")\n  private long tickSeconds;\n'
                                          "  @Override public void run(ApplicationArguments a) { new Thread(this::loop).start(); }\n"
                                          "  private void loop() { while (true) { %s try { TimeUnit.SECONDS.sleep(tickSeconds); } catch (InterruptedException e) { return; } } }\n" % _INS)})),
                   "--resident", "a.SecProp#run", "--no-save")
check("REQ-513d(리뷰 #8): ms 가 아닌 단위의 주기 키에는 ms 재정의(period_override)를 만들지 않는다",
      ((_sp.get("trigger") or {}).get("period_override", "missing"), [o["key"] for o in _sp.get("overrides", []) if o.get("role") == "period"]), (None, []))
_SCHED_HTTP = ("package a;\n@Component\npublic class Pinger {\n  private final JdbcTemplate jdbcTemplate;\n  private final PartnerClient partnerClient;\n"
               "  public Pinger(JdbcTemplate j, PartnerClient c) { this.jdbcTemplate = j; this.partnerClient = c; }\n"
               '  @Scheduled(fixedDelay = 1000)\n  public void ping() { jdbcTemplate.update("INSERT INTO ping_log (x) VALUES (1)"); partnerClient.notify("p"); }\n}\n')
_rc, _wm, _e = _ib("--path", str(_f6a_app({"src/main/java/a/Notifier.java": _LOOP_SRC % ("Notifier", "Notifier", ""), "src/main/java/a/Pinger.java": _SCHED_HTTP})),
                   "--resident", "a.Notifier#run", "--no-save")
check("REQ-542b(리뷰 #9): 무력화 불가 @Scheduled 동거가 같은 base URL 을 호출 → url_properties 기록 + coexisting_conflict:",
      ([c.get("effects", {}).get("url_properties") for c in _wm.get("cohabitants", []) if c["name"] == "a.Pinger#ping"],
       any(g.startswith("coexisting_conflict: a.Pinger#ping") for g in _wm.get("generation_reasons", []))),
      ([["partner.base-url"]], True))
check("REQ-513e(리뷰 #11): 조건을 정할 수 없는 UPDATE 는 그 원인을 사유에 쓴다",
      [g for g in _ct.get("generation_reasons", []) if g.startswith("trigger_unavailable:")],
      ["trigger_unavailable: update in loop a.Counter#run has no constant or timestamp SET assignment to observe (hits)"])

# Task 10: runtime.json·forms-probe.json 은 test-env 산출물로 세지 않는다 (_isolation 의 "여러 개" 경고 오탐 방지)
_ds_spec = importlib.util.spec_from_file_location("ib_detect_sched_t10", Path(__file__).resolve().parent / "detect_sched.py")
_ds_t10 = importlib.util.module_from_spec(_ds_spec)
_ds_spec.loader.exec_module(_ds_t10)
_t10_root = Path(tempfile.mkdtemp(prefix="ib-t10-"))
_t10_env = _t10_root / ".bbtg" / "artifacts" / "test-env"
_t10_env.mkdir(parents=True)
for _n in ("plain-batch.json", "runtime.json", "forms-probe.json"):
    (_t10_env / _n).write_text("{}", encoding="utf-8")
_t10_warn = []
_ds_t10._isolation(_t10_root, [], {}, "", None, None, False, None, _t10_warn)
check("REQ-526b: runtime.json·forms-probe.json 은 test-env 산출물 개수에 안 든다", [w for w in _t10_warn if "여러 개" in w], [])

# ─── 4a F6a 재리뷰 (Task 9 N1·N2) ───
_PLOOP = '  private void loop() { while (true) { %s try { Thread.sleep(1000); } catch (InterruptedException e) { return; } } }\n' % _INS


def _pc_src(name: str, pre: str, call: str) -> str:
    """@PostConstruct start() 가 call 로 loop() 를 넘기는 a.<name>."""
    return _cls_src(name, pre + "  @PostConstruct void start() {\n    %s\n  }\n" % call + _PLOOP, extra="")


_N2 = {"VarExecs": _pc_src("VarExecs", "", "var ex = Executors.newSingleThreadExecutor();\n    ex.submit(() -> loop());"),
       "VarNewExec": _pc_src("VarNewExec", "", "var pool = new ThreadPoolTaskExecutor();\n    pool.execute(this::loop);"),
       "FjField": _pc_src("FjField", "  private final ForkJoinPool fj = new ForkJoinPool();\n", "fj.submit(() -> loop());"),
       "FjCommon": _pc_src("FjCommon", "", "ForkJoinPool.commonPool().execute(() -> loop());"),
       "Getter": _pc_src("Getter", "  private ExecutorService ex() { return Executors.newCachedThreadPool(); }\n", "ex().submit(() -> loop());"),
       "Inherited": _pc_src("Inherited", "", "executor.submit(() -> loop());").replace("public class Inherited ", "public class Inherited extends BaseWorker "),
       "UnknownType": _pc_src("UnknownType", "  private final WorkerPool workers = null;\n", "workers.execute(() -> loop());"),
       "Virtual": _pc_src("Virtual", "", "Thread.startVirtualThread(() -> loop());"),
       "OfVirtual": _pc_src("OfVirtual", "", "Thread.ofVirtual().name(\"v\").start(this::loop);"),
       "BaseWorker": "package a;\npublic abstract class BaseWorker { protected ExecutorService executor = Executors.newCachedThreadPool(); }\n",
       "Other": _OTHER}
_rn2 = _res_rows(_N2)
check("REQ-513a(재리뷰 N2): var 로컬·ForkJoinPool·getter·상속 필드·미상 타입 수신자·가상 스레드 → 인계(threaded), 앱 전체를 막지 않는다",
      ({n: _loop_of(_rn2, "a.%s#start" % n)[1] for n in _N2 if n not in ("BaseWorker", "Other")}, (_rn2.get("Other") or {}).get("generation", "supported")),
      ({n: "threaded" for n in _N2 if n not in ("BaseWorker", "Other")}, "supported"))
_rtp = _res_rows({"VarTx": _cls_src("VarTx", "  @Override public void run(ApplicationArguments a) {\n    var tt = new TransactionTemplate(null);\n"
                                    "    tt.execute(status -> { while (true) { %s } });\n  }\n" % _INS, ann="@Order(-1)"),
                  "JdbcCb": _cls_src("JdbcCb", "  @Override public void run(ApplicationArguments a) { jdbcTemplate.execute((java.sql.Connection c) -> { while (true) { %s } }); }\n" % _INS,
                                     ann="@Order(-2)"),
                  "Other": _OTHER})
check("REQ-513a(재리뷰 N2): *Template 수신자(var 로컬 포함)만 inline 유지 — 뒤 Runner 를 막는다",
      (_loop_of(_rtp, "a.VarTx#run")[1], _loop_of(_rtp, "a.JdbcCb#run")[1], (_rtp.get("Other") or {}).get("generation")), ("inline", "inline", "unsupported"))
_rn1 = _res_rows({"FlagRun": _cls_src("FlagRun", "  private volatile boolean running;\n"
                                      "  @Override public void run(ApplicationArguments a) { running = true; while (running) { %s } }\n" % _INS
                                      + "  @PreDestroy void stop() { running = false; }\n", ann="@Order(-1)"),
                  "FlagStart": _cls_src("FlagStart", "  private volatile boolean running;\n  @Override public void run(ApplicationArguments a) { start(); }\n"
                                        "  void start() { running = true; new Thread(() -> { while (running) { %s } }).start(); }\n" % _INS
                                        + "  @PreDestroy void stop() { running = false; }\n"),
                  "Other": _OTHER})
check("REQ-513a(재리뷰 N1): = true 대입은 무시 — run() 에서 running = true 후 while(running) 은 inline 상주 루프(뒤 Runner 차단)",
      (_loop_of(_rn1, "a.FlagRun#run"), (_rn1.get("Other") or {}).get("generation")), (("resident_loop", "inline", "while_flag"), "unsupported"))
check("REQ-513a(재리뷰 N1): start() 에서 running = true 후 new Thread(…while(running)…) 는 threaded 상주 루프",
      _loop_of(_rn1, "a.FlagStart#run"), ("resident_loop", "threaded", "while_flag"))

# ─── 최종 수정 F10: detect_resident.scan_resident 예외가 1·2단계 inspect 를 깨지 않는다 (경고 + 상주 루프 없음으로 처리) ───
def _ib_boom(*args):
    spec = importlib.util.spec_from_file_location("ib_cli_boom", _SKILL / "cli.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    def _boom(*_a, **_k):
        raise RuntimeError("detector exploded")
    mod.detect_resident.scan_resident = _boom
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            mod.main(list(args))
            rc = 0
        except SystemExit as exc:
            rc = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
        except Exception as exc:                # noqa: BLE001 — 수정 전에는 traceback 으로 끝난다(red)
            rc = "raised %s" % type(exc).__name__
    return rc, out.getvalue(), err.getvalue()


_brc, _bout, _berr = _ib_boom("--path", str(_REPO / "tests/springboot-batch"), "--list", "--no-save")
_bj = json.JSONDecoder().raw_decode(_bout.lstrip())[0] if _brc == 0 and _bout.strip() else {}
check("REQ-594(F10): --list — scan_resident 예외 → exit 0, 기존 진입점 유지, warnings 에 상주 탐지 실패 경고",
      (_brc, "settlementJob" in {e.get("name") for e in _bj.get("entry_points", [])}, any("resident" in w and "detector exploded" in w for w in _bj.get("warnings", []))),
      (0, True, True))
_brc, _bout, _berr = _ib_boom("--path", str(_REPO / "tests/springboot-batch"), "--job", "settlementJob", "--no-save")
check("REQ-594(F10): --job — scan_resident 예외 → exit 0, 진입점 JSON 출력, stderr 경고",
      (_brc, '"name": "settlementJob"' in _bout, "detector exploded" in _berr), (0, True, True))


# ─── 4b Task 7: --readiness-marker·--readiness-timeout·--fire-lead (spec §7.1, REQ-520b) ───
# 비 Boot 상주 탐지기(Task 8·9) 전이므로 readiness.select 를 부르는 대역 탐지기를 --resident 경로에 끼워 CLI 배선을 검증한다.
_T7_SEL = "a.Fake#run"


def _ib_t7(*args, fake=True):
    spec = importlib.util.spec_from_file_location("ib_cli_t7", _SKILL / "cli.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    def _fake_resident(name, src_root, parser, build, root, isolation=None):
        entry = {"kind": "resident_loop", "name": name, "file_stem": "fake-run", "generation": "supported", "generation_reasons": []}
        entry["readiness"] = mod.readiness.select(entry, root, {"agent": False, "log_literal": "fake scheduler started"})
        return entry
    if fake:
        mod.detect_resident.analyze_resident = _fake_resident
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            mod.main(list(args))
            rc = 0
        except SystemExit as exc:
            rc = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
    return rc, out.getvalue(), err.getvalue()


def _t7_json(out):
    return json.JSONDecoder().raw_decode(out.lstrip())[0] if out.strip() else {}


def _t7_cfg(root):
    p = root / ".bbtg" / "forms-readiness.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None


_t7_root = _project({"a/Fake.java": "package a; public class Fake { public void run() {} }"})
_t7_base = _ib_t7("--path", str(_t7_root), "--resident", _T7_SEL, "--no-save")
_t7_set = _ib_t7("--path", str(_t7_root), "--resident", _T7_SEL, "--no-save", "--readiness-marker", _T7_SEL + "=app ready: k=v",
                 "--readiness-timeout", _T7_SEL + "=200", "--fire-lead", _T7_SEL + "=45")
_t7_again = _ib_t7("--path", str(_t7_root), "--resident", _T7_SEL, "--no-save")
check("REQ-520b: --readiness-marker persists and appears in batch-map readiness",
      ((_t7_base[0], (_t7_json(_t7_base[1]).get("readiness") or {}).get("kind")),
       (_t7_set[0], _t7_json(_t7_set[1]).get("readiness")), _t7_cfg(_t7_root), (_t7_again[0], _t7_json(_t7_again[1]).get("readiness"))),
      ((0, "log_literal"),
       (0, {"kind": "log_marker", "value": "app ready: k=v", "source": ".bbtg/forms-readiness.json", "timeout_s": 200, "fire_lead_s": 45}),
       {"version": 1, "entries": {_T7_SEL: {"marker": "app ready: k=v", "timeout_s": 200, "fire_lead_s": 45}}},
       (0, {"kind": "log_marker", "value": "app ready: k=v", "source": ".bbtg/forms-readiness.json", "timeout_s": 200, "fire_lead_s": 45})))
_t7_cfg_before = _t7_cfg(_t7_root)
_t7_unknown = _ib_t7("--path", str(_t7_root), "--resident", _T7_SEL, "--no-save", "--readiness-marker", "a.Other#run=other marker text",
                     "--readiness-timeout", _T7_SEL + "=300")
_t7_fresh = _project({"a/Fake.java": "package a; public class Fake { public void run() {} }"})
_t7_unknown2 = _ib_t7("--path", str(_t7_fresh), "--resident", _T7_SEL, "--no-save", "--fire-lead", "nope=10")
_t7_sched_root = _project({"com/example/s/Foo.java": "package com.example.s;\nimport org.springframework.scheduling.annotation.*; import org.springframework.stereotype.Component;\n"
                                                     "@Component public class Foo { @Scheduled(cron = \"0 0 1 * * *\") public void run() { } }"})
_t7_list_bad = _ib_t7("--path", str(_t7_sched_root), "--list", "--no-save", "--readiness-marker", "nope=xxxxxxxxxx", fake=False)
_t7_list_bad_cfg = _t7_cfg(_t7_sched_root)
_t7_list_ok = _ib_t7("--path", str(_t7_sched_root), "--list", "--no-save", "--readiness-timeout", "com.example.s.Foo#run=60", fake=False)
check("REQ-520b: unknown selector → exit 2 (file rolled back: unchanged / not created; --list known name accepted)",
      ((_t7_unknown[0], "a.Other#run" in _t7_unknown[2], _t7_unknown[1], _t7_cfg(_t7_root) == _t7_cfg_before),
       (_t7_unknown2[0], _t7_cfg(_t7_fresh)),
       (_t7_list_bad[0], "nope" in _t7_list_bad[2], _t7_list_bad[1], _t7_list_bad_cfg),
       (_t7_list_ok[0], _t7_cfg(_t7_sched_root))),
      ((2, True, "", True), (2, None), (2, True, "", None),
       (0, {"version": 1, "entries": {"com.example.s.Foo#run": {"marker": None, "timeout_s": 60, "fire_lead_s": None}}})))
_t7_bad_root = _project({"a/Fake.java": "package a; public class Fake { public void run() {} }"})
(_t7_bad_root / ".bbtg").mkdir(parents=True, exist_ok=True)
(_t7_bad_root / ".bbtg" / "forms-readiness.json").write_text("{\"version\": 1, \"entries\": {\"a.Fake#run\": {\"timeout_s\": 9999}}}", encoding="utf-8")
_t7_bad_text = (_t7_bad_root / ".bbtg" / "forms-readiness.json").read_text(encoding="utf-8")
_t7_c1 = _ib_t7("--path", str(_t7_bad_root), "--resident", _T7_SEL, "--no-save")
_t7_c2 = _ib_t7("--path", str(_t7_bad_root), "--resident", _T7_SEL, "--no-save", "--readiness-timeout", _T7_SEL + "=100")
(_t7_bad_root / ".bbtg" / "forms-readiness.json").write_text("{broken", encoding="utf-8")
_t7_c3 = _ib_t7("--path", str(_t7_bad_root), "--list", "--no-save", fake=False)
check("REQ-520b: corrupt readiness file → exit 2 (readiness config error, with/without options, file untouched)",
      [(_t7_c1[0], _t7_c1[2].startswith("readiness config error:"), _t7_c1[1]),
       (_t7_c2[0], _t7_c2[2].startswith("readiness config error:"), _t7_c2[1]),
       (_t7_c3[0], _t7_c3[2].startswith("readiness config error:"), _t7_c3[1]),
       (_t7_bad_root / ".bbtg" / "forms-readiness.json").read_text(encoding="utf-8")],
      [(2, True, ""), (2, True, ""), (2, True, ""), "{broken"])
_t7_rng = [_ib_t7("--path", str(_t7_fresh), "--resident", _T7_SEL, "--no-save", *opt)[0]
           for opt in (("--readiness-timeout", _T7_SEL + "=9"), ("--readiness-timeout", _T7_SEL + "=601"), ("--fire-lead", _T7_SEL + "=4"),
                       ("--fire-lead", _T7_SEL + "=301"), ("--readiness-timeout", _T7_SEL + "=abc"), ("--readiness-marker", _T7_SEL),
                       ("--readiness-marker", "=lit"))]
check("REQ-520b: CLI range/format errors → exit 2, nothing written", (_t7_rng, _t7_cfg(_t7_fresh)), ([2] * 7, None))


# ─── 4b Task 8: 비 Boot Quartz 탐지 F3·F5 (spec §5.1·§5.2·§7.1·§8.2·§9.1, REQ-511·512·504d2·520b·c·531b·540c·542a·594a) ───
detect_quartz_plain = _load("detect_quartz_plain")
_SPRING_POM = "<dependency><artifactId>spring-context</artifactId><version>6.1.14</version></dependency><dependency><artifactId>quartz</artifactId></dependency>"
_PLAIN_POM = "<dependency><groupId>org.quartz-scheduler</groupId><artifactId>quartz</artifactId><version>2.3.2</version></dependency>"
_SQP, _JQ = _REPO / "tests" / "spring-quartz-plain", _REPO / "tests" / "java-quartz"



# fix wave G (task-8 #10): 비 Boot Quartz 탐지기 예외가 --list 전체를 깨지 않는다 (_scan_resident_safe 와 같은 경고 처리)
def _ib_qboom(*args):
    spec = importlib.util.spec_from_file_location("ib_cli_qboom", _SKILL / "cli.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    def _boom(*_a, **_k):
        raise RuntimeError("quartz detector exploded")
    mod.detect_quartz_plain.rows = _boom
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            mod.main(list(args))
            rc = 0
        except SystemExit as exc:
            rc = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
        except Exception as exc:                # noqa: BLE001 — 수정 전에는 traceback 으로 끝난다(red)
            rc = "raised %s" % type(exc).__name__
    return rc, out.getvalue(), err.getvalue()


_qbrc, _qbout, _qberr = _ib_qboom("--path", str(_copy_fx(_REPO / "tests" / "java-executor")), "--list", "--no-save")
_qbj = json.JSONDecoder().raw_decode(_qbout.lstrip())[0] if _qbrc == 0 and _qbout.strip() else {}
check("fix wave G: --list — non-Boot quartz detector exception → exit 0, other entry points kept, warning in warnings + stderr",
      (_qbrc, "com.example.jx.Main#main@1" in {e.get("name") for e in _qbj.get("entry_points", [])},
       any("quartz" in w and "quartz detector exploded" in w for w in _qbj.get("warnings", [])), "quartz detector exploded" in _qberr),
      (0, True, True, True))


def _qapp(java_files: dict, resources=None, build=_SPRING_POM) -> Path:
    root = _project(java_files, build=build)
    for rel, text in (resources or {}).items():
        p = root / "src" / "main" / "resources" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return root


def _qa(root: Path, name: str, runtime: str) -> dict:
    return detect_quartz_plain.analyze(name, root, root / "src" / "main" / "java", PARSER, runtime, (root / "pom.xml").read_text(encoding="utf-8"))


def _qrows(root: Path, runtime: str) -> dict:
    rows = detect_quartz_plain.rows(root, root / "src" / "main" / "java", PARSER, runtime, (root / "pom.xml").read_text(encoding="utf-8"))
    out = {}
    for r in rows:
        out.setdefault(r["name"], []).append(r)
    return out


def _qsub(e: dict, *keys) -> tuple:
    return tuple((e.get("quartz") or {}).get(k) for k in keys)


def _has_reason(e: dict, prefix: str) -> bool:
    return e.get("generation") == "unsupported" and any(r.startswith(prefix) for r in e.get("generation_reasons") or [])


def _ov(e: dict) -> dict:
    return {o["key"]: (o.get("role"), o.get("via"), (o.get("source") or {}).get("kind"), (o.get("source") or {}).get("file")) for o in e.get("overrides") or []}


_sq = _copy_fx(_SQP)
_sq_purge = _qa(_sq, "purgeScheduler/purge.purgeJob", "spring")
check("REQ-511a: JavaConfig SchedulerFactoryBean/JobDetailFactoryBean/CronTriggerFactoryBean → job/trigger/cron",
      (_sq_purge["kind"], _sq_purge["name"], _qsub(_sq_purge, "sched_name", "sched_name_source", "job_key", "job_class", "trigger_key", "trigger_type", "cron", "cron_property"),
       (_sq_purge.get("trigger") or {}).get("kind"), (_sq_purge.get("start_method") or {}).get("method"), _sq_purge["file_stem"], _sq_purge["pascal_name"]),
      ("quartz_job", "purgeScheduler/purge.purgeJob",
       ("purgeScheduler", "bean_name", "purge.purgeJob", "com.example.sq.PurgeJob", "purge.purgeTrigger", "cron", "0 0 3 * * ?", None),
       "quartz.ram", "execute", "purge-purge-job-purge-scheduler", "PurgePurgeJobPurgeScheduler"))

# XML 과 JavaConfig 로 같은 구성을 쓴 두 앱 — 이름을 뺀 quartz 필드·트리거·재정의가 같아야 한다
_XJ_JOB = {"com/example/x/TickJob.java": "package com.example.x;\nimport org.quartz.Job; import org.quartz.JobExecutionContext; import org.springframework.beans.factory.annotation.Autowired; import org.springframework.jdbc.core.JdbcTemplate;\n"
           "public class TickJob implements Job { @Autowired private JdbcTemplate jdbc; public void execute(JobExecutionContext c) { jdbc.update(\"INSERT INTO tick_log (at) VALUES (NOW())\"); } }"}
_XJ_DS = ("  @Bean public DataSource dataSource(@Value(\"${db.url}\") String url, @Value(\"${db.user}\") String user, @Value(\"${db.password}\") String pw) {\n"
          "    HikariDataSource d = new HikariDataSource(); d.setJdbcUrl(url); d.setUsername(user); d.setPassword(pw); return d; }\n")
_XJ_JAVA = dict(_XJ_JOB, **{
    "com/example/x/Cfg.java": "package com.example.x;\nimport javax.sql.DataSource; import com.zaxxer.hikari.HikariDataSource; import org.springframework.beans.factory.annotation.Value;\n"
    "import org.springframework.context.annotation.*; import org.springframework.scheduling.quartz.*;\n"
    "@Configuration @PropertySource(\"classpath:app.properties\") public class Cfg {\n" + _XJ_DS +
    "  @Bean public JobDetailFactoryBean tickDetail() { JobDetailFactoryBean d = new JobDetailFactoryBean(); d.setJobClass(TickJob.class); d.setGroup(\"tick\"); d.setName(\"tickJob\"); d.setDurability(true); return d; }\n"
    "  @Bean public CronTriggerFactoryBean tickTrigger(@Value(\"${tick.cron}\") String cron) { CronTriggerFactoryBean t = new CronTriggerFactoryBean(); t.setJobDetail(tickDetail().getObject()); t.setGroup(\"tick\"); t.setName(\"tickTrigger\"); t.setCronExpression(cron); return t; }\n"
    "  @Bean public SchedulerFactoryBean tickScheduler(@Value(\"${tick.cron}\") String cron) { SchedulerFactoryBean s = new SchedulerFactoryBean(); s.setSchedulerName(\"s1\"); s.setJobDetails(tickDetail().getObject()); s.setTriggers(tickTrigger(cron).getObject()); return s; }\n}",
    "com/example/x/App.java": "package com.example.x;\nimport org.springframework.context.annotation.AnnotationConfigApplicationContext;\n"
    "public class App { public static void main(String[] a) throws Exception { new AnnotationConfigApplicationContext(Cfg.class); System.out.println(\"tick scheduler context up\"); Thread.currentThread().join(); } }"})
_XJ_XML_BEANS = ('<beans xmlns="http://www.springframework.org/schema/beans">\n'
                 '  <bean id="tickDetail" class="org.springframework.scheduling.quartz.JobDetailFactoryBean"><property name="jobClass" value="com.example.x.TickJob"/>'
                 '<property name="group" value="tick"/><property name="name" value="tickJob"/><property name="durability" value="true"/></bean>\n'
                 '  <bean id="tickTrigger" class="org.springframework.scheduling.quartz.CronTriggerFactoryBean"><property name="jobDetail" ref="tickDetail"/>'
                 '<property name="group" value="tick"/><property name="name" value="tickTrigger"/><property name="cronExpression" value="${tick.cron}"/></bean>\n'
                 '  <bean id="tickScheduler" class="org.springframework.scheduling.quartz.SchedulerFactoryBean"><property name="schedulerName" value="s1"/>'
                 '<property name="jobDetails"><list><ref bean="tickDetail"/></list></property><property name="triggers"><list><ref bean="tickTrigger"/></list></property></bean>\n</beans>\n')
_XJ_XML = dict(_XJ_JOB, **{
    "com/example/x/Cfg.java": "package com.example.x;\nimport javax.sql.DataSource; import com.zaxxer.hikari.HikariDataSource; import org.springframework.beans.factory.annotation.Value;\n"
    "import org.springframework.context.annotation.*;\n@Configuration @PropertySource(\"classpath:app.properties\") @ImportResource(\"classpath:tick.xml\") public class Cfg {\n" + _XJ_DS + "}",
    "com/example/x/App.java": _XJ_JAVA["com/example/x/App.java"]})
_XJ_PROPS = {"app.properties": "db.url=jdbc:mysql://localhost:3306/x\ndb.user=u\ndb.password=p\ntick.cron=0 0 1 * * ?\n"}
_xj = _qa(_qapp(_XJ_JAVA, _XJ_PROPS), "s1/tick.tickJob", "spring")
_xx = _qa(_qapp(_XJ_XML, dict(_XJ_PROPS, **{"tick.xml": _XJ_XML_BEANS})), "s1/tick.tickJob", "spring")
_XKEYS = ("sched_name", "sched_name_source", "job_key", "job_class", "trigger_key", "trigger_type", "cron", "cron_property", "job_store_type", "table_prefix", "clustered")


def _xview(e):
    return (_qsub(e, *_XKEYS), (e.get("trigger") or {}).get("kind"), (e.get("trigger") or {}).get("paths"), _ov(e), (e.get("launch") or {}).get("runtime_main"),
            (e.get("observe") or {}).get("target"), e.get("generation"), e.get("generation_reasons"))


check("REQ-511b: XML beans → same fields as JavaConfig",
      (_xview(_xx) == _xview(_xj), _qsub(_xx, "sched_name", "job_key", "trigger_key", "cron", "cron_property"), (_xx.get("trigger") or {}).get("paths"),
       _ov(_xx).get("tick.cron")),
      (True, ("s1", "tick.tickJob", "tick.tickTrigger", "${tick.cron}", "tick.cron"), ["property"], ("schedule", "overlay_file", "property_source", "app.properties")))

# setDataSource → jdbc (JavaConfig 만 — 설정 파일 없음 → idleWaitTime 기본 30초, 창 확장)
_DSJ = dict(_XJ_JAVA, **{"com/example/x/Cfg.java": _XJ_JAVA["com/example/x/Cfg.java"].replace(
    "s.setSchedulerName(\"s1\");", "s.setSchedulerName(\"s1\"); s.setDataSource(dataSource(null, null, null));")})
_dsj = _qa(_qapp(_DSJ, _XJ_PROPS), "s1/tick.tickJob", "spring")
check("REQ-511c: setDataSource → quartz.jdbc",
      ((_dsj.get("trigger") or {}).get("kind"), (_dsj.get("trigger") or {}).get("paths"), _qsub(_dsj, "job_store_type", "config_file", "idle_wait_ms", "overlay"),
       (_dsj.get("observe") or {}).get("window_s"), (_dsj.get("readiness") or {}).get("kind"),
       sorted((_dsj.get("isolation") or {}).get("components") or {}), _ov(_dsj).get("db.url")),
      ("quartz.jdbc", ["jdbc_nudge"], ("jdbc", None, 30000, None), 60, "db_write", ["business"], ("db_url", "jvm_sysprop", "property_source", "app.properties")))
# configLocation 파일이 JobStoreTX + Quartz 관리 DataSource → jdbc, 그 파일이 config_file(overlay idleWaitTime=1000)
_CLJ = dict(_XJ_JAVA, **{"com/example/x/Cfg.java": _XJ_JAVA["com/example/x/Cfg.java"].replace(
    "s.setSchedulerName(\"s1\");", "s.setSchedulerName(\"s1\"); s.setConfigLocation(new ClassPathResource(\"quartz-x.properties\"));").replace(
    "import org.springframework.scheduling.quartz.*;", "import org.springframework.scheduling.quartz.*; import org.springframework.core.io.ClassPathResource;")})
_CL_PROPS = dict(_XJ_PROPS, **{"quartz-x.properties": "org.quartz.jobStore.class=org.quartz.impl.jdbcjobstore.JobStoreTX\norg.quartz.jobStore.dataSource=qds\n"
                                                    "org.quartz.dataSource.qds.URL=jdbc:mysql://localhost:3306/q\norg.quartz.dataSource.qds.user=qu\norg.quartz.dataSource.qds.password=qp\n"})
_clj = _qa(_qapp(_CLJ, _CL_PROPS), "s1/tick.tickJob", "spring")
check("REQ-511c: configLocation JobStoreTX → quartz.jdbc",
      ((_clj.get("trigger") or {}).get("kind"), _qsub(_clj, "job_store_type", "config_file", "idle_wait_ms", "overlay"), (_clj.get("observe") or {}).get("window_s"),
       sorted((_clj.get("isolation") or {}).get("components") or {}), _ov(_clj).get("org.quartz.dataSource.qds.URL")),
      ("quartz.jdbc", ("jdbc", "quartz-x.properties", 1000, {"file": "quartz-x.properties", "props": {"org.quartz.scheduler.idleWaitTime": "1000"}}), 30,
       ["business", "scheduler"], ("db_url", "overlay_file", "classpath_file", "quartz-x.properties")))

# SCHED_NAME 규칙: setSchedulerName → 설정 파일 instanceName → 빈 이름(메서드명) → @Bean(name=)
_SN_BEANS = "".join(
    "  @Bean public JobDetailFactoryBean d%d() { JobDetailFactoryBean d = new JobDetailFactoryBean(); d.setJobClass(TickJob.class); d.setGroup(\"g\"); d.setName(\"j%d\"); d.setDurability(true); return d; }\n" % (i, i)
    for i in range(1, 5))
_SN = dict(_XJ_JOB, **{
    "com/example/x/Cfg.java": "package com.example.x;\nimport org.springframework.context.annotation.*; import org.springframework.scheduling.quartz.*; import org.springframework.core.io.ClassPathResource;\n"
    "@Configuration public class Cfg {\n" + _SN_BEANS +
    "  @Bean public SchedulerFactoryBean first() { SchedulerFactoryBean s = new SchedulerFactoryBean(); s.setSchedulerName(\"named\"); s.setJobDetails(d1().getObject()); return s; }\n"
    "  @Bean public SchedulerFactoryBean second() { SchedulerFactoryBean s = new SchedulerFactoryBean(); s.setConfigLocation(new ClassPathResource(\"q2.properties\")); s.setJobDetails(d2().getObject()); return s; }\n"
    "  @Bean public SchedulerFactoryBean beanSched() { SchedulerFactoryBean s = new SchedulerFactoryBean(); s.setJobDetails(d3().getObject()); return s; }\n"
    "  @Bean(name = \"aliasSched\") public SchedulerFactoryBean methodName() { SchedulerFactoryBean s = new SchedulerFactoryBean(); s.setJobDetails(d4().getObject()); return s; }\n}",
    "com/example/x/App.java": _XJ_JAVA["com/example/x/App.java"]})
_snr = _qrows(_qapp(_SN, {"q2.properties": "org.quartz.scheduler.instanceName=fromFile\n"}), "spring")
check("REQ-511d: sched_name rules (schedulerName, instanceName, bean name, @Bean(name=))",
      sorted((n, r[0].get("sched_name")) for n, r in _snr.items()),
      [("aliasSched/g.j4", "aliasSched"), ("beanSched/g.j3", "beanSched"), ("fromFile/g.j2", "fromFile"), ("named/g.j1", "named")])
_sn_src = {n: (_qa(_qapp(_SN, {"q2.properties": "org.quartz.scheduler.instanceName=fromFile\n"}), n, "spring").get("quartz") or {}).get("sched_name_source")
           for n in ("named/g.j1", "fromFile/g.j2", "beanSched/g.j3", "aliasSched/g.j4")}
check("REQ-511d: sched_name_source per rule", _sn_src,
      {"named/g.j1": "scheduler_name", "fromFile/g.j2": "file", "beanSched/g.j3": "bean_name", "aliasSched/g.j4": "bean_name"})

_sa, _sb = _qa(_sq, "schedA/report.dailyReport", "spring"), _qa(_sq, "schedB/report.dailyReport", "spring")
check("REQ-511d: same JobKey in two schedulers → distinct name/file_stem/pascal_name",
      ((_sa["name"], _sa["file_stem"], _sa["pascal_name"], _qsub(_sa, "sched_name", "job_key", "job_class")),
       (_sb["name"], _sb["file_stem"], _sb["pascal_name"], _qsub(_sb, "sched_name", "job_key", "job_class")),
       _has_reason(_sa, "quartz_sched_ambiguous:") or _has_reason(_sb, "quartz_sched_ambiguous:")),
      (("schedA/report.dailyReport", "report-daily-report-sched-a", "ReportDailyReportSchedA", ("schedA", "report.dailyReport", "com.example.sq.ReportAJob")),
       ("schedB/report.dailyReport", "report-daily-report-sched-b", "ReportDailyReportSchedB", ("schedB", "report.dailyReport", "com.example.sq.ReportBJob")),
       False))

_amb = _qrows(_copy_fx(_FX_STATIC / "quartz-ambiguous"), "spring")
check("REQ-531b: same SCHED_NAME + same datasource/prefix + same key → quartz_sched_ambiguous:",
      (sorted(_amb), len(_amb.get("sharedSched/a.aJob") or []), all(_has_reason(r, "quartz_sched_ambiguous:") for r in _amb.get("sharedSched/a.aJob") or [])),
      (["sharedSched/a.aJob"], 2, True))
# 같은 SCHED_NAME 이어도 DataSource 가 다르면(RAM 하나 + JDBC 하나) 공유 JobStore 가 아니다 — 모호성 아님
_AMB2 = (_FX_STATIC / "quartz-ambiguous" / "src/main/java/com/example/st/DupConfig.java").read_text(encoding="utf-8")
_amb2_root = _copy_fx(_FX_STATIC / "quartz-ambiguous")
(_amb2_root / "src/main/java/com/example/st/DupConfig.java").write_text(_AMB2.replace(
    "factory.setSchedulerName(\"sharedSched\");\n        factory.setDataSource(dataSource);\n        factory.setTriggers(secondTrigger);",
    "factory.setSchedulerName(\"sharedSched\");\n        factory.setTriggers(secondTrigger);"), encoding="utf-8")
check("REQ-531b: RAM + JDBC with same SCHED_NAME → not the shared-JobStore rule (§8.2), but the duplicate-entry rule (fix round 1 F8)",
      sorted((any("share SCHED_NAME" in x for x in r.get("generation_reasons") or []), any("schedulers resolve to entry" in x for x in r.get("generation_reasons") or []))
             for r in _qrows(_amb2_root, "spring").get("sharedSched/a.aJob") or []),
      [(False, True), (False, True)])

_dyn = _qa(_copy_fx(_FX_STATIC / "quartz-dynamic-name"), "dynScheduler/name.nameJob", "spring")
check("REQ-511d: non-literal scheduler name → quartz_sched_ambiguous:",
      (_dyn["name"], _dyn["file_stem"], _qsub(_dyn, "sched_name"), _has_reason(_dyn, "quartz_sched_ambiguous: scheduler name not static")),
      ("dynScheduler/name.nameJob", "name-name-job-dyn-scheduler", (None,), True))

_jq = _copy_fx(_JQ)
_jq_hb = _qa(_jq, "QuartzScheduler/ram.heartbeatJob", "plain")
check("REQ-512a: StdSchedulerFactory + JobBuilder/TriggerBuilder → plain F5 entry",
      (_jq_hb["kind"], _qsub(_jq_hb, "sched_name", "sched_name_source", "job_key", "job_class", "trigger_key", "cron", "config_file", "site"),
       (_jq_hb.get("trigger") or {}).get("kind"), (_jq_hb.get("trigger") or {}).get("paths"), (_jq_hb.get("launch") or {}).get("runtime_main")),
      ("quartz_job", ("QuartzScheduler", "default_key", "ram.heartbeatJob", "com.example.jq.HeartbeatJob", "ram.heartbeatTrigger", "0 0 4 * * ?", "quartz.properties",
                      {"class": "com.example.jq.QuartzMain", "method": "main"}),
       "quartz.ram", ["agent"], {"main": "com.example.jq.QuartzMain", "style": "plain", "args_format": ""}))
check("REQ-512a: start() before scheduleJob still detected",
      (sorted(_qrows(_jq, "plain")), _qsub(_jq_hb, "registered_after_start"), (_jq_hb.get("readiness") or {}).get("kind")),
      (["QuartzScheduler/ram.heartbeatJob", "ledgerSched/jdbc.ledgerJob"], (True,), "agent_marker"))
_dflt = _qa(_copy_fx(_FX_STATIC / "quartz-default-file"), "DefaultQuartzScheduler/beat.beatJob", "plain")
check("REQ-512b: quartz.properties absent → DefaultQuartzScheduler ram",
      (_qsub(_dflt, "sched_name", "sched_name_source", "job_store_type", "config_file"), (_dflt.get("trigger") or {}).get("kind"), _ov(_dflt).get("db.url")),
      (("DefaultQuartzScheduler", "bundled_default", "ram", None), "quartz.ram", ("db_url", "jvm_sysprop", "sysprop", None)))
_jq_led = _qa(_jq, "ledgerSched/jdbc.ledgerJob", "plain")
check("REQ-504d2: quartz.properties keys → via overlay_file",
      (_ov(_jq_led), _qsub(_jq_led, "sched_name", "sched_name_source", "cron_property", "config_file", "idle_wait_ms"),
       sorted((_jq_led.get("isolation") or {}).get("components") or {})),
      ({"org.quartz.dataSource.main.URL": ("db_url", "overlay_file", "classpath_file", "quartz-jdbc.properties"),
        "org.quartz.dataSource.main.user": ("db_user", "overlay_file", "classpath_file", "quartz-jdbc.properties"),
        "org.quartz.dataSource.main.password": ("db_password", "overlay_file", "classpath_file", "quartz-jdbc.properties"),
        "ledger.cron": ("schedule", "overlay_file", "classpath_file", "quartz-jdbc.properties")},
       ("ledgerSched", "file", "ledger.cron", "quartz-jdbc.properties", 1000), ["business"]))

_sq_settle, _sq_archive = _qa(_sq, "settleScheduler/settle.settleJob", "spring"), _qa(_sq, "archiveSched/archive.archiveJob", "spring")
check("REQ-520b: F3 log_literal after context creation; JDBC → db_write; hardcoded RAM → agent_marker",
      (_sq_settle.get("readiness"), (_sq_archive.get("readiness") or {}).get("kind"), (_sq_archive.get("readiness") or {}).get("value"),
       (_sq_purge.get("readiness") or {}).get("kind"), (_sq_purge.get("readiness") or {}).get("value")),
      ({"kind": "log_literal", "value": "quartz app context started", "source": "main", "timeout_s": 120, "fire_lead_s": 30},
       "db_write", {"sched": "archiveSched", "group": "archive", "name": "archiveTrigger", "prefix": "QRTZ_"},
       "agent_marker", "BBTG_AGENT quartz sched=purgeScheduler action=fire keys=purge.purgeJob result=ok"))
# 컨텍스트 생성 앞의 출력은 준비 신호가 아니다 (재정의 크론 RAM 이라 agent 발화도 없음)
_NOSIG = dict(_XJ_JAVA, **{"com/example/x/App.java": "package com.example.x;\nimport org.springframework.context.annotation.AnnotationConfigApplicationContext;\n"
                         "public class App { public static void main(String[] a) throws Exception { System.out.println(\"starting tick application now\"); new AnnotationConfigApplicationContext(Cfg.class); Thread.currentThread().join(); } }"})
_nosig = _qa(_qapp(_NOSIG, _XJ_PROPS), "s1/tick.tickJob", "spring")
check("REQ-520c: no readiness signal → readiness_unknown:", (_nosig.get("readiness"), _has_reason(_nosig, "readiness_unknown:")), (None, True))

_HJ = dict(_XJ_JAVA, **{"com/example/x/Cfg.java": _XJ_JAVA["com/example/x/Cfg.java"].replace(
    "s.setSchedulerName(\"s1\");", "s.setSchedulerName(\"s1\"); s.setDataSource(quartzDs());").replace(
    "  @Bean public JobDetailFactoryBean tickDetail()", "  @Bean public DataSource quartzDs() { return new DriverManagerDataSource(\"jdbc:mysql://quartz-db:3306/q\"); }\n  @Bean public JobDetailFactoryBean tickDetail()").replace(
    "import org.springframework.scheduling.quartz.*;", "import org.springframework.scheduling.quartz.*; import org.springframework.jdbc.datasource.DriverManagerDataSource;")})
_hj = _qa(_qapp(_HJ, _XJ_PROPS), "s1/tick.tickJob", "spring")
check("REQ-540c: JobStore datasource hardcoded while business datasource overridable → jdbc_url_hardcoded:",
      (_has_reason(_hj, "jdbc_url_hardcoded:"), sorted((_hj.get("isolation") or {}).get("components") or {}), _ov(_hj).get("db.url")),
      (True, ["business", "scheduler"], ("db_url", "jvm_sysprop", "property_source", "app.properties")))
check("REQ-540c: same DataSource bean for JobStore and business → one component, no hardcoded reason",
      (sorted((_dsj.get("isolation") or {}).get("components") or {}), _has_reason(_dsj, "jdbc_url_hardcoded:"), (_dsj.get("isolation") or {}).get("mode")),
      (["business"], False, "db_per_test"))

_pfx = _qa(_copy_fx(_FX_STATIC / "quartz-prefix"), "prefixScheduler/prefix.prefixJob", "spring")
check("REQ-511c: tablePrefix APP_ → trigger_unavailable:", (_qsub(_pfx, "table_prefix", "job_store_type"), _has_reason(_pfx, "trigger_unavailable: non-default Quartz table prefix")),
      (("APP_", "jdbc"), True))
_clu = _qa(_copy_fx(_FX_STATIC / "quartz-clustered"), "clusterScheduler/sync.syncJob", "spring")
check("REQ-511c: clustered → trigger_unavailable:", (_qsub(_clu, "clustered"), _has_reason(_clu, "trigger_unavailable: clustered Quartz not supported")), ((True,), True))

check("REQ-531c: non-Boot Quartz cohabitant quartz carries sched_name·job_store_type·table_prefix (plan-tests peer 판정은 batch-map 만으로)",
      {c["name"]: c.get("quartz") for c in _sq_purge.get("cohabitants") or []},
      {"settleScheduler/settle.settleJob": {"sched_name": "settleScheduler", "job_key": "settle.settleJob", "job_store_type": "ram", "table_prefix": "QRTZ_"},
       "archiveSched/archive.archiveJob": {"sched_name": "archiveSched", "job_key": "archive.archiveJob", "job_store_type": "jdbc", "table_prefix": "QRTZ_"},
       "schedA/report.dailyReport": {"sched_name": "schedA", "job_key": "report.dailyReport", "job_store_type": "jdbc", "table_prefix": "QRTZ_"},
       "schedB/report.dailyReport": {"sched_name": "schedB", "job_key": "report.dailyReport", "job_store_type": "jdbc", "table_prefix": "QRTZ_"}})
_coh = {c["name"]: (c.get("controllable"), c.get("via")) for c in _sq_purge.get("cohabitants") or []}
check("REQ-542a: cohabitant quartz job with config cron → override far-future; hardcoded → agent pause",
      (_coh, _ov(_sq_purge).get("quartz.settle.cron"), "--quartz.settle.cron=0 0 0 1 1 ? 2099" in ((_sq_purge.get("trigger") or {}).get("overrides") or []),
       (_sq_purge.get("injection") or {}).get("mode"), (_sq_purge.get("agent") or {}).get("quartz"), _sq_purge.get("cohabitants_uncontrolled")),
      ({"settleScheduler/settle.settleJob": (True, "override"), "archiveSched/archive.archiveJob": (True, "agent"),
        "schedA/report.dailyReport": (True, "agent"), "schedB/report.dailyReport": (True, "agent")},
       ("cohabitant_schedule", "overlay_file", "property_source", "quartz-app.properties"), True, "agent",
       [{"sched": "purgeScheduler", "fire": ["purge.purgeJob"], "pause": []}, {"sched": "archiveSched", "fire": [], "pause": ["archive.archiveJob"]},
        {"sched": "schedA", "fire": [], "pause": ["report.dailyReport"]}, {"sched": "schedB", "fire": [], "pause": ["report.dailyReport"]}], []))
check("REQ-542a: target with config cron → schedule override + FIRE_CRON_QUARTZ, agent only pauses (readiness not agent)",
      (_ov(_sq_settle).get("quartz.settle.cron"), (_sq_settle.get("trigger") or {}).get("paths"), "--quartz.settle.cron=${FIRE_CRON_QUARTZ}" in ((_sq_settle.get("trigger") or {}).get("overrides") or []),
       (_sq_settle.get("injection") or {}).get("mode"), [g["fire"] for g in (_sq_settle.get("agent") or {}).get("quartz") or []]),
      (("schedule", "overlay_file", "property_source", "quartz-app.properties"), ["property"], True, "agent", [[], [], [], []]))

_PS_JOBS = {"com/example/p/AJob.java": "package com.example.p;\nimport org.quartz.*; import java.sql.*;\npublic class AJob implements Job { public void execute(JobExecutionContext c) throws JobExecutionException {"
            " try (Connection x = DriverManager.getConnection(System.getProperty(\"db.url\"))) { x.createStatement().executeUpdate(\"INSERT INTO a_log (at) VALUES (NOW())\"); } catch (SQLException e) { throw new JobExecutionException(e); } } }",
            "com/example/p/BJob.java": "package com.example.p;\nimport org.quartz.*; import java.sql.*;\npublic class BJob implements Job { public void execute(JobExecutionContext c) throws JobExecutionException {"
            " try (Connection x = DriverManager.getConnection(System.getProperty(\"db.url\"))) { x.createStatement().executeUpdate(\"INSERT INTO b_log (at) VALUES (NOW())\"); } catch (SQLException e) { throw new JobExecutionException(e); } } }"}


def _ps_main(a_cron: str, start_first: bool) -> str:
    sched = ("        Scheduler s = new StdSchedulerFactory().getScheduler();\n" + ("        s.start();\n" if start_first else "")
             + "        s.scheduleJob(JobBuilder.newJob(AJob.class).withIdentity(\"aJob\", \"p\").build(), TriggerBuilder.newTrigger().withIdentity(\"aT\", \"p\").withSchedule(CronScheduleBuilder.cronSchedule(\"%s\")).build());\n" % a_cron
             + "        s.scheduleJob(JobBuilder.newJob(BJob.class).withIdentity(\"bJob\", \"p\").build(), TriggerBuilder.newTrigger().withIdentity(\"bT\", \"p\").withSchedule(CronScheduleBuilder.cronSchedule(\"0 0 3 * * ?\")).build());\n"
             + ("" if start_first else "        s.start();\n"))
    return ("package com.example.p;\nimport org.quartz.*; import org.quartz.impl.StdSchedulerFactory;\npublic class Main {\n    public static void main(String[] args) throws Exception {\n"
            + sched + "        System.out.println(\"plain quartz scheduler started\");\n    }\n}")


_ps_late = _qa(_qapp(dict(_PS_JOBS, **{"com/example/p/Main.java": _ps_main("0/5 * * * * ?", True)}), build=_PLAIN_POM), "DefaultQuartzScheduler/p.bJob", "plain")
_ps_early = _qa(_qapp(dict(_PS_JOBS, **{"com/example/p/Main.java": _ps_main("0/5 * * * * ?", False)}), build=_PLAIN_POM), "DefaultQuartzScheduler/p.bJob", "plain")
check("REQ-542a: post-start cohabitant whose next fire is within readiness+window → controllable=false",
      ([(c["name"], c.get("controllable"), c.get("via")) for c in _ps_late.get("cohabitants") or []], _ps_late.get("cohabitants_uncontrolled"),
       [(c["name"], c.get("controllable"), c.get("via")) for c in _ps_early.get("cohabitants") or []], _ps_early.get("cohabitants_uncontrolled"),
       (_ps_early.get("agent") or {}).get("quartz")),
      ([("DefaultQuartzScheduler/p.aJob", False, "none")], ["DefaultQuartzScheduler/p.aJob"], [("DefaultQuartzScheduler/p.aJob", True, "agent")], [],
       [{"sched": "DefaultQuartzScheduler", "fire": ["p.bJob"], "pause": ["p.aJob"]}]))

_lov = _qa(_copy_fx(_FX_STATIC / "quartz-local-override"), "localScheduler/local.localJob", "spring")
check("REQ-521: F3 local override file → overlay_file (via_reason local_override)",
      [(o["key"], o.get("role"), o.get("via"), o.get("via_reason")) for o in _lov.get("overrides") or [] if o["key"] == "job.cron"],
      [("job.cron", "schedule", "overlay_file", "local_override")])

_rows_bq = _rows(_REPO / "tests" / "springboot-scheduled")
_rc, _bq, _e = _ib("--path", str(_REPO / "tests/springboot-scheduled"), "--quartz", "settle.nightly", "--no-save")
check("REQ-594a: Boot springboot-scheduled quartz entries unchanged",
      (sorted((n, r.get("form"), r.get("trigger_kind")) for n, r in _rows_bq.items() if r["kind"] == "quartz_job"),
       (_rc, _bq.get("form"), _bq.get("file_stem"), _bq.get("pascal_name"), "readiness" in _bq, "agent" in _bq, (_bq.get("quartz") or {}).get("job_key"))),
      (sorted((j["key"], "F4", "quartz.jdbc") for j in detect_sched._quartz_jobs(detect_sched._index(_REPO / "tests/springboot-scheduled/src/main/java", PARSER), None)),
       (0, "F4", "settle-nightly", "SettleNightly", False, False, "settle.nightly")))
_rc_s, _cli_s, _e_s = _ib("--path", str(_sq), "--quartz", "settleScheduler/settle.settleJob", "--no-save")
_rc_l, _cli_l, _e_l = _ib("--path", str(_jq), "--list", "--no-save")
check("REQ-501b·c: cli routes non-Boot quartz via forms registry (F3 single, F5 list)",
      ((_rc_s, _cli_s.get("form"), _cli_s.get("runtime"), _cli_s.get("name")),
       (_rc_l, sorted((e["name"], e.get("form"), e.get("trigger_kind"), e.get("sched_name")) for e in _cli_l.get("entry_points") or []), (_cli_l.get("kinds") or {}).get("quartz_job"))),
      ((0, "F3", "spring", "settleScheduler/settle.settleJob"),
       (0, [("QuartzScheduler/ram.heartbeatJob", "F5", "quartz.ram", "QuartzScheduler"), ("ledgerSched/jdbc.ledgerJob", "F5", "quartz.jdbc", "ledgerSched")], 2)))
_md8 = render.to_markdown(_sq_purge)
check("REQ-511a: render shows non-Boot Quartz section (sched name, readiness, agent, cohabitants)",
      all(x in _md8 for x in ("## 비 Boot Quartz", "| sched_name | purgeScheduler |", "readiness: agent_marker", "agent quartz sched=purgeScheduler fire=purge.purgeJob",
                              "settleScheduler/settle.settleJob")), True)
_mdb = render.to_markdown(detect_sched.analyze_quartz("settle.nightly", _REPO / "tests/springboot-scheduled/src/main/java", PARSER, "", _REPO / "tests/springboot-scheduled"))
check("REQ-594a: Boot quartz markdown has no non-Boot section", "## 비 Boot Quartz" in _mdb, False)
from common_lib.runtime_adapters import lint as _lint8  # noqa: E402
_T8_FILE = "skills/inspect-batch/detect_quartz_plain.py"
check("REQ-580b: detect_quartz_plain is a runtime/forms lint target and lints clean",
      (_T8_FILE in _lint8.RUNTIME_TARGETS, _T8_FILE in _lint8.FORMS_TARGETS,
       [h for h in _lint8.scan_runtime(_REPO) + _lint8.scan_forms(_REPO) if h[0] == _T8_FILE]), (True, True, []))
_rc_nf, _nf, _e_nf = _ib("--path", str(_jq), "--quartz", "nope/x.y", "--no-save")
check("REQ-511d: unknown non-Boot quartz selector → exit 1", (_rc_nf, "Quartz job not found" in _e_nf), (1, True))

# ─── 4b Task 8 fix round 1: fail-closed DB 컴포넌트·quartzProperties 우선순위·idleWait·준비 리터럴·중복 이름 (리뷰 F1~F8) ───
_F1_ROOT = _copy_fx(_JQ)
_f1_db = _F1_ROOT / "src/main/java/com/example/jq/LedgerDb.java"
_f1_src = _f1_db.read_text(encoding="utf-8")
_f1_db.write_text(_f1_src.replace('props.getProperty("org.quartz.dataSource.main.URL"),\n                props.getProperty("org.quartz.dataSource.main.user"),\n                props.getProperty("org.quartz.dataSource.main.password"));',
                                  '"jdbc:mysql://prod-db:3306/live", "live_user", "live_pw");'), encoding="utf-8")
_f1 = _qa(_F1_ROOT, "ledgerSched/jdbc.ledgerJob", "plain")
check("REQ-540c: F5 business JDBC literal while only JobStore keys overridable → jdbc_url_hardcoded: (reverse direction)",
      (_f1_db.read_text(encoding="utf-8") != _f1_src, _has_reason(_f1, "jdbc_url_hardcoded:"), (_f1.get("isolation") or {}).get("supported")), (True, True, False))
_f1b = _copy_fx(_JQ)
_f1b_hb = (_f1b / "src/main/java/com/example/jq/HeartbeatJob.java")
_f1b_hb.write_text(_f1b_hb.read_text(encoding="utf-8").replace("LedgerDb.connect()", "java.sql.DriverManager.getConnection(\"jdbc:mysql://prod-db:3306/live\")"), encoding="utf-8")
check("REQ-540c: F5 business literal even when other job code reads overridable keys → jdbc_url_hardcoded:",
      _has_reason(_qa(_f1b, "QuartzScheduler/ram.heartbeatJob", "plain"), "jdbc_url_hardcoded:"), True)

_F2_ROOT = _copy_fx(_SQP)
_f2_cfg = _F2_ROOT / "src/main/java/com/example/sq/AppConfig.java"
_f2_cfg.write_text(_f2_cfg.read_text(encoding="utf-8").replace(
    "    @Bean\n    public JdbcTemplate jdbcTemplate(DataSource dataSource) {\n        return new JdbcTemplate(dataSource);\n    }",
    "    @Bean\n    public DataSource liveDs() {\n        HikariDataSource live = new HikariDataSource();\n        live.setJdbcUrl(\"jdbc:mysql://prod-db:3306/live\");\n        return live;\n    }\n\n"
    "    @Bean\n    public JdbcTemplate jdbcTemplate(DataSource liveDs) {\n        return new JdbcTemplate(liveDs);\n    }"), encoding="utf-8")
_f2 = _qa(_F2_ROOT, "schedA/report.dailyReport", "spring")
check("REQ-540c: F3 extra hardcoded DataSource bean in context (wired to JdbcTemplate) → jdbc_url_hardcoded:",
      ("liveDs" in _f2_cfg.read_text(encoding="utf-8"), _has_reason(_f2, "jdbc_url_hardcoded:"), sorted(((_f2.get("isolation") or {}).get("components") or {}))),
      (True, True, ["business", "ds:liveDs"]))
_PRI_DS = ("  @Bean @Primary public DataSource appDs(@Value(\"${app.db.url}\") String url) { HikariDataSource d = new HikariDataSource(); d.setJdbcUrl(url); return d; }\n"
           "  @Bean public DataSource auditDs(@Value(\"${audit.db.url}\") String url) { HikariDataSource d = new HikariDataSource(); d.setJdbcUrl(url); return d; }\n")
_PRI = dict(_XJ_JAVA, **{"com/example/x/Cfg.java": _XJ_JAVA["com/example/x/Cfg.java"].replace(_XJ_DS, _PRI_DS)})
_pri = _qa(_qapp(_PRI, {"app.properties": "app.db.url=jdbc:mysql://localhost:3306/a\naudit.db.url=jdbc:mysql://localhost:3306/b\ntick.cron=0 0 1 * * ?\n"}), "s1/tick.tickJob", "spring")
check("REQ-540c: @Primary business DataSource among overridable beans; others are components too",
      ((_pri.get("isolation") or {}).get("components"), _pri.get("generation_reasons")),
      ({"business": {"url_key": "app.db.url", "via": "jvm_sysprop", "bean": "appDs"}, "ds:auditDs": {"url_key": "audit.db.url", "via": "jvm_sysprop", "bean": "auditDs"}}, []))

_F3_ROOT = _copy_fx(_SQP)
(_F3_ROOT / "src/main/resources/quartz-archive.properties").write_text(
    "org.quartz.jobStore.class=org.quartz.impl.jdbcjobstore.JobStoreTX\norg.quartz.jobStore.dataSource=qds\norg.quartz.jobStore.tablePrefix=QRTZ_\n"
    "org.quartz.dataSource.qds.URL=jdbc:mysql://localhost:3306/q\norg.quartz.dataSource.qds.user=qu\norg.quartz.dataSource.qds.password=qp\n", encoding="utf-8")
_f3_xml = _F3_ROOT / "src/main/resources/quartz-archive.xml"
_f3_xml.write_text(_f3_xml.read_text(encoding="utf-8").replace('        <property name="dataSource" ref="dataSource"/>\n',
    '        <property name="quartzProperties"><props><prop key="org.quartz.dataSource.qds.URL">jdbc:mysql://prod-db:3306/live</prop></props></property>\n'), encoding="utf-8")
_f3 = _qa(_F3_ROOT, "archiveSched/archive.archiveJob", "spring")
check("REQ-540c: configLocation key overridden by quartzProperties literal → not overlay-overridable → jdbc_url_hardcoded:",
      ("prod-db" in _f3_xml.read_text(encoding="utf-8"), _has_reason(_f3, "jdbc_url_hardcoded: scheduler"), "org.quartz.dataSource.qds.URL" in _ov(_f3)), (True, True, False))
_QPJ = dict(_XJ_JAVA, **{"com/example/x/Cfg.java": _XJ_JAVA["com/example/x/Cfg.java"].replace(
    "s.setSchedulerName(\"s1\");", "s.setSchedulerName(\"s1\"); java.util.Properties qp = new java.util.Properties(); qp.setProperty(\"org.quartz.jobStore.class\", \"org.quartz.impl.jdbcjobstore.JobStoreTX\");"
    " qp.setProperty(\"org.quartz.jobStore.dataSource\", \"q\"); qp.setProperty(\"org.quartz.dataSource.q.URL\", \"jdbc:mysql://quartz-db:3306/q\");"
    " qp.setProperty(\"org.quartz.scheduler.idleWaitTime\", \"45000\"); s.setQuartzProperties(qp);")})
_qpj = _qa(_qapp(_QPJ, _XJ_PROPS), "s1/tick.tickJob", "spring")
check("REQ-540c: quartzProperties literal JobStore URL → jdbc_url_hardcoded: (scheduler); idleWait literal 45s → window 75s, no overlay",
      (_has_reason(_qpj, "jdbc_url_hardcoded: scheduler"), _qsub(_qpj, "idle_wait_ms", "overlay"), (_qpj.get("observe") or {}).get("window_s")), (True, (45000, None), 75))

_PFB = dict(_XJ_JAVA, **{"com/example/x/Cfg.java": _XJ_JAVA["com/example/x/Cfg.java"].replace(
    "s.setSchedulerName(\"s1\");", "s.setSchedulerName(\"s1\"); s.setDataSource(dataSource(null, null, null)); s.setQuartzProperties(quartzProps().getObject());").replace(
    "  @Bean public JobDetailFactoryBean tickDetail()",
    "  @Bean public PropertiesFactoryBean quartzProps() { PropertiesFactoryBean f = new PropertiesFactoryBean(); f.setLocation(new ClassPathResource(\"qz.properties\"));"
    " java.util.Properties p = new java.util.Properties(); p.setProperty(\"org.quartz.scheduler.idleWaitTime\", \"45000\"); f.setProperties(p); return f; }\n  @Bean public JobDetailFactoryBean tickDetail()").replace(
    "import org.springframework.scheduling.quartz.*;", "import org.springframework.scheduling.quartz.*; import org.springframework.core.io.ClassPathResource; import org.springframework.beans.factory.config.PropertiesFactoryBean;")})
_pfb_props = dict(_XJ_PROPS, **{"qz.properties": "org.quartz.scheduler.idleWaitTime=2000\n"})
_pfb = _qa(_qapp(_PFB, _pfb_props), "s1/tick.tickJob", "spring")
_pfb_lo = _qa(_qapp(dict(_PFB, **{"com/example/x/Cfg.java": _PFB["com/example/x/Cfg.java"].replace("f.setProperties(p);", "f.setProperties(p); f.setLocalOverride(true);")}), _pfb_props), "s1/tick.tickJob", "spring")
check("REQ-511c: PropertiesFactoryBean file wins over local props unless localOverride (idleWait from the effective source)",
      (_qsub(_pfb, "idle_wait_ms", "overlay"), (_pfb.get("observe") or {}).get("window_s"), _qsub(_pfb_lo, "idle_wait_ms", "overlay"), (_pfb_lo.get("observe") or {}).get("window_s")),
      ((1000, {"file": "qz.properties", "props": {"org.quartz.scheduler.idleWaitTime": "1000"}}), 30, (45000, None), 75))

_RL = dict(_XJ_JAVA, **{"com/example/x/App.java": "package com.example.x;\nimport org.springframework.context.annotation.AnnotationConfigApplicationContext;\n"
                      "public class App { public static void main(String[] a) throws Exception { AnnotationConfigApplicationContext ctx = new AnnotationConfigApplicationContext();"
                      " ctx.register(Cfg.class); System.out.println(\"config classes registered\"); ctx.refresh(); System.out.println(\"context fully refreshed now\"); Thread.currentThread().join(); } }"})
_RL2 = dict(_XJ_JAVA, **{"com/example/x/App.java": "package com.example.x;\nimport org.springframework.context.annotation.AnnotationConfigApplicationContext;\n"
                       "public class App { public static void main(String[] a) throws Exception { Thread t = new Thread(() -> {}); t.start(); System.out.println(\"helper thread launched\");"
                       " new AnnotationConfigApplicationContext(Cfg.class); System.out.println(\"tick scheduler context up\"); Thread.currentThread().join(); } }"})
check("REQ-520b: F3 log_literal is the first literal after the last context creation/refresh/start (not before refresh)",
      [(_qa(_qapp(x, _XJ_PROPS), "s1/tick.tickJob", "spring").get("readiness") or {}).get("value") for x in (_RL, _RL2)],
      ["context fully refreshed now", "tick scheduler context up"])

_f1c = _copy_fx(_JQ)
_f1c_job = _f1c / "src/main/java/com/example/jq/LedgerJob.java"
_f1c_job.write_text(_f1c_job.read_text(encoding="utf-8").replace("try (Connection errorConnection = LedgerDb.connect();",
                    "try (Connection errorConnection = java.sql.DriverManager.getConnection(\"jdbc:mysql://prod-db:3306/live\");"), encoding="utf-8")
_f1c_e = _qa(_f1c, "ledgerSched/jdbc.ledgerJob", "plain")
check("REQ-540c: F5 job reads overridable DB keys but also opens a JDBC literal → jdbc_url_hardcoded:",
      ("prod-db" in _f1c_job.read_text(encoding="utf-8"), "org.quartz.dataSource.main.URL" in _ov(_f1c_e), _has_reason(_f1c_e, "jdbc_url_hardcoded: business code opens")), (True, True, True))
_PFBP = dict(_PFB, **{"com/example/x/Cfg.java": _PFB["com/example/x/Cfg.java"].replace(
    "p.setProperty(\"org.quartz.scheduler.idleWaitTime\", \"45000\");", "p.setProperty(\"org.quartz.jobStore.tablePrefix\", \"APP_\");")})
_pfbp_props = dict(_XJ_PROPS, **{"qz.properties": "org.quartz.jobStore.tablePrefix=QRTZ_\n"})
check("REQ-511c: PropertiesFactoryBean precedence — file tablePrefix wins unless localOverride",
      [_qsub(_qa(_qapp(x, _pfbp_props), "s1/tick.tickJob", "spring"), "table_prefix")[0]
       for x in (_PFBP, dict(_PFBP, **{"com/example/x/Cfg.java": _PFBP["com/example/x/Cfg.java"].replace("f.setProperties(p);", "f.setProperties(p); f.setLocalOverride(true);")}))],
      ["QRTZ_", "APP_"])
_SPC_MAIN = ("package com.example.p;\nimport org.quartz.*; import org.quartz.impl.StdSchedulerFactory;\npublic class Main {\n    public static void main(String[] args) throws Exception {\n"
             "        Scheduler s = new StdSchedulerFactory().getScheduler();\n"
             "        s.scheduleJob(JobBuilder.newJob(AJob.class).withIdentity(\"aJob\", \"p\").build(), TriggerBuilder.newTrigger().withIdentity(\"aT\", \"p\").withSchedule(CronScheduleBuilder.cronSchedule(System.getProperty(\"a.cron\", \"0 0 3 * * ?\"))).build());\n"
             "        s.scheduleJob(JobBuilder.newJob(BJob.class).withIdentity(\"bJob\", \"p\").build(), TriggerBuilder.newTrigger().withIdentity(\"bT\", \"p\").withSchedule(CronScheduleBuilder.cronSchedule(\"0 0 4 * * ?\")).build());\n"
             "        s.start();\n        System.out.println(\"plain quartz scheduler started\");\n    }\n}")
_spc_root = _qapp(dict(_PS_JOBS, **{"com/example/p/Main.java": _SPC_MAIN}), build=_PLAIN_POM)
_spc_a, _spc_b = _qa(_spc_root, "DefaultQuartzScheduler/p.aJob", "plain"), _qa(_spc_root, "DefaultQuartzScheduler/p.bJob", "plain")
check("REQ-521: cron override from system property only → trigger_unavailable: (target) / agent pause (cohabitant) — cron cannot travel via -D",
      (_qsub(_spc_a, "cron_property"), _has_reason(_spc_a, "trigger_unavailable: cron override needs a classpath properties source"), "a.cron" in _ov(_spc_a),
       [(c["name"], c.get("via")) for c in _spc_b.get("cohabitants") or []], "a.cron" in _ov(_spc_b)),
      (("a.cron",), True, False, [("DefaultQuartzScheduler/p.aJob", "agent")], False))
_DUP = dict(_XJ_JOB, **{
    "com/example/x/Cfg.java": "package com.example.x;\nimport org.springframework.context.annotation.*; import org.springframework.scheduling.quartz.*;\n@Configuration public class Cfg {\n"
    "  @Bean public JobDetailFactoryBean d1() { JobDetailFactoryBean d = new JobDetailFactoryBean(); d.setJobClass(TickJob.class); d.setGroup(\"g\"); d.setName(\"j\"); d.setDurability(true); return d; }\n"
    "  @Bean public JobDetailFactoryBean d2() { JobDetailFactoryBean d = new JobDetailFactoryBean(); d.setJobClass(TickJob.class); d.setGroup(\"g\"); d.setName(\"j\"); d.setDurability(true); return d; }\n"
    "  @Bean public SchedulerFactoryBean one() { SchedulerFactoryBean s = new SchedulerFactoryBean(); s.setSchedulerName(\"same\"); s.setJobDetails(d1().getObject()); return s; }\n"
    "  @Bean public SchedulerFactoryBean two() { SchedulerFactoryBean s = new SchedulerFactoryBean(); s.setSchedulerName(\"same\"); s.setJobDetails(d2().getObject()); return s; }\n}",
    "com/example/x/App.java": _XJ_JAVA["com/example/x/App.java"]})
_dup = _qrows(_qapp(_DUP), "spring")
check("REQ-511d: duplicate (SCHED_NAME, JobKey) across RAM schedulers → quartz_sched_ambiguous: on every row",
      (sorted(_dup), [_has_reason(r, "quartz_sched_ambiguous:") for r in _dup.get("same/g.j") or []]), (["same/g.j"], [True, True]))



# ─── 4b Task 9: Timer·Executor·TaskScheduler 탐지 F7·F8 (spec §5.3·§6.3·§7.1·§9.1, REQ-514·515·541b·542·505a·594a) ───
detect_executor = _load("detect_executor")
_SBX, _JX, _MIXF = _REPO / "tests" / "springboot-executor", _REPO / "tests" / "java-executor", _REPO / "tests" / "forms-mixed"
_PLAIN_JX_POM = "<project><dependencies><dependency><groupId>com.mysql</groupId><artifactId>mysql-connector-j</artifactId></dependency></dependencies></project>"


def _xa(root: Path, name: str, runtime: str) -> dict:
    return detect_executor.analyze(name, root, root / "src" / "main" / "java", PARSER, runtime, (root / "pom.xml").read_text(encoding="utf-8"), root)


def _xrows(root: Path, runtime: str) -> dict:
    return {r["name"]: r for r in detect_executor.rows(root, root / "src" / "main" / "java", PARSER, runtime, (root / "pom.xml").read_text(encoding="utf-8"))}


def _xt(e: dict, *keys) -> tuple:
    t = e.get("task") or {}
    return tuple(t.get(k) for k in keys)


def _xsite(e: dict) -> tuple:
    s = (e.get("task") or {}).get("site") or {}
    return s.get("class"), s.get("method"), s.get("line"), s.get("ordinal")


def _xov(e: dict, role: str = "schedule") -> dict:
    return {o["key"]: o.get("via") for o in e.get("overrides") or [] if o.get("role") == role}


def _xtable(e: dict):
    return ((e.get("observe") or {}).get("target") or {}).get("table")


_X_STPE = {"com/example/x/Main.java": """package com.example.x;

import java.sql.DriverManager;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

public class Main {
    public static void main(String[] args) throws Exception {
        ScheduledExecutorService pool = Executors.newScheduledThreadPool(2);
        pool.schedule(Main::once, 5, TimeUnit.SECONDS);
        pool.scheduleAtFixedRate(Main::rate, 2, 3, TimeUnit.MINUTES);
        pool.scheduleWithFixedDelay(() -> {
            write("INSERT INTO lam_log (at) VALUES (NOW(3))");
        }, 100L, 200L, TimeUnit.MILLISECONDS);
        pool
            .schedule(Main::once,
                7, TimeUnit.SECONDS);
        System.out.println("stpe sample app started");
    }

    static void once() { write("INSERT INTO once_log (at) VALUES (NOW(3))"); }

    static void rate() { write("INSERT INTO rate_log (at) VALUES (NOW(3))"); }

    static void write(String sql) {
        try (java.sql.Connection c = DriverManager.getConnection(System.getProperty("db.url", "jdbc:mysql://localhost:3306/x"))) {
            c.createStatement().executeUpdate(sql);
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }
}
"""}
_xp = _project(_X_STPE, build=_PLAIN_JX_POM)
_x1, _x2, _x3, _x4 = (_xa(_xp, "com.example.x.Main#main@%d" % k, "plain") for k in (1, 2, 3, 4))
check("REQ-514a: STPE schedule*/fixed-rate/fixed-delay → site, delay, period, unit",
      [(_xsite(e)[2:], _xt(e, "api", "mode", "initial_delay", "period", "unit"), (e.get("trigger") or {}).get("kind")) for e in (_x1, _x2, _x3)],
      [((11, 1), ("executor", "one_shot", {"literal_ms": 5000, "format": "ms"}, None, "SECONDS"), "executor.hardcoded"),
       ((12, 2), ("executor", "fixed_rate", {"literal_ms": 120000, "format": "ms"}, {"literal_ms": 180000, "format": "ms"}, "MINUTES"), "executor.hardcoded"),
       ((13, 3), ("executor", "fixed_delay", {"literal_ms": 100, "format": "ms"}, {"literal_ms": 200, "format": "ms"}, "MILLISECONDS"), "executor.hardcoded")])
check("REQ-515a: chained call site line = method token line", (_xsite(_x4)[2], _xsite(_x4)[3], _xt(_x4, "initial_delay")[0]), (17, 4, {"literal_ms": 7000, "format": "ms"}))
check("REQ-514e: effects from lambda, method ref and TimerTask subclass (synthetic lambda block + method ref)",
      [_xtable(e) for e in (_x1, _x2, _x3)] + [_xt(_x3, "runnable")[0], _xt(_x2, "runnable")[0]],
      ["once_log", "rate_log", "lam_log", None, {"class": "com.example.x.Main", "method": "rate"}])
check("REQ-515a: 4 sites in one method → distinct file_stem/pascal_name with @k",
      sorted((e["file_stem"], e["pascal_name"]) for e in (_x1, _x2, _x3, _x4)),
      [("main-main-1", "MainMain1"), ("main-main-2", "MainMain2"), ("main-main-3", "MainMain3"), ("main-main-4", "MainMain4")])

_X_TIMER = {"com/example/x/Main.java": """package com.example.x;

import java.sql.DriverManager;
import java.util.Date;
import java.util.Timer;
import java.util.TimerTask;

public class Main {
    public static void main(String[] args) throws Exception {
        Timer timer = new Timer("t");
        timer.schedule(new Job(), 1000L);
        timer.schedule(new Job(), new Date(), 5000L);
        timer.scheduleAtFixedRate(new Job(), 2000L, Long.getLong("job.period.ms", 3000L));
        System.out.println("timer sample app started");
    }

    static class Job extends TimerTask {
        @Override
        public void run() {
            try (java.sql.Connection c = DriverManager.getConnection(System.getProperty("db.url"))) {
                c.createStatement().executeUpdate("INSERT INTO job_log (at) VALUES (NOW(3))");
            } catch (Exception e) {
                throw new IllegalStateException(e);
            }
        }
    }
}
"""}
_tp = _project(_X_TIMER, build=_PLAIN_JX_POM)
_t1, _t2, _t3 = (_xa(_tp, "com.example.x.Main#main@%d" % k, "plain") for k in (1, 2, 3))
check("REQ-514b: Timer schedule/scheduleAtFixedRate (long and Date forms)",
      [(_xt(e, "api", "mode", "initial_delay"), (e.get("trigger") or {}).get("kind")) for e in (_t1, _t2, _t3)]
      + [(_xt(_t3, "period")[0] or {}).get("key"), _xtable(_t1), _xt(_t1, "runnable")[0]],
      [(("timer", "one_shot", {"literal_ms": 1000, "format": "ms"}), "timer.hardcoded"),
       (("timer", "fixed_delay", {"date": "new Date()"}), "timer.hardcoded"),
       (("timer", "fixed_rate", {"literal_ms": 2000, "format": "ms"}), "timer.hardcoded"),
       "job.period.ms", "job_log", {"class": "com.example.x.Main$Job", "method": "run"}])

# final review #6: 한 소스 줄에 등록 호출 둘 — agent 는 (class, method, line) 으로만 사이트를 가린다 → 두 사이트 모두 trigger_unavailable:
_X_SAMELINE = {"com/example/x/Main.java": """package com.example.x;

import java.sql.DriverManager;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

public class Main {
    public static void main(String[] args) throws Exception {
        ScheduledExecutorService a = Executors.newScheduledThreadPool(1);
        ScheduledExecutorService b = Executors.newScheduledThreadPool(1);
        a.schedule(Main::once, 5, TimeUnit.SECONDS); b.schedule(Main::twice, 6, TimeUnit.SECONDS);
        a.schedule(Main::alone, 7, TimeUnit.SECONDS);
    }

    static void once() { write("INSERT INTO once_log (at) VALUES (NOW(3))"); }

    static void twice() { write("INSERT INTO twice_log (at) VALUES (NOW(3))"); }

    static void alone() { write("INSERT INTO alone_log (at) VALUES (NOW(3))"); }

    static void write(String sql) {
        try (java.sql.Connection c = DriverManager.getConnection(System.getProperty("db.url", "jdbc:mysql://localhost:3306/x"))) {
            c.createStatement().executeUpdate(sql);
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }
}
"""}
_slp = _project(_X_SAMELINE, build=_PLAIN_JX_POM)
_sl = [_xa(_slp, "com.example.x.Main#main@%d" % k, "plain") for k in (1, 2, 3)]
_SL_REASON = "trigger_unavailable: multiple registrations on one source line (Main.main:12) — the agent identifies sites by (class, method, line)"
check("REQ-515a(final #6): two registrations on one source line → both sites trigger_unavailable:, the site on its own line unaffected",
      [(_xsite(e)[2], e.get("generation"), _SL_REASON in (e.get("generation_reasons") or [])) for e in _sl],
      [(12, "unsupported", True), (12, "unsupported", True), (13, _sl[2].get("generation"), False)])
check("REQ-515a(final #6): the site on its own line keeps its generation (not unsupported by the same-line rule)", _sl[2].get("generation") != "unsupported", True)

_sbx = _copy_fx(_SBX)
_sb = {k: _xa(_sbx, "com.example.exec.%s" % k, "boot") for k in ("PollService#start@1", "AuditTimer#init@1", "ReportScheduler#register@1",
                                                                   "MetricsConfig#configureTasks@1", "TickConfig#configureTasks@1")}
_rep, _met, _tick = _sb["ReportScheduler#register@1"], _sb["MetricsConfig#configureTasks@1"], _sb["TickConfig#configureTasks@1"]
check("REQ-514c: TaskScheduler.schedule(CronTrigger) and SchedulingConfigurer externalized; configurer hardcoded → trigger_unavailable:",
      ((_rep["trigger"]["kind"], _xt(_rep, "mode", "cron"), _xsite(_rep)[2], [s["action"] for s in (_rep.get("agent") or {}).get("sites", []) if s["role"] == "target"]),
       (_met["trigger"]["kind"], _xt(_met, "mode")[0], _xsite(_met)[2], [s for s in (_met.get("agent") or {}).get("sites", []) if s["role"] == "target"]),
       (_tick["generation"], any(r.startswith("trigger_unavailable:") for r in _tick["generation_reasons"]), _xsite(_tick)[2])),
      (("task_scheduler.hardcoded", ("cron", {"literal": "0 0 2 * * *"}), 20, ["fire"]),
       ("configurer.externalized", "fixed_rate", 22, []),
       ("unsupported", True, 20)))
_poll = _sb["PollService#start@1"]
check("REQ-514d: @Value and Environment.getProperty sources → cli_arg",
      (_xov(_poll), _xov(_met), (_xt(_met, "period")[0] or {}).get("default_ms"), _poll["trigger"]["overrides"][0], _poll["trigger"]["period_override"]),
      ({"app.poll.initial-ms": "cli_arg", "app.poll.period-ms": "cli_arg"}, {"metrics.rate-ms": "cli_arg"}, 600000, "--app.poll.initial-ms=0",
       "--app.poll.period-ms=${PERIOD_MS}"))
_aud = _sb["AuditTimer#init@1"]
check("REQ-514e: effects from lambda, method ref and TimerTask subclass (Boot anonymous TimerTask, this::poll)",
      (_xtable(_aud), _xt(_aud, "runnable")[0], _xtable(_poll), _xt(_poll, "runnable")[0], _poll["effects"]["url_properties"], _poll["external_isolation"]["mode"]),
      ("audit_log", None, "poll_log", {"class": "com.example.exec.PollService", "method": "poll"}, ["partner.base-url"], "url_prefix"))
check("REQ-542a: F7 cohabitants in Boot — hardcoded Timer/TaskScheduler → agent suppress, hardcoded configurer → uncontrolled",
      ({c["name"].split(".")[-1]: c["via"] for c in _poll["cohabitants"] if c.get("form") == "F7"}, _poll["injection"]["mode"], _poll["cohabitants_uncontrolled"]),
      ({"AuditTimer#init@1": "agent", "ReportScheduler#register@1": "agent", "MetricsConfig#configureTasks@1": "none", "TickConfig#configureTasks@1": "none"}, "agent",
       ["com.example.exec.MetricsConfig#configureTasks@1", "com.example.exec.TickConfig#configureTasks@1"]))

_jx = _copy_fx(_JX)
_jr = _xrows(_jx, "plain")
_jnames = ["com.example.jx.Main#main@%d" % k for k in range(1, 8)] + ["com.example.jx.IgnoreMain#main@1"]
check("REQ-515a: plain main registrations (7 sites) → distinct name/file_stem/pascal_name",
      (sorted(_jr) == sorted(_jnames), len({_jr[n]["file_stem"] for n in _jnames}), [_jr[n]["site_line"] for n in _jnames]),
      (True, 8, [27, 30, 38, 39, 41, 43, 44, 17]))
check("REQ-515a: chained call site line = method token line (java-executor @3 `.scheduleAtFixedRate(` on the 2nd line)", _jr[_jnames[2]]["task"]["site"]["line"], 38)
_j = {k: _xa(_jx, _jnames[k - 1], "plain") for k in range(1, 8)}
check("REQ-515b: getProperty/getenv/Properties sources → jvm_sysprop/env/overlay_file",
      (_xov(_j[1]), _xov(_j[2]), _xov(_j[3]), {(o.get("source") or {}).get("file") for o in _j[3]["overrides"] if o["role"] == "schedule"},
       [_j[k]["trigger"]["kind"] for k in (1, 2, 3)], (_j[2]["external_isolation"]["mode"], _xov(_j[2], "base_url"))),
      ({"tick.initial.ms": "jvm_sysprop", "tick.period.ms": "jvm_sysprop"}, {"SYNC_INITIAL_MS": "env", "SYNC_PERIOD_MS": "env"},
       {"export.initial.ms": "overlay_file", "export.period.ms": "overlay_file"}, {"app.properties"}, ["executor.externalized"] * 3, ("url_prefix", {"PARTNER_URL": "env"})))
check("REQ-514e: effects from lambda, method ref and TimerTask subclass (local Runnable var → method ref, TimerTask subclass in another file)",
      [_xtable(_j[k]) for k in (4, 5, 6, 7)] + [_xt(_j[5], "runnable")[0], _xt(_j[4], "runnable")[0]],
      ["cleanup_log", "fail_attempt", "pair_attempt", "timer_b_log", {"class": "com.example.jx.Main", "method": "runFailTask"},
       {"class": "com.example.jx.CleanupTask", "method": "run"}])
# fix wave F (sec-envdeny F1): 재정의 via 를 직접 계산하던 detect_executor 세 경로(스케줄 키 _via·사업 DB 키·base URL)도 금지 키 env 를 None 으로 —
# 금지 키가 batch-map 에 via=env 로 실려 테스트 실행 시점(Java IAE)에서야 실패하지 않고 inspect 단계에서 표면화된다
from common_lib import config_sources as config_sources_ib  # noqa: E402
_jxd = _copy_fx(_JX)
_jmain = _jxd / "src/main/java/com/example/jx/Main.java"
_jmain.write_text(_jmain.read_text(encoding="utf-8").replace('"SYNC_INITIAL_MS"', '"DOCKER_SYNC_INITIAL_MS"').replace('"PARTNER_URL"', '"DOCKER_PARTNER_URL"')
                  .replace('System.getProperty("db.url", "jdbc:mysql://localhost:3306/app")', 'System.getenv("DOCKER_DB_URL")'), encoding="utf-8")
_jd2 = _xa(_jxd, "com.example.jx.Main#main@2", "plain")
check("SEC (fix wave F1): detect_executor schedule/db/base-url env vias of denied keys → None (+ config_source_dynamic:), allowed key keeps env",
      (_xov(_jd2), _xov(_jd2, "db_url"), _xov(_jd2, "base_url"),
       sorted({r.split(":")[0] for r in _jd2.get("generation_reasons") or [] if "DOCKER_" in r})),
      ({"SYNC_PERIOD_MS": "env"}, {"DOCKER_DB_URL": None}, {"DOCKER_PARTNER_URL": None}, ["config_source_dynamic"]))   # 금지 스케줄 키는 재정의 불가 → overrides 에 없음(하드코딩 취급)
_qd_app = _copy_fx(_JX)
(_qd_app / "src/main/java/com/example/jx/Q.java").write_text('package com.example.jx;\npublic class Q {\n  String u = System.getenv("DOCKER_DB_URL");\n'
                                                            '  String s = System.getenv("LEDGER_DB_URL");\n}\n', encoding="utf-8")
_qidx = config_sources_ib.scan(__import__("common_lib.runtime_adapters.base", fromlist=["scan_project"]).scan_project(_qd_app))
_qns = __import__("types").SimpleNamespace(index=_qidx, adapter=__import__("common_lib.runtime_adapters.plain", fromlist=["x"]).PlainJava17Adapter(), local_files=set())
check("SEC (fix wave F1): detect_quartz_plain._override env via of a denied key → None, allowed key keeps env",
      [(detect_quartz_plain._override(_qns, k, "db_url", config_sources_ib.all_origins(_qidx), {}) or {}).get("via") for k in ("DOCKER_DB_URL", "LEDGER_DB_URL")],
      [None, "env"])
check("REQ-541b: hardcoded http URL with port 8080 → lock + lock_key; https → external_url_hardcoded:",
      ((_j[4]["external_isolation"]["mode"], _j[4].get("external_hosts"), _j[4].get("lock_key"), _j[4]["generation"]),
       _has_reason(_xa(_copy_fx(_FX_STATIC / "executor-https-hardcoded"), "com.example.st.Main#main@1", "plain"), "external_url_hardcoded:")),
      (("lock", ["http://legacy-partner:8080"], "bbtg.wiremock.host:legacy-partner:8080", "supported"), True))
check("REQ-520b: F8 readiness — agent fire target → agent_marker, externalized target → log_literal; runtime_main = site main",
      ([(_j[k].get("readiness") or {}).get("kind") for k in (1, 4)], (_j[1].get("readiness") or {}).get("value"), _j[1]["launch"]["runtime_main"]["main"],
       _j[1]["injection"]["mode"], {c["name"].rsplit("@", 1)[1]: c["via"] for c in _j[1]["cohabitants"]}),
      (["log_literal", "agent_marker"], "executor app started", "com.example.jx.Main", "agent",
       {"2": "override", "3": "override", "4": "agent", "5": "agent", "6": "agent", "7": "agent"}))
check("REQ-521a: F8 cohabitant delay overrides use a far value in the source unit (ms → 2^31-1)",
      [a for a in _j[4]["trigger"]["overrides"] if a.startswith("--tick.initial.ms=")], ["--tick.initial.ms=2147483647"])
_ig = _xa(_jx, "com.example.jx.IgnoreMain#main@1", "plain")
check("REQ-515a: cohabitants are limited to the same main (IgnoreMain JVM has none)", (_ig["cohabitants"], _ig["injection"]["mode"], _ig["launch"]["runtime_main"]["main"]),
      ([], "none", "com.example.jx.IgnoreMain"))

_X_BOOT_URL = {"com/example/b/App.java": """package com.example.b;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
@SpringBootApplication
public class App { public static void main(String[] a) { SpringApplication.run(App.class, a); } }
""", "com/example/b/Pusher.java": """package com.example.b;

import jakarta.annotation.PostConstruct;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;
import org.springframework.stereotype.Component;

@Component
public class Pusher {
    private final ScheduledExecutorService pool = Executors.newSingleThreadScheduledExecutor();

    @PostConstruct
    public void start() {
        pool.scheduleAtFixedRate(this::push, 600, 600, TimeUnit.SECONDS);
    }

    public void push() {
        try {
            HttpClient.newHttpClient().send(HttpRequest.newBuilder(URI.create("http://legacy-partner:8080/push")).build(), HttpResponse.BodyHandlers.discarding());
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }

    public void notRegistered() {
        pool.schedule(this::push, 1, TimeUnit.SECONDS);
    }
}
"""}
_bp = _project(_X_BOOT_URL)
_bpr = _xrows(_bp, "boot")
check("REQ-541b: Boot F7 hardcoded URL → external_url_hardcoded:",
      (sorted(_bpr), _has_reason(_xa(_bp, "com.example.b.Pusher#start@1", "boot"), "external_url_hardcoded:")),
      (["com.example.b.Pusher#start@1"], True))
check("REQ-514a: registration outside an allowed location (non-init method) makes no entry", "com.example.b.Pusher#notRegistered@1" in _bpr, False)
_rc_sp, _sp, _e_sp = _ib("--path", str(_copy_fx(_FX_STATIC / "executor-spring-runtime")), "--list", "--no-save")
_sprow = next((e for e in _sp.get("entry_points") or [] if e.get("kind") == "executor_task"), {})
check("REQ-505a: executor_task in spring runtime → form_unknown:",
      (_rc_sp, _sprow.get("name"), _sprow.get("form"), _sprow.get("generation_reasons")),
      (0, "com.example.st.SpringExecutorApp#main@1", "unknown", ["form_unknown: kind executor_task is not supported on runtime spring"]))
_lam = _xa(_copy_fx(_FX_STATIC / "executor-lambda-register"), "com.example.st.Main#main@1", "plain")
check("REQ-514c: registration inside lambda → trigger_unavailable:",
      (_lam["task"]["site"].get("in_lambda"), _has_reason(_lam, "trigger_unavailable: registration inside lambda"), _lam["trigger"]["paths"]), (True, True, []))

_mx = _copy_fx(_MIXF)
_rc_mx, _mxl, _e_mx = _ib("--path", str(_mx), "--list", "--no-save")
_mxr = {e["name"]: e for e in _mxl.get("entry_points") or []}
_ml, _ms = _mxr.get("com.example.mix.LedgerPoller#start@1") or {}, _mxr.get("com.example.mix.StatsPoller#start@1") or {}
check("REQ-542b: forms-mixed LedgerPoller overlaps LedgerLoop → coexisting_conflict:",
      (_has_reason(_ml, "coexisting_conflict: com.example.mix.LedgerLoop#init"),
       _has_reason(_mxr.get("com.example.mix.LedgerLoop#init") or {}, "coexisting_conflict: com.example.mix.LedgerPoller#start@1")),
      (True, True))
check("REQ-542c: StatsPoller → cohabitants_uncontrolled (F6c @Scheduled is uncontrollable for an F7 target, ruling)", (_ms.get("generation"), _ms.get("cohabitants_uncontrolled")),
      ("supported", ["com.example.mix.CleanupJob#purge", "com.example.mix.LedgerLoop#init"]))
_rc_cl, _cl, _e_cl = _ib("--path", str(_mx), "--scheduled", "com.example.mix.CleanupJob#purge", "--no-save")
check("REQ-542a: F7 cohabitant of @Scheduled target → agent suppress, injection.mode=agent",
      (_rc_cl, (_cl.get("injection") or {}).get("mode"), sorted((s["class"], s["action"], s["role"]) for s in (_cl.get("agent") or {}).get("sites") or []),
       (_mxr.get("com.example.mix.CleanupJob#purge") or {}).get("generation")),
      (0, "agent", [("com.example.mix.AuditPoller", "suppress", "cohabitant"), ("com.example.mix.LedgerPoller", "suppress", "cohabitant"),
                    ("com.example.mix.StatsPoller", "suppress", "cohabitant")], "supported"))   # AuditPoller: fix wave B 음성 대조 동거
# fix wave C (task-19 #3): F6c(@Scheduled) 대상의 동거 판정에 F6a 상주 루프도 넣는다 — 무력화 불가, 겹치면 coexisting_conflict:, 아니면 cohabitants_uncontrolled
_cl_f6a = {c["name"]: (c.get("form"), c.get("controllable"), c.get("via")) for c in _cl.get("cohabitants") or []}.get("com.example.mix.LedgerLoop#init")
check("REQ-542c(fix wave C): F6a LedgerLoop is an uncontrollable cohabitant of the F6c CleanupJob target (non-overlap → cohabitants_uncontrolled)",
      (_cl_f6a, _cl.get("cohabitants_uncontrolled"), _cl.get("generation"), (_mxr.get("com.example.mix.CleanupJob#purge") or {}).get("generation")),
      (("F6a", False, "none"), ["com.example.mix.LedgerLoop#init"], None, "supported"))   # 2차 형식 batch-map 은 generation 키 없음(판정은 --list 행)
_mxc = _copy_fx(_MIXF)
_mxc_loop = _mxc / "src/main/java/com/example/mix/LedgerLoop.java"
_mxc_loop.write_text(_mxc_loop.read_text(encoding="utf-8").replace("INSERT INTO mix_ledger", "INSERT INTO mix_cleanup"), encoding="utf-8")
_rc_cc, _cc, _e_cc = _ib("--path", str(_mxc), "--scheduled", "com.example.mix.CleanupJob#purge", "--no-save")
_rc_ccl, _ccl, _e_ccl = _ib("--path", str(_mxc), "--list", "--no-save")
check("REQ-542b(fix wave C): F6a loop writing the F6c target's table → coexisting_conflict: (batch-map and --list row)",
      (_cc.get("generation"), any(r.startswith("coexisting_conflict: com.example.mix.LedgerLoop#init") for r in _cc.get("generation_reasons") or []),
       any(r.startswith("coexisting_conflict: com.example.mix.LedgerLoop#init")
           for r in ({e["name"]: e for e in _ccl.get("entry_points") or []}.get("com.example.mix.CleanupJob#purge") or {}).get("generation_reasons") or [])),
      ("unsupported", True, True))

_ss, _sr = _copy_fx(_REPO / "tests" / "springboot-scheduled"), _copy_fx(_FX_RES)
_rc_ss, _ssl, _e_ss = _ib("--path", str(_ss), "--list", "--no-save")
_ss_build = (_ss / "pom.xml").read_text(encoding="utf-8")
_sched0 = detect_sched.analyze_scheduled("com.example.settle.schedule.SettleScheduler#settleDaily", _ss / "src/main/java", PARSER, _ss_build, _ss)
_sched1 = detect_executor.augment_scheduled(_json.loads(_json.dumps(_sched0)), _ss, _ss / "src/main/java", PARSER, _ss_build)
_res_cls = detect_sched._index(_sr / "src/main/java", PARSER)
check("REQ-594a: springboot-scheduled/springboot-resident batch-maps unchanged",
      (_rc_ss, [e["name"] for e in _ssl.get("entry_points") or [] if e.get("kind") == "executor_task" or (e.get("kind") == "scheduled_method" and "generation" in e)],
       _sched1 == _json.loads(_json.dumps(_sched0)), detect_executor.f6a_cohabitants(_sr, _sr / "src/main/java", _res_cls)),
      (0, [], True, []))
check("REQ-594a: detect_executor finds no sites in pre-4b fixtures",
      [detect_executor.scan(_REPO / "tests" / fx, _REPO / "tests" / fx / "src/main/java", PARSER, "boot") for fx in ("springboot-scheduled", "springboot-resident", "springboot-batch")],
      [[], [], []])

_X_ISO = {"com/example/x/Main.java": """package com.example.x;

import java.time.Duration;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

public class Main {
    public static void main(String[] args) {
        long first = Duration.parse(System.getProperty("first.delay", "PT5S")).toMillis();
        Executors.newSingleThreadScheduledExecutor().scheduleAtFixedRate(Main::go, first, 600000L, TimeUnit.MILLISECONDS);
        System.out.println("iso sample app started");
    }

    static void go() { }
}
"""}
_iso = _xa(_project(_X_ISO, build=_PLAIN_JX_POM), "com.example.x.Main#main@1", "plain")
check("REQ-514d: Duration.parse source → format iso_duration (override PT0S)",
      (_xt(_iso, "initial_delay")[0], _iso["trigger"]["overrides"][:1], [o.get("format") for o in _iso["overrides"] if o["role"] == "schedule"]),
      ({"source": {"kind": "sysprop", "default": 5000}, "key": "first.delay", "default_ms": 5000, "format": "iso_duration", "unit_ms": 1}, ["--first.delay=PT0S"],
       ["iso_duration"]))
_rc_xc, _xcli, _e_xc = _ib("--path", str(_jx), "--executor", "com.example.jx.Main#main@3", "--no-save")
_rc_nx, _nx, _e_nx = _ib("--path", str(_jx), "--executor", "com.example.jx.Main#main@9", "--no-save")
check("REQ-505a: cli --executor routes to detect_executor; unknown selector → exit 1",
      (_rc_xc, _xcli.get("form"), _xcli.get("file_stem"), _xcli.get("site"), _rc_nx, "Executor task not found" in _e_nx),
      (0, "F8", "main-main-3", {"class": "com.example.jx.Main", "method": "main", "line": 38, "ordinal": 3}, 1, True))
_mdx = render.to_markdown(_j[4])
check("REQ-515a: render shows executor section (site, lock_key, agent sites)",
      all(x in _mdx for x in ("kind: executor_task", "line 39 (@4", "lock_key bbtg.wiremock.host:legacy-partner:8080", "agent site timer:Main#main:39 action=fire")), True)
_T9_FILE = "skills/inspect-batch/detect_executor.py"
check("REQ-580b: detect_executor is a runtime/forms lint target and lints clean",
      (_T9_FILE in _lint8.RUNTIME_TARGETS, _T9_FILE in _lint8.FORMS_TARGETS,
       [h for h in _lint8.scan_runtime(_REPO) + _lint8.scan_forms(_REPO) if h[0] in (_T9_FILE, "skills/inspect-batch/detect_resident.py")]), (True, True, []))

# ─── 4b Task 9 fix round 1: 실행 경로 제약(§9.1)·키 충돌·인스턴스 호출·F5 동거·단위 (리뷰 #1~#5·#9·#11) ───
_BOOT_APP9 = """package com.example.b;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
@SpringBootApplication
public class App { public static void main(String[] a) { SpringApplication.run(App.class, a); } }
"""


def _boot_bean9(name: str, delay_expr: str, table: str, unit: str = "SECONDS") -> str:
    return """package com.example.b;

import jakarta.annotation.PostConstruct;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
public class %s {
    private final ScheduledExecutorService pool = Executors.newSingleThreadScheduledExecutor();
    private final JdbcTemplate jdbc;

    public %s(JdbcTemplate jdbc) { this.jdbc = jdbc; }

    @PostConstruct
    public void start() {
        pool.scheduleAtFixedRate(this::run, %s, 600, TimeUnit.%s);
    }

    public void run() { jdbc.update("INSERT INTO %s (at) VALUES (NOW(3))"); }
}
""" % (name, name, delay_expr, unit, table)


_p1 = _project({"com/example/b/App.java": _BOOT_APP9, "com/example/b/Target.java": _boot_bean9("Target", "600", "shared_log"),
                "com/example/b/Neighbor.java": _boot_bean9("Neighbor", 'Long.getLong("nb.delay.s", 1L)', "shared_log")})
_p1t = _xa(_p1, "com.example.b.Target#start@1", "boot")
_p1n = next((c for c in _p1t["cohabitants"] if c["name"] == "com.example.b.Neighbor#start@1"), {})
check("REQ-542a(fix #2): Boot cohabitant sourced from System.getProperty is not app-arg overridable → agent suppress, no --k disable arg",
      (_p1n.get("via"), _p1n.get("controllable"), [a for a in _p1t["trigger"]["overrides"] if a.startswith("--nb.delay.s")], _p1t["generation"],
       [s["class"] for s in (_p1t.get("agent") or {}).get("sites", []) if s["action"] == "suppress"]),
      ("agent", True, [], "supported", ["com.example.b.Neighbor"]))
_p3 = _project({"com/example/b/App.java": _BOOT_APP9,
                "com/example/b/Target.java": _boot_bean9("Target", 'Long.parseLong(System.getenv("T_DELAY_S"))', "t_log")})
_p3t = _xa(_p3, "com.example.b.Target#start@1", "boot")
check("REQ-514d(fix #3): Boot target delay from System.getenv → hardcoded (agent fire), no env override arg",
      (_p3t["trigger"]["kind"], [a for a in _p3t["trigger"]["overrides"] if "T_DELAY_S" in a], [o["key"] for o in _p3t["overrides"] if o["role"] == "schedule"],
       [s["action"] for s in (_p3t.get("agent") or {}).get("sites", []) if s["role"] == "target"], _p3t["generation"]),
      ("executor.hardcoded", [], [], ["fire"], "supported"))
check("REQ-514d(fix #3): Boot @Value-sourced delay stays externalized (cli_arg)",
      _xa(_project({"com/example/b/App.java": _BOOT_APP9, "com/example/b/Target.java": _boot_bean9("Target", "initialS", "t_log").replace(
          "    private final JdbcTemplate jdbc;", '    @Value("${t.initial-s:600}")\n    private long initialS;\n    private final JdbcTemplate jdbc;')}),
          "com.example.b.Target#start@1", "boot")["trigger"]["kind"], "executor.externalized")
check("REQ-542c(fix #1): F7 target — hardcoded @Scheduled (F6c) cohabitant is uncontrollable, service stays scheduled",
      ((_ms.get("cohabitants_uncontrolled")), _xa(_mx, "com.example.mix.StatsPoller#start@1", "boot")["trigger"].get("service"),
       {c["name"]: (c["controllable"], c["via"]) for c in _xa(_mx, "com.example.mix.StatsPoller#start@1", "boot")["cohabitants"]}.get("com.example.mix.CleanupJob#purge")),
      (["com.example.mix.CleanupJob#purge", "com.example.mix.LedgerLoop#init"], "scheduled", (False, "none")))

_X_SHARED = {"com/example/x/Main.java": """package com.example.x;

import java.sql.DriverManager;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

public class Main {
    public static void main(String[] args) throws Exception {
        ScheduledExecutorService exec = Executors.newScheduledThreadPool(2);
        long shared = Long.getLong("shared.initial.ms", 600000L);
        exec.scheduleAtFixedRate(Main::a, shared, 600000L, TimeUnit.MILLISECONDS);
        exec.scheduleAtFixedRate(Main::b, shared, 600000L, TimeUnit.MILLISECONDS);
        exec.scheduleAtFixedRate(Main::c, Long.getLong("s.init", 600L), Long.getLong("s.period", 600L), TimeUnit.SECONDS);
        String mode = System.getProperty("mode", "x");
        switch (mode) {
            case "x" -> exec.schedule(Main::a, 5, TimeUnit.SECONDS);
            default -> { }
        }
        System.out.println("shared sample app started");
    }

    static void a() { w("INSERT INTO a_log (at) VALUES (NOW(3))"); }

    static void b() { w("INSERT INTO b_log (at) VALUES (NOW(3))"); }

    static void c() { w("INSERT INTO c_log (at) VALUES (NOW(3))"); }

    static void w(String sql) {
        try (java.sql.Connection c = DriverManager.getConnection(System.getProperty("db.url", "jdbc:mysql://localhost:3306/x"))) {
            c.createStatement().executeUpdate(sql);
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }
}
"""}
_qp = _project(_X_SHARED, build=_PLAIN_JX_POM)
_q1 = _xa(_qp, "com.example.x.Main#main@1", "plain")
check("REQ-542a(fix #4): cohabitant sharing the target's override key → agent suppress (no conflicting --k values)",
      ([a for a in _q1["trigger"]["overrides"] if a.startswith("--shared.initial.ms=")],
       {c["name"].rsplit("@", 1)[1]: c["via"] for c in _q1["cohabitants"]}.get("2"), _q1["generation"]),
      (["--shared.initial.ms=0"], "agent", "supported"))
_q3 = _xa(_qp, "com.example.x.Main#main@3", "plain")
check("REQ-514a(fix #9): SECONDS-unit period source → no ms period_override; SECONDS cohabitant far value = 2^31-1 // 1000",
      (_q3["trigger"]["period_override"], [a for a in _q1["trigger"]["overrides"] if a.startswith("--s.init=")]), (None, ["--s.init=2147483"]))
check("REQ-514c(fix #11): switch rule arrow `case X ->` is not a lambda body", (_xa(_qp, "com.example.x.Main#main@4", "plain")["task"]["site"].get("in_lambda"),
                                                                                _xa(_qp, "com.example.x.Main#main@4", "plain")["generation"]), (None, "supported"))
check("REQ-514c(fix #9/M9): configurer hardcoded target gets no agent fire site", [s for s in (_tick.get("agent") or {}).get("sites", []) if s["role"] == "target"], [])
_ctx9 = __import__("types").SimpleNamespace(boot=False, adapter=__import__("common_lib.runtime_adapters.plain", fromlist=["x"]).PlainJava17Adapter())
check("REQ-521a(fix #9/M8): non-Boot cron timing via jvm_sysprop is not overridable (spaces), overlay_file/env are",
      [detect_executor._overridable(_ctx9, {"source": {"kind": k}, "key": "CRON_C", "default": None}) for k in ("sysprop", "classpath_file", "sysenv")]   # env 키는 [A-Z_][A-Z0-9_]* (fix wave F4)
      + [detect_executor._overridable(_ctx9, {"source": {"kind": "sysprop"}, "key": "d", "default_ms": 1, "format": "ms", "unit_ms": 1})],
      [False, True, True, True])

_X_WORKER = {"com/example/x/Main.java": """package com.example.x;

import java.sql.DriverManager;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

public class Main {
    public static void main(String[] args) throws Exception {
        ScheduledExecutorService exec = Executors.newScheduledThreadPool(1);
        exec.scheduleAtFixedRate(Main::t, 600000L, 600000L, TimeUnit.MILLISECONDS);
        Worker w = new Worker();
        w.start();
        System.out.println("worker sample app started");
    }

    static void t() { W.w("INSERT INTO shared_log (at) VALUES (NOW(3))"); }
}
""", "com/example/x/Worker.java": """package com.example.x;

import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

public class Worker {
    private final ScheduledExecutorService pool = Executors.newSingleThreadScheduledExecutor();

    public void start() {
        pool.scheduleAtFixedRate(() -> W.w("INSERT INTO shared_log (at) VALUES (NOW(3))"), 1, 1, TimeUnit.SECONDS);
    }

    public void later() {
        pool.schedule(() -> W.w("INSERT INTO other_log (at) VALUES (NOW(3))"), 1, TimeUnit.SECONDS);
    }
}
""", "com/example/x/W.java": """package com.example.x;

import java.sql.DriverManager;

public class W {
    static void w(String sql) {
        try (java.sql.Connection c = DriverManager.getConnection(System.getProperty("db.url", "jdbc:mysql://localhost:3306/x"))) {
            c.createStatement().executeUpdate(sql);
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }
}
"""}
_wp = _project(_X_WORKER, build=_PLAIN_JX_POM)
_wr = _xrows(_wp, "plain")
_wt = _xa(_wp, "com.example.x.Main#main@1", "plain")
check("REQ-515a(fix #5a): registration in a method main calls on an instance (`w.start()`) is an entry and a cohabitant",
      (sorted(_wr), {c["name"]: (c["controllable"], c["via"]) for c in _wt["cohabitants"]}),
      (["com.example.x.Main#main@1", "com.example.x.Worker#start@1"],
       {"com.example.x.Worker#start@1": (True, "agent"), "com.example.x.Worker#later@1": (False, "none")}))
check("REQ-542b(fix #5b): registration outside entry locations still counts as an (uncontrollable) cohabitant",
      _wt["cohabitants_uncontrolled"], ["com.example.x.Worker#later@1"])

_X_F5 = {"com/example/x/Main.java": """package com.example.x;

import java.sql.DriverManager;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import org.quartz.CronScheduleBuilder;
import org.quartz.JobBuilder;
import org.quartz.JobDetail;
import org.quartz.Scheduler;
import org.quartz.Trigger;
import org.quartz.TriggerBuilder;
import org.quartz.impl.StdSchedulerFactory;

public class Main {
    public static void main(String[] args) throws Exception {
        Executors.newSingleThreadScheduledExecutor().scheduleAtFixedRate(Main::t, 600000L, 600000L, TimeUnit.MILLISECONDS);
        Scheduler s = new StdSchedulerFactory().getScheduler();
        JobDetail job = JobBuilder.newJob(QJob.class).withIdentity("qJob", "q").build();
        Trigger trig = TriggerBuilder.newTrigger().withIdentity("qTrig", "q").withSchedule(CronScheduleBuilder.cronSchedule("0 0 3 * * ?")).build();
        s.scheduleJob(job, trig);
        s.start();
        System.out.println("f5 sample app started");
    }

    static void t() {
        try (java.sql.Connection c = DriverManager.getConnection(System.getProperty("db.url", "jdbc:mysql://localhost:3306/x"))) {
            c.createStatement().executeUpdate("INSERT INTO t_log (at) VALUES (NOW(3))");
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }
}
""", "com/example/x/QJob.java": """package com.example.x;

import java.sql.DriverManager;
import org.quartz.Job;
import org.quartz.JobExecutionContext;

public class QJob implements Job {
    @Override
    public void execute(JobExecutionContext ctx) {
        try (java.sql.Connection c = DriverManager.getConnection(System.getProperty("db.url", "jdbc:mysql://localhost:3306/x"))) {
            c.createStatement().executeUpdate("INSERT INTO q_log (at) VALUES (NOW(3))");
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }
}
"""}
_f5p = _project(_X_F5, build=_PLAIN_JX_POM.replace("</dependencies>", _PLAIN_POM + "</dependencies>"))
_f5t = _xa(_f5p, "com.example.x.Main#main@1", "plain")
check("REQ-542a(fix #5b): F8 target — F5 Quartz job in the same main is a cohabitant (agent quartz pause)",
      ({c["name"]: (c["form"], c["via"]) for c in _f5t["cohabitants"]}, (_f5t.get("agent") or {}).get("quartz")),
      ({"DefaultQuartzScheduler/q.qJob": ("F5", "agent")}, [{"sched": "DefaultQuartzScheduler", "fire": [], "pause": ["q.qJob"]}]))


# ─── 4c Task 3: apply_blocking 이 annotate 전 행에서 엔트리 술어(레지스트리 lifecycle 폴백)를 쓴다 (REQ-594a, Review Focus 2) ───
detect_resident_4c = _load("detect_resident")
_gold_res = _json.loads((_REPO / "tests/golden/forms-baseline/springboot-resident/inspect.json").read_text(encoding="utf-8"))
_sr4c = _copy_fx(_FX_RES)
_rc4c, _l4c, _e4c = _ib("--path", str(_sr4c), "--list", "--no-save")
check("REQ-594a: apply_blocking on pre-annotate rows unchanged",
      (_rc4c, [(e.get("name"), e.get("generation"), e.get("generation_reasons")) for e in _l4c.get("entry_points") or []]),
      (0, [(e.get("name"), e.get("generation"), e.get("generation_reasons")) for e in _gold_res["list"]["entry_points"]]))
_sched4c = "com.example.resident.schedule.CleanupScheduler#purge"
_rc4s, _j4s, _e4s = _ib("--path", str(_sr4c), "--scheduled", _sched4c, "--no-save")
check("REQ-594a: single-entry apply_blocking path (cli.py ≈325, after _finish) unchanged",
      (_rc4s, _j4s.get("generation"), _j4s.get("generation_reasons")),
      (0, _gold_res["entries"]["--scheduled " + _sched4c].get("generation"), _gold_res["entries"]["--scheduled " + _sched4c].get("generation_reasons")))
_BLK = "trigger_unavailable: blocked by inline runner loop X"
_pre4c = [{"kind": k, "name": "n-%s" % k} for k in ("batch_job", "runner", "scheduled_method", "quartz_job", "resident_loop", "executor_task",
                                                    "message_listener", "db_job", "cron_main")]
detect_resident_4c.apply_blocking(_pre4c, {"*": _BLK})
_ann4c = [{"kind": "cron_main", "name": "r", "runtime": "plain", "lifecycle": "resident"}, {"kind": "cron_main", "name": "t", "runtime": "plain", "lifecycle": "terminating"}]
detect_resident_4c.apply_blocking(_ann4c, {"*": _BLK})
check("REQ-594a: app-wide block on pre-annotate rows hits batch/runner/resident kinds only (cron_main by entry lifecycle)",
      ([r["kind"] for r in _pre4c if r.get("generation_reasons") == [_BLK]], [r["name"] for r in _ann4c if r.get("generation_reasons")]),
      (["batch_job", "runner", "scheduled_method", "quartz_job", "resident_loop", "executor_task"], ["r"]))


# ─── 4c Task 6: F9 main 크론 탐지 detect_cron_main (spec §3.2·§4·§6.1·§7.3·§8·§9·§10, REQ-516·505a·534·536d·537a·540c·542) ───
detect_cron_main = _load("detect_cron_main")
from common_lib.runtime_adapters.base import scan_project as _scan_project  # noqa: E402
from common_lib import readiness as _readiness_t6  # noqa: E402
_JCM = _REPO / "tests" / "java-cron-main"
_F9_POM = ("<project><artifactId>f9</artifactId><dependencies><dependency><groupId>com.mysql</groupId><artifactId>mysql-connector-j</artifactId></dependency>"
           "<dependency><groupId>com.cronutils</groupId><artifactId>cron-utils</artifactId><version>9.2.1</version></dependency>"   # 4c Task 8: 선언 버전이 지원 목록 안
           "<dependency><groupId>it.sauronsoftware.cron4j</groupId><artifactId>cron4j</artifactId><version>2.2.5</version></dependency></dependencies></project>")
_F9_DB = """package com.example.f9;

import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.SQLException;

public class Db {
    static Connection connect() throws SQLException {
        return DriverManager.getConnection(System.getProperty("db.url", "jdbc:mysql://localhost:3306/app"), System.getProperty("db.user", "app"),
                System.getProperty("db.password", "app"));
    }

    public static void insert(String table) throws SQLException {
        try (Connection c = connect(); PreparedStatement s = c.prepareStatement("INSERT INTO " + table + " (created_at) VALUES (NOW())")) {
            s.executeUpdate();
        }
    }
}
"""
_CU_IMPORTS = """import com.cronutils.model.CronType;
import com.cronutils.model.definition.CronDefinitionBuilder;
import com.cronutils.model.time.ExecutionTime;
import com.cronutils.parser.CronParser;
import java.time.Duration;
import java.time.ZonedDateTime;
"""
_C4J_IMPORTS = "import it.sauronsoftware.cron4j.Scheduler;\nimport it.sauronsoftware.cron4j.Task;\nimport it.sauronsoftware.cron4j.TaskExecutionContext;\n"
_T_IMPORTS = """import java.text.SimpleDateFormat;
import java.time.Instant;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.LocalTime;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.time.ZonedDateTime;
import java.time.temporal.ChronoUnit;
import java.util.Calendar;
import java.util.Date;
import java.util.concurrent.TimeUnit;
"""


def _f9app(main_src: str, extra=None, res=None, cls="Main") -> Path:
    root = Path(tempfile.mkdtemp(prefix="ib-f9-")) / "app"
    files = {"com/example/f9/%s.java" % cls: main_src, "com/example/f9/Db.java": _F9_DB}
    files.update(extra or {})
    for rel, body in files.items():
        p = root / "src" / "main" / "java" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    for rel, body in (res or {}).items():
        p = root / "src" / "main" / "resources" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    (root / "pom.xml").write_text(_F9_POM, encoding="utf-8")
    return root


def _jmain(imports: str, body: str, members: str = "", cls: str = "Main", throws: str = " throws Exception") -> str:
    return "package com.example.f9;\n\n%s\npublic class %s {\n    public static void main(String[] args)%s {\n%s\n    }\n%s\n}\n" % (imports, cls, throws, body, members)


def _f9a(root: Path, name: str) -> dict:
    return detect_cron_main.analyze(name, root, root / "src" / "main" / "java", PARSER, "plain", (root / "pom.xml").read_text(encoding="utf-8"))


def _f9sites(root: Path) -> list:
    return detect_cron_main.sites(_scan_project(root))


def _f9names(root: Path) -> list:
    return [s["name"] for s in _f9sites(root)]


def _line_in(root: Path, rel: str, token: str, nth: int = 1):
    seen = 0
    for i, line in enumerate((root / "src" / "main" / "java" / rel).read_text(encoding="utf-8").splitlines(), 1):
        if token in line:
            seen += 1
            if seen == nth:
                return i
    return None


def _has(e: dict, prefix: str) -> bool:
    return any(r.startswith(prefix) for r in e.get("generation_reasons") or [])


_WORK = "    static void work() throws Exception {\n        Db.insert(\"f9_log\");\n    }\n"
# REQ-516a: cron-utils 정의 4종 → 방언
_cu_got = []
for _ct, _expr, _want in (("UNIX", "0 2 * * *", "unix"), ("QUARTZ", "0 0 2 * * ?", "quartz"), ("SPRING", "0 0 2 * * *", "spring"), ("CRON4J", "0 2 * * *", "cron4j")):
    _r = _f9app(_jmain(_CU_IMPORTS, """        CronParser parser = new CronParser(CronDefinitionBuilder.instanceDefinitionFor(CronType.%s));
        ExecutionTime et = ExecutionTime.forCron(parser.parse("%s"));
        System.out.println("cu app started ok");
        while (true) {
            Duration d = et.timeToNextExecution(ZonedDateTime.now()).orElseThrow();
            Thread.sleep(d.toMillis());
            work();
        }""" % (_ct, _expr), _WORK))
    _e = _f9a(_r, "com.example.f9.Main#work@0")
    _cu_got.append((_e["scheduler"], (_e.get("cron") or {}).get("dialect"), (_e.get("cron") or {}).get("expr"), _e["trigger"]["kind"], _e["generation"]))
check("REQ-516a: cron-utils forCron+parse loop → cron expr, dialect unix/quartz/spring/cron4j from CronType, scheduler cron-utils", _cu_got,
      [("cron-utils", "unix", "0 2 * * *", "cronutils.hardcoded", "supported"), ("cron-utils", "quartz", "0 0 2 * * ?", "cronutils.hardcoded", "supported"),
       ("cron-utils", "spring", "0 0 2 * * *", "cronutils.hardcoded", "supported"), ("cron-utils", "cron4j", "0 2 * * *", "cronutils.hardcoded", "supported")])
_r = _f9app(_jmain(_CU_IMPORTS, """        CronParser parser = new CronParser(CronDefinitionBuilder.instanceDefinitionFor(CronType.UNIX));
        ExecutionTime et = ExecutionTime.forCron(parser.parse("0 2 * * *"));
        while (true) {
            System.out.println("next " + et.nextExecution(ZonedDateTime.now()));
            Duration d = et.timeToNextExecution(ZonedDateTime.now()).orElseThrow();
            Thread.sleep(d.toMillis());
            work();
        }""", _WORK))
_e = _f9a(_r, "com.example.f9.Main#work@0")
check("REQ-516a: job.site = line of timeToNextExecution right before sleep (not an earlier logging call)",
      (_e["job"]["site"]["line"], [s["line"] for s in _e["agent"]["sites"] if s["role"] == "target"]),
      (_line_in(_r, "com/example/f9/Main.java", "et.timeToNextExecution("), [_line_in(_r, "com/example/f9/Main.java", "et.timeToNextExecution(")]))

# REQ-516b: cron4j schedule(String, Runnable|Task)
_C4J_EXTRA = {"com/example/f9/ArcTask.java": "package com.example.f9;\n\n" + _C4J_IMPORTS + """
public class ArcTask extends Task {
    @Override
    public void execute(TaskExecutionContext context) throws RuntimeException {
        try {
            Db.insert("arc_log");
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }
}
""", "com/example/f9/PurgeRun.java": """package com.example.f9;

public class PurgeRun implements Runnable {
    @Override
    public void run() {
        try {
            Db.insert("purge_log");
        } catch (Exception e) {
            e.printStackTrace();
        }
    }
}
"""}
_r = _f9app(_jmain(_C4J_IMPORTS, """        Scheduler s = new Scheduler();
        s.schedule("0 3 * * *", new ArcTask());
        s.schedule("30 4 * * *", new PurgeRun());
        s.start();
        System.out.println("cron4j sample started");
        Thread.currentThread().join();""", cls="Main"), extra=_C4J_EXTRA)
_c4 = [_f9a(_r, n) for n in ("com.example.f9.Main#execute@0", "com.example.f9.Main#run@1")]
check("REQ-516b: cron4j schedule(String, Runnable|Task) → expr, job run/execute, site = schedule line",
      [(e["scheduler"], e["cron"]["dialect"], e["cron"]["expr"], e["job"]["class"], e["job"]["method"], e["job"]["site"]["line"], e["job"]["exception_handling"]) for e in _c4],
      [("cron4j", "cron4j", "0 3 * * *", "com.example.f9.ArcTask", "execute", _line_in(_r, "com/example/f9/Main.java", 's.schedule("0 3'), "caught"),
       ("cron4j", "cron4j", "30 4 * * *", "com.example.f9.PurgeRun", "run", _line_in(_r, "com/example/f9/Main.java", 's.schedule("30 4'), "caught")])

# REQ-516c: hand_rolled 7 입력
_HR_CASES = [
    ("LocalTime", """            LocalTime now = LocalTime.now();
            if (now.getHour() == 2 && now.getMinute() == 0) {
                work();
            }
            Thread.sleep(1000);""", ("equals", "minute", 1000, "02:00", "UTC")),
    ("LocalDateTime", """            LocalTime t = LocalDateTime.now().toLocalTime();
            if (t.isAfter(LocalTime.of(3, 0)) && t.isBefore(LocalTime.of(3, 5))) {
                work();
            }
            Thread.sleep(2000);""", ("window", "minute", 2000, "03:00", "UTC")),
    ("ZonedDateTime", """            ZonedDateTime z = ZonedDateTime.now(ZoneId.of("Asia/Seoul"));
            if (!z.toLocalTime().isBefore(LocalTime.of(4, 30, 15))) {
                work();
            }
            TimeUnit.SECONDS.sleep(5);""", ("after", "second", 5000, "04:30:15", "Asia/Seoul")),
    ("Instant", """            LocalTime t = LocalTime.ofInstant(Instant.now(), ZoneOffset.UTC);
            if (t.truncatedTo(ChronoUnit.SECONDS).equals(LocalTime.of(5, 0, 0))) {
                work();
            }
            Thread.sleep(500);""", ("equals", "second", 500, "05:00:00", "UTC")),
    ("currentTimeMillis", """            LocalTime t = Instant.ofEpochMilli(System.currentTimeMillis()).atZone(ZoneOffset.UTC).toLocalTime();
            if (t.compareTo(LocalTime.of(6, 0)) >= 0 && !done) {
                done = true;
                work();
            }
            Thread.sleep(SLEEP_MS);""", ("after", "minute", 3000, "06:00", "UTC")),
    ("Calendar", """            Calendar c = Calendar.getInstance();
            if (c.get(Calendar.HOUR_OF_DAY) == 7 && c.get(Calendar.MINUTE) == 15) {
                work();
            }
            Thread.sleep(1000);""", ("equals", "minute", 1000, "07:15", "UTC")),
    ("new Date", """            String hm = new SimpleDateFormat("HH:mm").format(new Date());
            if (hm.equals("08:45")) {
                work();
            }
            Thread.sleep(1000);""", ("equals", "minute", 1000, "08:45", "UTC")),
]
_hr_got, _hr_want = [], []
for _label, _loop, _want in _HR_CASES:
    _r = _f9app(_jmain(_T_IMPORTS, "        boolean done = false;\n        System.out.println(\"hand rolled sample started\");\n        while (true) {\n%s\n        }" % _loop,
                       "    static final long SLEEP_MS = 3000;\n" + _WORK))
    _e = _f9a(_r, "com.example.f9.Main#work@0")
    _c = _e.get("clock") or {}
    _hr_got.append((_label, _c.get("compare"), _c.get("granularity"), _c.get("loop_sleep_ms"), _c.get("target"), _c.get("zone"), _e["scheduler"]))
    _hr_want.append((_label,) + _want + ("hand_rolled",))
check("REQ-516c: hand_rolled LocalTime/LocalDateTime/ZonedDateTime/Instant/currentTimeMillis/Calendar/new Date comparisons → compare equals/window/after, granularity, loop_sleep_ms traced",
      _hr_got, _hr_want)


def _hr_app(loop: str, members: str = _WORK, imports: str = _T_IMPORTS, body_pre: str = "", throws: str = " throws Exception", extra=None) -> Path:
    return _f9app(_jmain(imports, "%s        System.out.println(\"hand rolled sample started\");\n        while (true) {\n%s\n        }" % (body_pre, loop), members, throws=throws), extra=extra)


_r = _hr_app("""            if (LocalTime.now().truncatedTo(ChronoUnit.MINUTES).equals(LocalTime.of(2, 0))) {
                work();
            }
            Thread.sleep(computeSleep());""", _WORK + "    static long computeSleep() {\n        return (long) (Math.random() * 1000);\n    }\n")
_e = _f9a(_r, "com.example.f9.Main#work@0")
check("REQ-516c: loop_sleep_ms untraceable → unknown → trigger_unavailable: clock poll interval ≥ comparison window",
      (_e["clock"]["loop_sleep_ms"], _has(_e, "trigger_unavailable: clock poll interval ≥ comparison window")), ("unknown", True))
_r = _hr_app("""            if (LocalTime.now().truncatedTo(ChronoUnit.MINUTES).equals(LocalTime.of(2, 0))) {
                work();
            }
            Thread.sleep(60000);""")
_e = _f9a(_r, "com.example.f9.Main#work@0")
check("REQ-516c: equals minute with sleep 60000 → same reason",
      (_e["clock"]["compare"], _e["clock"]["loop_sleep_ms"], _has(_e, "trigger_unavailable: clock poll interval ≥ comparison window")), ("equals", 60000, True))

# REQ-516d: one_shot
_r = _f9app(_jmain("", """        if (args.length > 0) {
            System.exit(4);
        }
        Db.insert("os_result");"""))
_e = _f9a(_r, "com.example.f9.Main#main@0") if "com.example.f9.Main#main@0" in _f9names(_r) else _f9a(_r, _f9names(_r)[0])
_r1 = _f9app(_jmain("", """        if (args.length > 0) {
            System.exit(1);
        }
        Db.insert("os_result");"""))
_e1 = _f9a(_r1, _f9names(_r1)[0])
check("REQ-516d: one_shot System.exit literal mapping + normal return 0 + uncaught 1",
      (_e["name"], _e["scheduler"], _e["lifecycle"], _e["trigger"]["kind"], _e["exit_code"], _e1["exit_code"], "generator" in _e["exit_code"], _e["injection"]["mode"]),
      ("com.example.f9.Main#main@0", "one_shot", "terminating", "oneshot", {"mapping": {"0": "success", "1": "uncaught exception", "4": "System.exit(4)"}},
       {"mapping": {"0": "success", "1": "System.exit(1)"}}, False, "none"))
_NOT_OS = {
    "F5 quartz": ("import org.quartz.Scheduler;\nimport org.quartz.impl.StdSchedulerFactory;\n",
                  "        Scheduler q = new StdSchedulerFactory().getScheduler();\n        q.start();\n        Db.insert(\"q_log\");"),
    "F8 executor": ("import java.util.concurrent.Executors;\nimport java.util.concurrent.ScheduledExecutorService;\nimport java.util.concurrent.TimeUnit;\n",
                    "        ScheduledExecutorService pool = Executors.newScheduledThreadPool(1);\n        pool.schedule(() -> System.out.println(\"x\"), 1, TimeUnit.SECONDS);\n        Db.insert(\"x_log\");"),
    "F9 cron4j": (_C4J_IMPORTS, "        Scheduler s = new Scheduler();\n        s.start();\n        Db.insert(\"c_log\");"),
    "thread": ("", "        new Thread(() -> System.out.println(\"bg\")).start();\n        Db.insert(\"t_log\");"),
    "join": ("", "        Db.insert(\"j_log\");\n        Thread.currentThread().join();"),
    "await": ("import java.util.concurrent.CountDownLatch;\n", "        CountDownLatch latch = new CountDownLatch(1);\n        Db.insert(\"a_log\");\n        latch.await();"),
}
check("REQ-516d: mains that start F5/F8/F9 schedulers, threads or block (join/await) are not one_shot",
      {k: [s["name"] for s in _f9sites(_f9app(_jmain(imp, body))) if s["scheduler"] == "one_shot"] for k, (imp, body) in _NOT_OS.items()},
      {k: [] for k in _NOT_OS})
_plain_fx = [_REPO / "tests" / n for n in ("java-quartz", "java-executor", "forms-mixed")] + sorted(p for p in _FX_STATIC.iterdir() if p.is_dir())
_f9_in_plain = {p.name: _f9names(p) for p in _plain_fx if _f9names(p)}
_rcq, _lq, _eq = _ib("--path", str(_copy_fx(_REPO / "tests" / "java-quartz")), "--list", "--no-save")
_rcx, _lx, _ex = _ib("--path", str(_copy_fx(_REPO / "tests" / "java-executor")), "--list", "--no-save")
check("REQ-516d: java-quartz/java-executor/forms-static plain apps → no cron_main rows",
      (_f9_in_plain, _rcq, _rcx, [e["name"] for e in (_lq.get("entry_points") or []) + (_lx.get("entry_points") or []) if e.get("kind") == "cron_main"],
       "cron_main" in (_lq.get("kinds") or {}) or "cron_main" in (_lx.get("kinds") or {})),
      ({}, 0, 0, [], False))
_rct, _dt, _errt = _ib("--path", str(_copy_fx(_FX_STATIC / "plain-java")), "--list", "--no-save")
check("REQ-516d: plain-java Tool (print only) → still no entry points (rc 2)", (_rct, _dt.get("entry_points"), "runtime=plain" in _errt), (2, [], True))

# REQ-516e: effects = 작업 본문 3단계 + 정적 헬퍼
_r = _hr_app("""            if (LocalTime.now().truncatedTo(ChronoUnit.MINUTES).equals(LocalTime.of(2, 0))) {
                work();
            }
            Thread.sleep(1000);""", """    static void work() throws Exception {
        Db.insert("lvl0");
        step1();
    }
    static void step1() throws Exception {
        Db.insert("lvl1");
        step2();
    }
    static void step2() throws Exception {
        Db.insert("lvl2");
        step3();
    }
    static void step3() throws Exception {
        Db.insert("lvl3");
        step4();
    }
    static void step4() throws Exception {
        Db.insert("lvl4");
    }
""")
_e = _f9a(_r, "com.example.f9.Main#work@0")
check("REQ-516e: effects of job body (3 levels same class + static helper)",
      sorted(t["name"] for t in _e["effects"]["tables"]), ["lvl0", "lvl1", "lvl2"])

# REQ-516f
_r = _f9app(_jmain(_CU_IMPORTS, """        int hour = args.length;
        CronParser parser = new CronParser(CronDefinitionBuilder.instanceDefinitionFor(CronType.UNIX));
        ExecutionTime et = ExecutionTime.forCron(parser.parse("0 " + hour + " * * *"));
        while (true) {
            Duration d = et.timeToNextExecution(ZonedDateTime.now()).orElseThrow();
            Thread.sleep(d.toMillis());
            work();
        }""", _WORK))
_e = _f9a(_r, "com.example.f9.Main#work@0")
check("REQ-516f: dynamic cron-utils expr not traceable → trigger_unavailable:",
      (_e["generation"], _has(_e, "trigger_unavailable: cron-utils cron expression is built dynamically"), _has(_e, "config_source_dynamic: cron/clock source not statically resolvable")),
      ("unsupported", True, True))
_r = _f9app(_jmain(_CU_IMPORTS + "import com.cronutils.model.time.CompositeExecutionTime;\nimport java.util.List;\n", """        CronParser parser = new CronParser(CronDefinitionBuilder.instanceDefinitionFor(CronType.UNIX));
        ExecutionTime et = new CompositeExecutionTime(List.of(ExecutionTime.forCron(parser.parse("0 2 * * *")), ExecutionTime.forCron(parser.parse("0 3 * * *"))));
        while (true) {
            Duration d = et.timeToNextExecution(ZonedDateTime.now()).orElseThrow();
            Thread.sleep(d.toMillis());
            work();
        }""", _WORK))
_e = _f9a(_r, _f9names(_r)[0])
check("REQ-516f: CompositeExecutionTime → trigger_unavailable:", (_e["scheduler"], _has(_e, "trigger_unavailable: cron-utils CompositeExecutionTime not supported")), ("cron-utils", True))
_rcf = _copy_fx(_JCM / "cron-unsupported")
_e = _f9a(_rcf, "com.example.cx.FileCronMain#scheduleFile@0")
check("REQ-516f: cron4j scheduleFile → trigger_unavailable:", (_e["scheduler"], _e["generation_reasons"][:1]), ("cron4j", ["trigger_unavailable: cron4j scheduleFile/addTaskCollector not supported"]))

# REQ-534a
_r = _f9app(_jmain(_C4J_IMPORTS, """        Scheduler s = new Scheduler();
        s.schedule(System.getProperty("job.cron", "0 1 * * *"), new PurgeRun());
        s.start();
        System.out.println("cron4j sample started");
        Thread.currentThread().join();"""), extra=_C4J_EXTRA)
_e = _f9a(_r, "com.example.f9.Main#run@0")
check("REQ-534a: config cron key via sysprop only → trigger_unavailable: cron key … only via overlay_file or env",
      (_e["cron"]["source"].get("via"), _has(_e, "trigger_unavailable: cron key job.cron can only be overridden via overlay_file or env")), ("jvm_sysprop", True))
_cu6 = _copy_fx(_JCM / "cron-utils")
_hrc6 = _copy_fx(_JCM / "hand-rolled-config")
_readiness_t6.update(_cu6, "com.example.cu.ReportMain#report@0", fire_lead_s=20)
_readiness_t6.update(_hrc6, "com.example.hrc.HrcMain#close@0", fire_lead_s=20)
_rep6, _hrcm6 = _f9a(_cu6, "com.example.cu.ReportMain#report@0"), _f9a(_hrc6, "com.example.hrc.HrcMain#close@0")
check("REQ-534a: minute-unit externalized → observe.window_s = fire_lead_s + 90; placeholder ${FIRE_CRON_UNIX}/${FIRE_TIME}",
      (_rep6["observe"]["window_s"], _rep6["trigger"]["overrides"], _hrcm6["observe"]["window_s"], _hrcm6["trigger"]["overrides"]),
      (110, ["--report.cron=${FIRE_CRON_UNIX}"], 110, ["--close.time=${FIRE_TIME}"]))

# REQ-537a: 범위 밖 시각 읽기 (Ruling T1-a: 폴링 사유보다 먼저)
_e = _f9a(_rcf, "com.example.cx.VendorClockMain#close@0")
check("REQ-537a: clock read outside app scope → trigger_unavailable: clock read outside app scope (<class>)",
      (_e["scheduler"], _e["generation_reasons"][:1]), ("hand_rolled", ["trigger_unavailable: clock read outside app scope (com.vendor.timeutil.WallClock)"]))
_VENDOR = {"com/vendor/time/Wall.java": "package com.vendor.time;\n\nimport java.time.LocalTime;\n\npublic final class Wall {\n    public static LocalTime now() {\n        return LocalTime.now();\n    }\n}\n"}
_r = _hr_app("""            if (com.vendor.time.Wall.now().equals(LocalTime.of(2, 0))) {
                work();
            }
            Thread.sleep(60000);""", extra=_VENDOR)
_e = _f9a(_r, "com.example.f9.Main#work@0")
check("REQ-537a(T1-a): outside-scope clock reason precedes poll-interval reason",
      [r for r in _e["generation_reasons"] if r.startswith("trigger_unavailable: clock")],
      ["trigger_unavailable: clock read outside app scope (com.vendor.time.Wall)", "trigger_unavailable: clock poll interval ≥ comparison window"])
_r = _hr_app("""            if (Wall.now().equals(LocalTime.of(2, 0))) {
                work();
            }
            Thread.sleep(1000);""", imports=_T_IMPORTS + "import org.vendor.clock.Wall;\n")
_e = _f9a(_r, "com.example.f9.Main#work@0")
_r2 = _hr_app("""            if (AppClock.now().truncatedTo(ChronoUnit.MINUTES).equals(LocalTime.of(2, 0))) {
                work();
            }
            Thread.sleep(1000);""", extra={"com/example/f9/AppClock.java": "package com.example.f9;\n\nimport java.time.LocalTime;\n\npublic class AppClock {\n    static LocalTime now() {\n        return LocalTime.now();\n    }\n}\n"})
_e2 = _f9a(_r2, "com.example.f9.Main#work@0")
check("REQ-537a: opaque non-JDK X.now() (no source) compared with time literal → trigger_unavailable: clock read outside app scope (<X>)",
      (_e["scheduler"], _has(_e, "trigger_unavailable: clock read outside app scope (org.vendor.clock.Wall)")), ("hand_rolled", True))
check("REQ-537a: in-scope X.now() with source → normal hand_rolled",
      (_e2["scheduler"], _e2["trigger"]["kind"], _e2["generation"], _e2["generation_reasons"]), ("hand_rolled", "clock.hardcoded", "supported", []))
_hr6 = _copy_fx(_JCM / "hand-rolled")
_hrd = _f9a(_hr6, "com.example.hr.HrMain#close@0")
_r = _hr_app("""            if (LocalTime.now().truncatedTo(ChronoUnit.MINUTES).equals(LocalTime.of(2, 0))) {
                work();
            }
            Thread.sleep(40000);""")
_e40 = _f9a(_r, "com.example.f9.Main#work@0")
_readiness_t6.update(_hr6, "com.example.hr.HrMain#close@0", fire_lead_s=45)
_hr45 = _f9a(_hr6, "com.example.hr.HrMain#close@0")
check("REQ-537a: agent.clock.lead_ms = max(fire_lead_s*1000, loop_sleep_ms+1000) (default 30000)",
      (_hrd["agent"]["clock"]["lead_ms"], _e40["agent"]["clock"]["lead_ms"], _hr45["agent"]["clock"]["lead_ms"]), (30000, 41000, 45000))
check("REQ-534c: clock.hardcoded observe.window_s = max(30, ceil(lead_eff/1000)+30)",
      (_e40["observe"]["window_s"], _hrd["observe"]["window_s"]), (71, 60))
# D8 (R-8)
_r = _hr_app("""            if (LocalTime.now().truncatedTo(ChronoUnit.MINUTES).equals(LocalTime.of(2, 0))) {
                work();
            }
            Thread.sleep(1000);""", _WORK + """    static void otherLoop() {
        while (true) {
            try {
                if (LocalTime.now().truncatedTo(ChronoUnit.MINUTES).equals(LocalTime.of(3, 0))) {
                    other();
                }
                Thread.sleep(1000);
            } catch (Exception e) {
                e.printStackTrace();
            }
        }
    }
    static void other() throws Exception {
        Db.insert("other_log");
    }
""", body_pre="        Thread t = new Thread(() -> otherLoop());\n        t.setDaemon(true);\n        t.start();\n")
_e = _f9a(_r, "com.example.f9.Main#work@1")
check("REQ-537a: second hand_rolled loop in scope → coexisting_conflict: clock shift would move cohabitant <name>",
      (_f9names(_r), _has(_e, "coexisting_conflict: clock shift would move cohabitant com.example.f9.Main#other@0"), _e["cohabitants_uncontrolled"]),
      (["com.example.f9.Main#other@0", "com.example.f9.Main#work@1"], True, ["com.example.f9.Main#other@0"]))

check("REQ-537a(final #1): clock.scope 경계 = agent ClockInstaller 와 같다 (같은 이름·prefix + '.'·prefix + '$', 형제 패키지 제외)",
      [detect_cron_main._in_clock_scope(n, p) for n, p in (("com.acme.job.HrMain", "com.acme.job"), ("com.acme.job.sub.X", "com.acme.job"),
                                                            ("com.acme.jobs2.Other", "com.acme.job"), ("com.acme.job", "com.acme.job"),
                                                            ("com.acme.job.HrMain$1", "com.acme.job.HrMain"), ("com.acme.job.HrMainX", "com.acme.job.HrMain"))],
      [True, True, False, True, True, False])

# final #7: 존은 루프의 비교식·now(zone) 에 쓰인 것만 — 루프 밖 로깅용 ZoneId.of 는 무시
_zcu = []
for _pre, _now in (('        System.out.println(ZonedDateTime.now(ZoneId.of("Asia/Seoul")));\n', "ZonedDateTime.now()"),
                   ("", 'ZonedDateTime.now(ZoneId.of("Asia/Seoul"))'),
                   ('        ZoneId kst = ZoneId.of("Asia/Seoul");\n', "ZonedDateTime.now(kst)")):
    _r = _f9app(_jmain(_CU_IMPORTS + "import java.time.ZoneId;\n", _pre + """        CronParser parser = new CronParser(CronDefinitionBuilder.instanceDefinitionFor(CronType.UNIX));
        ExecutionTime et = ExecutionTime.forCron(parser.parse("0 2 * * *"));
        System.out.println("cu app started ok");
        while (true) {
            Duration d = et.timeToNextExecution(%s).orElseThrow();
            Thread.sleep(d.toMillis());
            work();
        }""" % _now, _WORK))
    _zcu.append((_f9a(_r, "com.example.f9.Main#work@0").get("cron") or {}).get("zone"))
_zhr = []
for _pre, _cmp in (('        System.out.println(LocalTime.now(ZoneId.of("Asia/Seoul")));\n', "LocalTime.now()"),
                   ("", 'LocalTime.now(ZoneId.of("Asia/Seoul"))'),
                   ('        ZoneId kst = ZoneId.of("Asia/Seoul");\n', "LocalTime.now(kst)")):
    _r = _hr_app("""            if (%s.truncatedTo(ChronoUnit.MINUTES).equals(LocalTime.of(2, 0))) {
                work();
            }
            Thread.sleep(1000);""" % _cmp, body_pre=_pre)
    _zhr.append((_f9a(_r, "com.example.f9.Main#work@0").get("clock") or {}).get("zone"))
check("REQ-516a(final #7): cron-utils 존 = 루프 now(zone)(리터럴·지역 변수)만 — 루프 밖 로깅용 ZoneId.of 는 무시",
      _zcu, ["UTC", "Asia/Seoul", "Asia/Seoul"])
check("REQ-516c(final #7): hand_rolled 존 = 비교식의 now(zone)(리터럴·지역 변수)만 — 루프 밖 ZoneId.of 는 무시", _zhr, ["UTC", "Asia/Seoul", "Asia/Seoul"])

# REQ-536d: exception_handling
_EH_LOOP = """            if (LocalTime.now().truncatedTo(ChronoUnit.MINUTES).equals(LocalTime.of(2, 0))) {
                %s
            }
            Thread.sleep(1000);"""
_eh = {
    "caught": _hr_app(_EH_LOOP % "try {\n                    work();\n                } catch (Exception e) {\n                    Db.insert(\"err_log\");\n                }"),
    "propagates": _hr_app(_EH_LOOP % "work();"),
    "no throws": _hr_app(_EH_LOOP % "try { work(); } catch (java.sql.SQLException e) { throw new IllegalStateException(e); }", throws=""),
    "non-daemon thread": _hr_app(_EH_LOOP % "work();", body_pre="        new Thread(() -> System.out.println(\"bg\")).start();\n"),
}
check("REQ-536d: exception_handling caught/propagates/unknown; non-daemon thread in main → unknown (R-7)",
      {k: _f9a(r, "com.example.f9.Main#work@0")["job"]["exception_handling"] for k, r in _eh.items()},
      {"caught": "caught", "propagates": "propagates", "no throws": "unknown", "non-daemon thread": "unknown"})
_SPAWN_LOOP = "    static void loop() throws Exception {\n        while (true) {\n%s\n        }\n    }\n" % (_EH_LOOP % "work();")
_sp = {
    "Thread lambda": "        Thread t = new Thread(() -> { try { loop(); } catch (Exception e) { } });\n        t.setDaemon(true);\n        t.start();\n        Thread.sleep(Long.MAX_VALUE);",
    "Runnable": "        Thread t = new Thread(new Runnable() { public void run() { try { loop(); } catch (Exception e) { } } });\n        t.setDaemon(true);\n        t.start();\n        Thread.sleep(Long.MAX_VALUE);",
    "executor": "        java.util.concurrent.Executors.newSingleThreadExecutor(r -> { Thread d = new Thread(r); d.setDaemon(true); return d; })"
                ".submit(() -> { loop(); return null; });\n        Thread.sleep(Long.MAX_VALUE);",     # daemon ThreadFactory — R-7 첫 조건은 걸리지 않는다 (fix #8)
}
check("REQ-536d: uncaught loop running in a spawned thread (Thread/Runnable/lambda/executor) → unknown (R-7 second condition)",
      {k: [(s["name"], _f9a(r, s["name"])["job"]["exception_handling"]) for s in _f9sites(r)]
       for k, r in ((k, _f9app(_jmain(_T_IMPORTS, b, _WORK + _SPAWN_LOOP))) for k, b in _sp.items())},
      {k: [("com.example.f9.Main#work@0", "unknown")] for k in _sp})

# REQ-542a: 동거 cron 식 출처
_C4J_COH = dict(_C4J_EXTRA)
_C4J_COH["com/example/f9/DynRun.java"] = "package com.example.f9;\n\npublic class DynRun implements Runnable {\n    public void run() {\n        try {\n            Db.insert(\"%s\");\n        } catch (Exception e) {\n            e.printStackTrace();\n        }\n    }\n}\n"


def _coh_app(dyn_table: str) -> Path:
    extra = dict(_C4J_COH)
    extra["com/example/f9/DynRun.java"] = extra["com/example/f9/DynRun.java"] % dyn_table
    return _f9app(_jmain(_C4J_IMPORTS + "import java.io.InputStream;\nimport java.util.Properties;\n", """        Properties props = new Properties();
        try (InputStream in = Main.class.getClassLoader().getResourceAsStream("job.properties")) {
            props.load(in);
        }
        Scheduler s = new Scheduler();
        s.schedule("0 3 * * *", new ArcTask());
        s.schedule(props.getProperty("b.cron"), new PurgeRun());
        s.schedule(System.getProperty("c.cron", "0 6 * * *"), new PurgeRun());
        s.schedule(buildCron(), new DynRun());
        s.start();
        System.out.println("cron4j sample started");
        Thread.currentThread().join();""", "    static String buildCron() {\n        return \"0 \" + (int) (Math.random() * 5) + \" * * *\";\n    }\n"),
        extra=extra, res={"job.properties": "b.cron=0 5 * * *\n"})


_ca, _cb = _coh_app("dyn_log"), _coh_app("arc_log")
_ea, _eb = _f9a(_ca, "com.example.f9.Main#execute@0"), _f9a(_cb, "com.example.f9.Main#execute@0")
check("REQ-542a: cohabitant cron expr from classpath file / source.default; unresolvable → coexisting_conflict: (overlap) else cohabitants_uncontrolled",
      ({c["name"]: (c["via"], c.get("expr")) for c in _ea["cohabitants"]}, _ea["cohabitants_uncontrolled"], _has(_ea, "coexisting_conflict:"),
       _has(_eb, "coexisting_conflict: com.example.f9.Main#run@3 may write the same effect (arc_attempt)") or _has(_eb, "coexisting_conflict: com.example.f9.Main#run@3 may write the same effect")),
      ({"com.example.f9.Main#run@1": ("agent", "0 5 * * *"), "com.example.f9.Main#run@2": ("agent", "0 6 * * *"), "com.example.f9.Main#run@3": ("none", None)},
       ["com.example.f9.Main#run@3"], False, True))

# REQ-516b(S-I11): 람다·메서드 참조 작업, 등록 자체가 람다 안
_r = _f9app(_jmain(_C4J_IMPORTS, """        Scheduler s = new Scheduler();
        s.schedule("* * * * *", () -> lamJob());
        s.schedule("*/5 * * * *", Main::refJob);
        new Thread(() -> {
            Scheduler s2 = new Scheduler();
            s2.schedule("0 1 * * *", new ArcTask());
            s2.start();
        }).start();
        s.start();
        System.out.println("cron4j sample started");
        Thread.currentThread().join();""", """    static void lamJob() {
        try {
            Db.insert("lam_log");
        } catch (Exception e) {
            e.printStackTrace();
        }
    }
    static void refJob() {
        try {
            Db.insert("ref_log");
        } catch (Exception e) {
            e.printStackTrace();
        }
    }
"""), extra=_C4J_EXTRA)
_lam = {n: _f9a(_r, n) for n in _f9names(_r)}
check("REQ-516b: lambda/method-ref job → start_method class of registrar + run, effects from lambda body; in_lambda only for registration inside lambda",
      {n: (e["start_method"]["class"], e["start_method"]["method"], [t["name"] for t in e["effects"]["tables"]], e["job"]["site"].get("in_lambda", False),
           any("lambda" in r for r in e.get("generation_reasons") or [])) for n, e in _lam.items()},
      {"com.example.f9.Main#run@0": ("com.example.f9.Main", "run", ["lam_log"], False, False),
       "com.example.f9.Main#run@1": ("com.example.f9.Main", "run", ["ref_log"], False, False),
       "com.example.f9.Main#execute@2": ("com.example.f9.ArcTask", "execute", ["arc_log"], True, True)})

# REQ-542a: cron 라이브러리 동거 agent + 자체 루프 동거 겹침
_c4j6 = _copy_fx(_JCM / "cron4j")
_arc6 = _f9a(_c4j6, "com.example.c4j.Cron4jMain#execute@0")
_set6 = _f9a(_cu6, "com.example.cu.ReportMain#settle@2")
check("REQ-542a(final #3): F9 cron 라이브러리 동거는 방언·존을 싣는다 (launcher 가드가 필드 수로 추정하지 않게)",
      ({c["name"].rsplit("#", 1)[1]: (c.get("cron_dialect"), c.get("zone")) for c in _set6["cohabitants"] if c.get("expr")},
       {c["name"].rsplit("#", 1)[1]: (c.get("cron_dialect"), c.get("zone")) for c in _arc6["cohabitants"] if c.get("expr")}),
      ({"report@0": ("unix", "UTC"), "audit@1": ("unix", "UTC")}, {"run@1": ("cron4j", "UTC"), "run@2": ("cron4j", "UTC")}))
_r = _f9app(_jmain(_C4J_IMPORTS + _T_IMPORTS, """        Scheduler s = new Scheduler();
        s.schedule("0 3 * * *", new ArcTask());
        s.start();
        System.out.println("cron4j sample started");
        while (true) {
            if (LocalTime.now().truncatedTo(ChronoUnit.MINUTES).equals(LocalTime.of(2, 0))) {
                Db.insert("arc_log");
            }
            Thread.sleep(1000);
        }""", ""), extra=_C4J_EXTRA)
_eo = _f9a(_r, "com.example.f9.Main#execute@0")
check("REQ-542a: cron-utils/cron4j cohabitant → via agent + neutralized_by agent; hand_rolled cohabitant overlapping effects → coexisting_conflict:",
      ({c["name"]: (c["via"], c.get("neutralized_by")) for c in _arc6["cohabitants"]},
       {c["name"]: (c["via"], c["controllable"]) for c in _eo["cohabitants"]}, _has(_eo, "coexisting_conflict: com.example.f9.Main#insert@1 may write the same effect (arc_log)")),
      ({"com.example.c4j.Cron4jMain#run@1": ("agent", "agent"), "com.example.c4j.Cron4jMain#run@2": ("agent", "agent")},
       {"com.example.f9.Main#insert@1": ("none", False)}, True))

# REQ-540c: 1회 실행형 하드코딩 JDBC URL
_r = _f9app(_jmain("import java.sql.Connection;\nimport java.sql.DriverManager;\n", """        try (Connection c = DriverManager.getConnection("jdbc:mysql://legacy:3306/app", "u", "p")) {
            c.prepareStatement("INSERT INTO hard_log (created_at) VALUES (NOW())").executeUpdate();
        }"""))
_e = _f9a(_r, _f9names(_r)[0])
check("REQ-540c: one_shot DB effects with hardcoded JDBC URL → jdbc_url_hardcoded:",
      (_e["scheduler"], _e["isolation"]["mode"], _has(_e, "jdbc_url_hardcoded: business datasource URL is hardcoded")), ("one_shot", "db_per_test", True))

# REQ-505a: 이름 규칙
_cu_rows = {r["name"]: r for r in detect_cron_main.list_rows(_cu6, _cu6 / "src/main/java", PARSER, "plain", "")}
_c4_rows = {r["name"]: r for r in detect_cron_main.list_rows(_c4j6, _c4j6 / "src/main/java", PARSER, "plain", "")}
check("REQ-505a: name/file_stem/pascal_name rules (@k from 0, -<k> suffix only when job method repeats)",
      ([(n, r["file_stem"]) for n, r in _cu_rows.items()], [(n, r["file_stem"]) for n, r in _c4_rows.items()],
       [_f9a(_c4j6, n)["pascal_name"] for n in _c4_rows]),
      ([("com.example.cu.ReportMain#report@0", "report-main-report"), ("com.example.cu.ReportMain#audit@1", "report-main-audit"),
        ("com.example.cu.ReportMain#settle@2", "report-main-settle")],
       [("com.example.c4j.Cron4jMain#execute@0", "cron4j-main-execute"), ("com.example.c4j.Cron4jMain#run@1", "cron4j-main-run-1"),
        ("com.example.c4j.Cron4jMain#run@2", "cron4j-main-run-2")],
       ["Cron4jMainExecute", "Cron4jMainRun1", "Cron4jMainRun2"]))
check("REQ-516d: rows(project) needs no parser (scan_project only) — light rows for prepare-test-env",
      detect_cron_main.rows(_scan_project(_JCM / "one-shot")),
      [{"name": "com.example.os.ExportMain#export@0", "scheduler": "one_shot", "lifecycle": "terminating", "main": "com.example.os.ExportMain"}])

# REQ-516: F8 등록과 F9 루프가 한 main 에
_r = _f9app(_jmain(_C4J_IMPORTS + "import java.util.concurrent.Executors;\nimport java.util.concurrent.ScheduledExecutorService;\nimport java.util.concurrent.TimeUnit;\n", """        ScheduledExecutorService pool = Executors.newScheduledThreadPool(1);
        pool.scheduleAtFixedRate(Main::tick, 1, 60, TimeUnit.SECONDS);
        Scheduler s = new Scheduler();
        s.schedule("0 3 * * *", new ArcTask());
        s.start();
        System.out.println("mixed sample started");""", """    static void tick() {
        try {
            Db.insert("tick_log");
        } catch (Exception e) {
            e.printStackTrace();
        }
    }
"""), extra=_C4J_EXTRA)
_f8e = _xa(_r, "com.example.f9.Main#main@1", "plain")
_f9e = _f9a(_r, "com.example.f9.Main#execute@0")
check("REQ-516: F8 registration and F9 loop in one main → two entries listing each other as cohabitants",
      ({c["name"]: (c["form"], c["via"]) for c in _f8e["cohabitants"]}, {c["name"]: (c["form"], c["via"]) for c in _f9e["cohabitants"]},
       sorted(s["action"] for s in (_f8e.get("agent") or {}).get("sites") or []), sorted(s["action"] for s in (_f9e.get("agent") or {}).get("sites") or [])),
      ({"com.example.f9.Main#execute@0": ("F9", "agent")}, {"com.example.f9.Main#main@1": ("F8", "agent")},
       ["cron4j_suppress", "fire"], ["cron4j_fire", "suppress"]))

# ─── 4c Task 6 fix round 1 (리뷰 #1~#8, Ruling T6-d·e·f) ───
_fx1 = {
    "rethrow": _hr_app(_EH_LOOP % "try {\n                    work();\n                } catch (Exception e) {\n                    throw new IllegalStateException(e);\n                }"),
}
_r_outer = _f9app(_jmain(_T_IMPORTS, """        try {
            while (true) {
                if (LocalTime.now().truncatedTo(ChronoUnit.MINUTES).equals(LocalTime.of(2, 0))) {
                    work();
                }
                Thread.sleep(1000);
            }
        } catch (Exception e) {
            e.printStackTrace();
        }""", _WORK))
_r_outer2 = _f9app(_jmain(_T_IMPORTS, """        System.out.println("hand rolled sample started");
        try {
            loop();
        } catch (Exception e) {
            e.printStackTrace();
        }""", _WORK + "    static void loop() throws Exception {\n        while (true) {\n%s\n        }\n    }\n" % (_EH_LOOP % "work();")))
check("REQ-536d: catch that rethrows (throw inside catch body) → exception_handling unknown",
      _f9a(_fx1["rethrow"], "com.example.f9.Main#work@0")["job"]["exception_handling"], "unknown")
check("REQ-536d: job inside a try/catch wrapping the whole loop (in the loop method or around the call in main) → unknown",
      (_f9a(_r_outer, "com.example.f9.Main#work@0")["job"]["exception_handling"], _f9a(_r_outer2, "com.example.f9.Main#work@0")["job"]["exception_handling"]),
      ("unknown", "unknown"))
_r = _f9app(_jmain("", """        int code = args.length > 0 ? 4 : 0;
        Db.insert("os_result");
        System.exit(code);"""))
_e = _f9a(_r, _f9names(_r)[0])
check("REQ-516d(T6-d): non-literal System.exit(...) in one_shot → unsupported, config_source_dynamic: one_shot exit code not statically resolvable",
      (_e["scheduler"], _e["generation"], _has(_e, "config_source_dynamic: one_shot exit code not statically resolvable")), ("one_shot", "unsupported", True))
_un = {
    "getenv hour": _hr_app("""            LocalTime now = LocalTime.now().truncatedTo(ChronoUnit.MINUTES);
            if (now.equals(target)) {
                work();
            }
            Thread.sleep(1000);""", body_pre="        LocalTime target = LocalTime.of(Integer.parseInt(System.getenv(\"H\")), 0);\n"),
    "helper target": _hr_app("""            if (LocalTime.now().truncatedTo(ChronoUnit.MINUTES).equals(targetTime())) {
                work();
            }
            Thread.sleep(1000);""", _WORK + "    static LocalTime targetTime() {\n        return LocalTime.of(2, (int) (Math.random() * 3));\n    }\n"),
}
check("REQ-516f: untraceable hand_rolled target → entry kept (target None) with config_source_dynamic: cron/clock source not statically resolvable",
      {k: (lambda e: (e["scheduler"], e["clock"]["target"], e["generation"], _has(e, "config_source_dynamic: cron/clock source not statically resolvable")))(
          _f9a(r, "com.example.f9.Main#work@0")) for k, r in _un.items()},
      {k: ("hand_rolled", None, "unsupported", True) for k in _un})
_r = _f9app(_jmain("", """        try {
            Db.insert("os_result");
        } catch (Exception e) {
            System.exit(2);
        }""", throws=""))
_e = _f9a(_r, _f9names(_r)[0])
check("REQ-516d: main catch-all ending in System.exit(n) → no \"1\": \"uncaught exception\"; exception_handling caught",
      (_e["exit_code"]["mapping"], _e["job"]["exception_handling"]), ({"0": "success", "2": "System.exit(2)"}, "caught"))
_WIN = """            LocalTime t = LocalTime.now();
            if (t.isAfter(LocalTime.of(2, 0)) && t.isBefore(LocalTime.of(2, 5))) {
                work();
            }
            Thread.sleep(%s);"""
_ew_bad, _ew_ok = _f9a(_hr_app(_WIN % "600000"), "com.example.f9.Main#work@0"), _f9a(_hr_app(_WIN % "2000"), "com.example.f9.Main#work@0")
check("REQ-537a(T6-e): compare window with width ≤ loop_sleep_ms → trigger_unavailable: clock poll interval ≥ comparison window; narrower sleep supported",
      (_ew_bad["clock"]["compare"], _has(_ew_bad, "trigger_unavailable: clock poll interval ≥ comparison window"), _ew_ok["generation"], _ew_ok["generation_reasons"]),
      ("window", True, "supported", []))
_hr7 = _copy_fx(_JCM / "hand-rolled")
_iso7 = detect_cron_main.analyze("com.example.hr.HrMain#close@0", _hr7, _hr7 / "src/main/java", PARSER, "plain", "", isolation="lock")
check("REQ-540a(T6-f): --isolation is ignored for cron_main with a warning (isolation fixed by F9 rules)",
      (_iso7["isolation"]["mode"], [w for w in _iso7["warnings"] if "ignored" in w]), ("db_per_test", ["isolation lock ignored for cron_main"]))

# REQ-594a: 4b fixture --list 불변 (골든) — green before and after
_gold6 = _subprocess.run([sys.executable, str(_REPO / "tests" / "forms_golden.py"), "--compare", "inspect"], capture_output=True, text=True, timeout=300)
check("REQ-594a: 4b fixtures --list unchanged (golden)", (_gold6.returncode, "GOLDEN OK inspect" in _gold6.stdout), (0, True))

# ─── 4c Task 7: Spring CronExpression 자체 스케줄링 루프 (REQ-502c) ───
_ce_fx = _REPO / "tests" / "java-cron-main" / "cron-expression"
_rc_ce, _l_ce, _e_ce = _ib("--path", str(_copy_fx(_ce_fx)), "--list", "--no-save")
_ce_rows = _l_ce.get("entry_points") or []
check("REQ-502c: CronExpression loop in spring runtime → one unknown row with form_unknown: spring CronExpression self-scheduling loop",
      [(r.get("kind"), r.get("name"), r.get("runtime"), r.get("form"), r.get("lifecycle"), r.get("generation"), r.get("generation_reasons")) for r in _ce_rows],
      [("cron_main", "com.example.ce.CeMain#purge@0", "spring", "unknown", "resident", "unsupported", ["form_unknown: spring CronExpression self-scheduling loop"])])
check("REQ-502c: --list rc 0 for cron-expression app", (_rc_ce, (_l_ce.get("kinds") or {}).get("cron_main")), (0, 1))
_ce_neg = _copy_fx(_ce_fx)
_ce_src = _ce_neg / "src" / "main" / "java" / "com" / "example" / "ce" / "CeMain.java"
_ce_src.write_text(_ce_src.read_text(encoding="utf-8").replace("while (true) {", "if (true) {"), encoding="utf-8")
_rc_neg, _l_neg, _e_neg = _ib("--path", str(_ce_neg), "--list", "--no-save")
check("REQ-502c: CronExpression without a sleeping loop → no row (rc 2, no entry points)", (_rc_neg, _l_neg.get("entry_points")), (2, []))
_ce_direct = _copy_fx(_ce_fx)
_ce_dsrc = _ce_direct / "src" / "main" / "java" / "com" / "example" / "ce" / "CeMain.java"
_ce_dsrc.write_text(_ce_dsrc.read_text(encoding="utf-8").replace("cron.next(LocalDateTime.now())", 'CronExpression.parse("0 0 2 * * *").next(LocalDateTime.now())'), encoding="utf-8")
_rc_d, _l_d, _e_d = _ib("--path", str(_ce_direct), "--list", "--no-save")
check("REQ-502c: direct CronExpression.parse(..).next(..) chain is recognized too", (_rc_d, [r.get("name") for r in _l_d.get("entry_points") or []]), (0, ["com.example.ce.CeMain#purge@0"]))
_sp_cm = {}
for _spfx in ("spring-batch-plain", "spring-quartz-plain"):
    _rc_s, _l_s, _e_s = _ib("--path", str(_copy_fx(_REPO / "tests" / _spfx)), "--list", "--no-save")
    _sp_cm[_spfx] = (_rc_s, [e["name"] for e in _l_s.get("entry_points") or [] if e.get("kind") == "cron_main"], "cron_main" in (_l_s.get("kinds") or {}))
check("REQ-594a: spring-batch-plain/spring-quartz-plain --list unchanged (no cron_main rows) (green before and after)",
      _sp_cm, {"spring-batch-plain": (0, [], False), "spring-quartz-plain": (0, [], False)})
# fix round 1 #2: 수신 변수 필터 — CronExpression 을 쓰는 spring main 이라도 크론 아닌 객체의 .next() 루프는 행이 아니다
_ce_nc = _copy_fx(_ce_fx)
_ce_ncsrc = _ce_nc / "src" / "main" / "java" / "com" / "example" / "ce" / "CeMain.java"
_ce_ncsrc.write_text(_ce_ncsrc.read_text(encoding="utf-8").replace("cron.next(LocalDateTime.now())", "queue.next(LocalDateTime.now())").replace(
    "CronExpression cron = CronExpression.parse(\"0 0 2 * * *\");", "CronExpression cron = CronExpression.parse(\"0 0 2 * * *\");\n        Feed queue = new Feed();") + "\nclass Feed { java.time.LocalDateTime next(java.time.LocalDateTime t) { return t.plusDays(1); } }\n", encoding="utf-8")
_rc_nc, _l_nc, _e_nc = _ib("--path", str(_ce_nc), "--list", "--no-save")
check("REQ-502c: sleeping loop calling .next() on a non-cron receiver in a CronExpression-using spring main → no row",
      (_rc_nc, _l_nc.get("entry_points")), (2, []))
# fix round 1 #1: spring_rows 가 던져도 --list 는 계속된다(경고 + stderr), F9 안전 래퍼와 같은 원칙
_boom = _subprocess.run([sys.executable, "-c",
                         "import sys; sys.path.insert(0, %r); import runpy\n"
                         "import importlib.util as u\n"
                         "sp = u.spec_from_file_location('ib_cli_boom', %r); m = u.module_from_spec(sp); sys.modules['ib_cli_boom'] = m; sp.loader.exec_module(m)\n"
                         "def boom(project): raise RuntimeError('boom')\n"
                         "m.detect_cron_main.spring_rows = boom\n"
                         "m.main(['--path', %r, '--list', '--no-save'])\n" % (str(_SKILL.parent), str(_SKILL / "cli.py"), str(_copy_fx(_ce_fx)))],
                        capture_output=True, text=True, timeout=300)
check("REQ-502c: raising spring_rows → warning on stderr + in warnings, --list still completes (no traceback)",
      ("Traceback" in _boom.stderr, "spring CronExpression detection failed (RuntimeError: boom)" in _boom.stderr,
       "spring CronExpression detection failed (RuntimeError: boom)" in _boom.stdout),
      (False, True, True))


# ─── Task 8: 크론 라이브러리 버전 판정 소비 (spec §5.4, REQ-516f) ───
from common_lib.runtime_adapters.base import RUNTIME_JSON as _RTJ8  # noqa: E402


def _cu_ver_fx(version=None):
    fx = _copy_fx(_JCM / "cron-utils")
    if version is not None:
        pom = fx / "pom.xml"
        pom.write_text(pom.read_text(encoding="utf-8").replace("<version>9.2.1</version>", "<version>%s</version>" % version), encoding="utf-8")
    return fx


_V8 = "trigger_unavailable: cron library version %s not supported"
_cu8 = _cu_ver_fx("9.1.0")
_hard8, _ext8 = _f9a(_cu8, "com.example.cu.ReportMain#settle@2"), _f9a(_cu8, "com.example.cu.ReportMain#report@0")
check("REQ-516f: hardcoded cron-utils 9.1.0 → trigger_unavailable: cron library version 9.1.0 not supported (once)",
      (_hard8["generation_reasons"].count(_V8 % "9.1.0"), _hard8["generation"]), (1, "unsupported"))
check("REQ-516f (Ruling T8-a): externalized entry whose agent plan suppresses cron-utils 9.1.0 cohabitants → version reason (once, per library)",
      (_ext8["generation_reasons"].count(_V8 % "9.1.0"), _ext8["generation"]), (1, "unsupported"))
_ext8ok = _f9a(_cu_ver_fx("9.2.1"), "com.example.cu.ReportMain#report@0")
check("REQ-516f (Ruling T8-a): supported version → externalized entry with cohabitant suppress has no version reason",
      (any("cron library version" in r for r in _ext8ok["generation_reasons"]), _ext8ok["generation"]), (False, "supported"))
_cu8_rt = _cu_ver_fx("9.2.1")
(_cu8_rt / _RTJ8).parent.mkdir(parents=True, exist_ok=True)
(_cu8_rt / _RTJ8).write_text(_json.dumps({"runtime": "plain", "cron_libs": {"cron-utils": "9.1.0"}}), encoding="utf-8")
check("REQ-516f (Ruling T8-a): measured 9.1.0 gates the externalized entry's cohabitant suppress too",
      _V8 % "9.1.0" in _f9a(_cu8_rt, "com.example.cu.ReportMain#report@0")["generation_reasons"], True)
check("REQ-516f: supported pom version 9.2.1 / 9.2.0 → no version reason",
      [_V8 % v in _f9a(_cu_ver_fx(v), "com.example.cu.ReportMain#settle@2")["generation_reasons"] for v in ("9.2.1", "9.2.0")], [False, False])
_rt8 = _cu_ver_fx()                                   # pom 9.2.1 이지만 runtime.json 이 잰 값(9.1.0)이 이긴다
(_rt8 / _RTJ8).parent.mkdir(parents=True, exist_ok=True)
(_rt8 / _RTJ8).write_text(_json.dumps({"runtime": "plain", "cron_libs": {"cron-utils": "9.1.0"}}), encoding="utf-8")
check("REQ-516f: runtime.json cron_libs wins over pom (measured 9.1.0 beats declared 9.2.1)",
      _V8 % "9.1.0" in _f9a(_rt8, "com.example.cu.ReportMain#settle@2")["generation_reasons"], True)
(_rt8 / _RTJ8).write_text(_json.dumps({"runtime": "plain", "cron_libs": {"cron-utils": "unknown"}}), encoding="utf-8")
check("REQ-516f: runtime.json cron_libs unknown → version unknown not supported (hardcoded entry and the externalized entry suppressing cron-utils cohabitants, Ruling T8-a)",
      (_V8 % "unknown" in _f9a(_rt8, "com.example.cu.ReportMain#settle@2")["generation_reasons"],
       _V8 % "unknown" in _f9a(_rt8, "com.example.cu.ReportMain#report@0")["generation_reasons"]), (True, True))
(_rt8 / _RTJ8).write_text(_json.dumps({"runtime": "plain", "cron_libs": {"cron4j": "2.2.5"}}), encoding="utf-8")
check("REQ-516f: runtime.json without this library's key falls back to the pom declaration (9.2.1 → supported)",
      _V8 % "9.2.1" in _f9a(_rt8, "com.example.cu.ReportMain#settle@2")["generation_reasons"], False)
_nov8 = _cu_ver_fx()
_nov8_pom = _nov8 / "pom.xml"
_nov8_pom.write_text(_re.sub(r"<dependency><groupId>com\.cronutils</groupId>.*?</dependency>", "", _nov8_pom.read_text(encoding="utf-8")), encoding="utf-8")
check("REQ-516f: no runtime.json and no pom declaration → version unknown not supported",
      _V8 % "unknown" in _f9a(_nov8, "com.example.cu.ReportMain#settle@2")["generation_reasons"], True)
_c4j8 = _copy_fx(_JCM / "cron4j")
_c4j8_pom = _c4j8 / "pom.xml"
_c4j8_pom.write_text(_c4j8_pom.read_text(encoding="utf-8").replace("<version>2.2.5</version>", "<version>2.2.4</version>"), encoding="utf-8")
_c4j8_rows = [e for e in detect_cron_main.list_rows(_c4j8, _c4j8 / "src" / "main" / "java", PARSER, "plain", _c4j8_pom.read_text(encoding="utf-8")) if e.get("trigger_kind") == "cron4j.hardcoded"]
check("REQ-516f: hardcoded cron4j 2.2.4 → trigger_unavailable: cron library version 2.2.4 not supported",
      [(_V8 % "2.2.4") in r["generation_reasons"] for r in _c4j8_rows] or None, [True] * len(_c4j8_rows) if _c4j8_rows else "no hardcoded cron4j row")



def _err15(call):
    try:
        return call()
    except Exception as exc:  # noqa: BLE001
        return "%s: %s" % (type(exc).__name__, exc)



# ─── 4d Task 15: 레이아웃 소비자 — module 필드·§4.5 사유·모듈 전체 탐지 (REQ-589a·c, 599a, 594a) ───
detect_plain_batch_15 = _load("detect_plain_batch")
from common_lib import source_layout as _sl15  # noqa: E402
from common_lib.runtime_adapters.base import scan_project as _scan15  # noqa: E402
_BOOT_APP15 = ("package x;\nimport org.springframework.boot.SpringApplication;\nimport org.springframework.boot.autoconfigure.SpringBootApplication;\n"
               "import org.springframework.scheduling.annotation.EnableScheduling;\n@SpringBootApplication\n@EnableScheduling\n"
               "public class App { public static void main(String[] a) { SpringApplication.run(App.class, a); } }\n")
_BOOT_JOB15 = ("package x;\nimport org.springframework.scheduling.annotation.Scheduled;\nimport org.springframework.stereotype.Component;\n"
               "@Component\npublic class Job {\n  @Scheduled(cron = \"0 0 3 * * *\")\n  public void run() { }\n}\n")
_BOOT_POM15 = ("<project><modelVersion>4.0.0</modelVersion><groupId>g</groupId><artifactId>%s</artifactId><version>1</version><packaging>jar</packaging>"
               "<dependencies><dependency><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter</artifactId><version>3.2.5</version></dependency>"
               "</dependencies>%s</project>")


def _app15(files: dict, name="app") -> Path:
    root = Path(tempfile.mkdtemp(prefix="ib-t15-")) / name
    for rel, body in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(body, encoding="utf-8")
    return root


def _list15(root, *extra):
    rc, data, err = _ib("--path", str(root), "--list", "--no-save", *extra)
    return rc, data, err


_mm15 = _copy_fx(_REPO / "tests" / "variants" / "multimodule")
_rc15, _d15, _e15 = _list15(_mm15)
_rows15 = _d15.get("entry_points") or []
check("REQ-589a: --list over synthetic multimodule → entries carry module batch-app/cron-app; common emits none; aggregate none",
      (_rc15, sorted({str(e.get("module")) for e in _rows15}), sorted((e.get("module"), e.get("name")) for e in _rows15 if e.get("name") in ("settleJob", "com.example.mm.cron.Cron4jMain#execute@0")),
       {e.get("module"): (e.get("runtime"), (e.get("runtime_evidence") or {}).get("adapter")) for e in _rows15}, _d15.get("modules"), (_d15.get("build") or {}).get("id")),
      (0, ["batch-app", "cron-app"], [("batch-app", "settleJob"), ("cron-app", "com.example.mm.cron.Cron4jMain#execute@0")],
       {"batch-app": ("spring", "spring5"), "cron-app": ("plain", "plain_java17")}, [".", "common", "batch-app", "cron-app"], "maven"))
_rc15m, _d15m, _e15m = _list15(_mm15, "--module", "cron-app")
check("REQ-589a: --list --module cron-app scans only that module",
      (_rc15m, sorted({str(e.get("module")) for e in _d15m.get("entry_points") or []})), (0, ["cron-app"]))

_mvn15 = _app15({"pom.xml": _BOOT_POM15 % ("app", "<build><sourceDirectory>src/java</sourceDirectory><resources><resource><directory>src/res</directory></resource></resources></build>"),
                 "src/java/x/App.java": _BOOT_APP15, "src/java/x/Job.java": _BOOT_JOB15, "src/res/application.properties": "app.x=1\n"})
_gr15 = _app15({"settings.gradle": "rootProject.name = 'gapp'\n",
                "build.gradle": "plugins {\n  id 'java'\n  id 'org.springframework.boot' version '3.2.5'\n}\nsourceSets {\n  main {\n    java { srcDirs = ['src/java'] }\n    resources { srcDirs = ['src/res'] }\n  }\n}\n",
                "src/java/x/App.java": _BOOT_APP15, "src/java/x/Job.java": _BOOT_JOB15})
_found15 = []
for _r15 in (_mvn15, _gr15):
    _rc, _d, _e = _list15(_r15)
    _found15.append((_rc, sorted((e.get("module"), e.get("name"), e.get("runtime")) for e in _d.get("entry_points") or [] if e.get("kind") == "scheduled_method")))
check("REQ-589c: entries found under <sourceDirectory>src/java (maven) and srcDirs (gradle)",
      _found15, [(0, [(".", "x.Job#run", "boot")])] * 2)

_dup15 = _app15({"pom.xml": "<project><modelVersion>4.0.0</modelVersion><groupId>g</groupId><artifactId>root</artifactId><version>1</version><packaging>pom</packaging>"
                            "<modules><module>a</module><module>b</module></modules></project>",
                 "a/pom.xml": _BOOT_POM15 % ("a", ""), "b/pom.xml": _BOOT_POM15 % ("b", ""),
                 "a/src/main/java/x/App.java": _BOOT_APP15, "a/src/main/java/x/Job.java": _BOOT_JOB15,
                 "b/src/main/java/x/App.java": _BOOT_APP15, "b/src/main/java/x/Job.java": _BOOT_JOB15})
_rc, _d, _e = _list15(_dup15)
check("REQ-589a: duplicate FQN in two modules → \"<module>:<name>\" + warning entry_name_qualified",
      (_rc, sorted((e.get("module"), e.get("name")) for e in _d.get("entry_points") or [] if e.get("kind") == "scheduled_method"),
       [w for w in _d.get("warnings") or [] if str(w).startswith("entry_name_qualified:")]),
      (0, [("a", "a:x.Job#run"), ("b", "b:x.Job#run")], ["entry_name_qualified: x.Job#run in a, b"]))
_rc, _dq, _e = _ib("--path", str(_dup15), "--scheduled", "b:x.Job#run", "--no-save")
check("REQ-589a: qualified selector b:x.Job#run analyses module b only", (_rc, _dq.get("module"), _dq.get("name")), (0, "b", "b:x.Job#run"))

# Task 19: Ant 어댑터가 실제 build 파일 모델로 소스 루트를 정하므로(임시 "src" 폴백 제거) <javac srcdir="src">·<jar> 가 있는 build 파일을 쓴다
_ant15 = _app15({"build.xml": "<project name=\"legacy\" default=\"jar\"><target name=\"compile\"><javac srcdir=\"src\" destdir=\"build/classes\"/></target>"
                              "<target name=\"jar\" depends=\"compile\"><jar destfile=\"build/legacy.jar\"/></target></project>\n",
                 "src/x/App.java": _BOOT_APP15, "src/x/Job.java": _BOOT_JOB15})
_rc, _d, _e = _list15(_ant15)
_arow = next((e for e in _d.get("entry_points") or [] if e.get("name") == "x.Job#run"), {})
check("REQ-599a: boot runtime + ant build → generation unsupported with \"build_unsupported: boot app requires maven or gradle (ant)\"",
      (_rc, _arow.get("runtime"), _arow.get("generation"), "build_unsupported: boot app requires maven or gradle (ant)" in (_arow.get("generation_reasons") or []),
       (_d.get("build") or {}).get("id")),
      (0, "boot", "unsupported", True, "ant"))
_rc, _ds, _e = _ib("--path", str(_ant15), "--scheduled", "x.Job#run", "--no-save")
check("REQ-599a: boot + ant → single-entry analysis carries the same reason (F6 entry, spec §4.5)",
      (_rc, _ds.get("generation"), "build_unsupported: boot app requires maven or gradle (ant)" in (_ds.get("generation_reasons") or [])), (0, "unsupported", True))

_jq15 = _copy_fx(_REPO / "tests" / "java-quartz")
_rc, _d, _e = _list15(_jq15)
_gold15 = _json.loads((_REPO / "tests/golden/forms-baseline/java-quartz/inspect.json").read_text(encoding="utf-8"))["list"]


def _norm15(obj, root):
    text = _json.dumps(obj, ensure_ascii=False, sort_keys=True)
    for needle, token in ((str(root.resolve()), "<ROOT>"), (str(root), "<ROOT>"), (str(Path.home()), "<HOME>")):
        text = text.replace(needle, token)
    return _json.loads(text)


_cur15 = _norm15({"entry_points": [{k: v for k, v in r.items() if not (k == "module" and v == ".")} for r in _d.get("entry_points") or []],
                  "kinds": _d.get("kinds"), "warnings": _d.get("warnings")}, _jq15)
check("REQ-594a: single-module fixtures --list unchanged except module \".\" (green before and after)",
      (_rc, sorted({str(r.get("module")) for r in _d.get("entry_points") or []} - {"None", "."}), _cur15 == _gold15), (0, [], True))


def _relocate15(src, java_to, res_to):
    d = _copy_fx(src)
    (d / java_to).parent.mkdir(parents=True, exist_ok=True)
    _shutil.move(str(d / "src/main/java"), str(d / java_to))
    if (d / "src/main/resources").is_dir():
        (d / res_to).parent.mkdir(parents=True, exist_ok=True)
        _shutil.move(str(d / "src/main/resources"), str(d / res_to))
    lay = _sl15.single_module("maven", d, d.name, source_roots=(java_to,), resource_roots=(res_to,))
    return d, d / java_to, _scan15(d, lay, lay.modules[0])


def _names15(rows):
    return sorted(r.get("name") for r in rows)


_det15, _none15 = [], []
for _java, _res in (("src/java", "src/res"), ("src", "conf")):
    _sbp, _sbp_src, _sbp_p = _relocate15(_REPO / "tests/spring-batch-plain", _java, _res)
    _x = detect_plain_batch_15.xml_rows(_sbp_p)
    _cu, _cu_src, _cu_p = _relocate15(_JCM / "cron-utils", _java, _res)
    _jqr, _jq_src, _jq_p = _relocate15(_REPO / "tests/java-quartz", _java, _res)
    _jx, _jx_src, _jx_p = _relocate15(_REPO / "tests/java-executor", _java, _res)
    _ss, _ss_src, _ss_p = _relocate15(_REPO / "tests/springboot-scheduled", _java, _res)
    _det15.append((
        [(r["name"], Path(r["source_file"]).parent.parent == _sbp / _res) for r in _x],
        _err15(lambda: _names15(detect_cron_main.list_rows(_cu, _cu_src, PARSER, "plain", "", project=_cu_p))),
        _err15(lambda: _names15(detect_quartz_plain.rows(_jqr, _jq_src, PARSER, "plain", "", proj=_jq_p))),
        _err15(lambda: _names15(detect_executor.rows(_jx, _jx_src, PARSER, "plain", "", proj=_jx_p))),
        _err15(lambda: sorted(detect_sched._load_props(_ss, project=_ss_p).items()))))
_det_ref15 = (_names15(detect_cron_main.list_rows(_JCM / "cron-utils", _JCM / "cron-utils/src/main/java", PARSER, "plain", "")),
              _names15(detect_quartz_plain.rows(_REPO / "tests/java-quartz", _REPO / "tests/java-quartz/src/main/java", PARSER, "plain", "")),
              _names15(detect_executor.rows(_REPO / "tests/java-executor", _REPO / "tests/java-executor/src/main/java", PARSER, "plain", "")),
              sorted(detect_sched._load_props(_REPO / "tests/springboot-scheduled").items()))
_xml_ref15 = [(r["name"], Path(r["source_file"]).parent.parent == _REPO / "tests/spring-batch-plain/src/main/resources")
              for r in detect_plain_batch_15.xml_rows(_scan15(_REPO / "tests/spring-batch-plain"))]
check("REQ-589c: detect_plain_batch.xml_rows / detect_cron_main / detect_quartz_plain / detect_executor / detect_sched find jobs, props and XML under src/java + src/res (project.source_roots/resource_roots) and under src + conf (legacy-ant shape); project=None keeps src/main/*",
      _det15, [(_xml_ref15,) + _det_ref15] * 2)
check("REQ-589c: project=None keeps src/main/* (detect_plain_batch / detect_cron_main / detect_quartz_plain / detect_executor / detect_sched non-empty) (green before and after)",
      (bool(_xml_ref15), all(bool(x) for x in _det_ref15), [n for n, _ in _xml_ref15], all(ok for _, ok in _xml_ref15)), (True, True, ["archiveJob"], True))

_m8 = _copy_fx(_REPO / "tests" / "variants" / "multimodule")
(_m8 / ".bbtg/artifacts/test-env").mkdir(parents=True, exist_ok=True)
(_m8 / ".bbtg/artifacts/test-env/runtime.json").write_text(_json.dumps({"runtime": "spring", "strategy": "copy_dependencies",
                                                                         "jar": "batch-app/target/batch-app-1.0.0-SNAPSHOT.jar", "lib_dir": "batch-app/target/bbtg-lib"}), encoding="utf-8")
_rc, _dj8, _e8 = _ib("--path", str(_m8), "--module", "batch-app", "--job", "settleJob")
check("REQ-589a: inspect-batch --path <root> --module batch-app reads <root>/.bbtg/artifacts/test-env/runtime.json and writes batch-map under <root>/.bbtg (not <root>/batch-app/.bbtg)",
      (_rc, _dj8.get("module"), (_dj8.get("classpath") or {}).get("strategy"), (_m8 / ".bbtg/artifacts/batch-map" / ((_dj8.get("file_stem") or "?") + ".json")).is_file(),
       (_m8 / "batch-app/.bbtg").exists()),
      (0, "batch-app", "copy_dependencies", True, False))



# ─── 4d Task 15 fix round 1: 둘째 소스 루트의 진입점 단일 분석, Ant 임시 사유 ───
_g2 = _copy_fx(_REPO / "tests" / "spring-batch-plain")
(_g2 / "pom.xml").unlink()
for _n in ("build.gradle", "settings.gradle"):
    _shutil.copy(_REPO / "tests/variants/gradle-batch-plain" / _n, _g2 / _n)
with open(_g2 / "build.gradle", "a", encoding="utf-8") as _fh:
    _fh.write("\nsourceSets {\n  main {\n    java { srcDirs = ['src/main/java', 'src/extra/java'] }\n  }\n}\n")
(_g2 / "src/extra/java/com/example/plain/config").mkdir(parents=True)
_shutil.move(str(_g2 / "src/main/java/com/example/plain/config/LegacyJobConfig.java"), str(_g2 / "src/extra/java/com/example/plain/config/LegacyJobConfig.java"))
_rcl, _dl, _el = _ib("--path", str(_g2), "--list", "--no-save")
_rcj, _dj2, _ej2 = _ib("--path", str(_g2), "--job", "legacyExport", "--no-save")
_bs2 = _app15({"settings.gradle": "rootProject.name = 'g2'\n",
               "build.gradle": "plugins {\n  id 'java'\n  id 'org.springframework.boot' version '3.2.5'\n}\nsourceSets {\n  main {\n    java { srcDirs = ['src/main/java', 'src/extra/java'] }\n  }\n}\n",
               "src/main/java/x/App.java": _BOOT_APP15, "src/extra/java/x/Job.java": _BOOT_JOB15})
_rcs, _ds2, _es2 = _ib("--path", str(_bs2), "--scheduled", "x.Job#run", "--no-save")
check("REQ-589c: entry listed from a second srcDir is analysable — --job legacyExport (gradle srcDirs src/main/java + src/extra/java) and --scheduled x.Job#run",
      (_rcl, "legacyExport" in {e.get("name") for e in _dl.get("entry_points") or []}, _rcj, _dj2.get("name"), _ej2.strip()[:80],
       _rcs, _ds2.get("name"), _ds2.get("module")),
      (0, True, 0, "legacyExport", "", 0, "x.Job#run", "."))

_la = _copy_fx(_REPO / "tests" / "variants" / "legacy-ant")
_rca, _da, _ea = _ib("--path", str(_la), "--list", "--no-save")
check("REQ-597a: inspect --list on legacy-ant → Ant adapter layout (src, no layout_fallback), plain_java17, no build_unsupported: reason (Task 19 — interim gone)",
      (_rca, bool(_da.get("entry_points")), sorted({e.get("module") for e in _da.get("entry_points") or []}),
       sorted({(e.get("runtime"), (e.get("runtime_evidence") or {}).get("adapter")) for e in _da.get("entry_points") or []}),
       [r for e in _da.get("entry_points") or [] for r in e.get("generation_reasons") or [] if str(r).startswith("build_unsupported:")],
       [w for w in _da.get("warnings") or [] if str(w).startswith("layout_fallback:")]),
      (0, True, ["."], [("plain", "plain_java17")], [], []))


# ─── 4d Task 20: Eclipse 어댑터 레이아웃 + 레이아웃 사유의 fail closed 탐지 + 도구 JDK 사유 (REQ-598c·597c·600b, E2E-V7) ───
_ECL_JARS20 = ["spring-context-5.3.39.jar", "spring-beans-5.3.39.jar", "spring-core-5.3.39.jar", "spring-jdbc-5.3.39.jar", "spring-tx-5.3.39.jar",
               "spring-aop-5.3.39.jar", "spring-expression-5.3.39.jar", "spring-batch-core-4.3.10.jar", "spring-batch-infrastructure-4.3.10.jar",
               "spring-retry-1.3.4.jar", "mysql-connector-j-8.0.33.jar", "slf4j-api-1.7.36.jar", "slf4j-simple-1.7.36.jar", "commons-logging-1.2.jar",
               "micrometer-core-1.9.17.jar", "jackson-databind-2.11.4.jar", "jackson-core-2.11.4.jar", "jackson-annotations-2.11.4.jar", "javax.batch-api-1.0.jar", "HdrHistogram-2.1.12.jar", "LatencyUtils-2.0.3.jar"]   # 4d Task 23: Batch 4.3 런타임 클로저 (fixture lib.txt)
_le20 = _copy_fx(_REPO / "tests" / "variants" / "legacy-eclipse")
(_le20 / "lib").mkdir(exist_ok=True)
for _j20 in _ECL_JARS20:
    (_le20 / "lib" / _j20).write_bytes(b"")
_rce20, _de20, _ee20 = _ib("--path", str(_le20), "--list", "--no-save")
check("REQ-598a: legacy-eclipse (spring runtime) lists OneShotMain one_shot as F9 terminating (Task 20 fix 1 — F9 in spring, one_shot only)",
      sorted((e.get("name"), e.get("form"), e.get("lifecycle"), e.get("scheduler")) for e in _de20.get("entry_points") or [] if e.get("kind") == "cron_main"),
      [("com.example.eclipse.OneShotMain#oneShot@0", "F9", "terminating", "one_shot")])
check("REQ-598a: inspect --list on legacy-eclipse → Eclipse adapter layout (src, no layout_fallback), spring5, no build_unsupported: reason (Task 20 — interim gone)",
      (_rce20, "exportJob" in {e.get("name") for e in _de20.get("entry_points") or []},
       sorted({(e.get("runtime"), (e.get("runtime_evidence") or {}).get("adapter")) for e in _de20.get("entry_points") or []}),
       [r for e in _de20.get("entry_points") or [] for r in e.get("generation_reasons") or [] if str(r).startswith("build_unsupported:")],
       [w for w in _de20.get("warnings") or [] if str(w).startswith("layout_fallback:")]),
      (0, True, [("spring", "spring5")], [], []))
_cpf20 = _le20 / ".classpath"
_cpf20.write_text(_cpf20.read_text(encoding="utf-8").replace('\t<classpathentry kind="output" path="bin"/>',
                                                            '\t<classpathentry kind="var" path="MYLIB/extra.jar"/>\n\t<classpathentry kind="output" path="bin"/>'),
                  encoding="utf-8")
_rcv20, _dv20, _ev20 = _ib("--path", str(_le20), "--list", "--no-save")
_mylib20 = Path(tempfile.mkdtemp(prefix="ib-mylib-"))
(_mylib20 / "extra.jar").write_bytes(b"")
_rcw20, _dw20, _ew20 = _ib("--path", str(_le20), "--list", "--no-save", "--eclipse-var", "MYLIB=%s" % _mylib20)
check("REQ-598c: unresolved .classpath var → entries under the Eclipse source root still listed, every one carries build_unsupported: eclipse classpath variable MYLIB (fail closed); --eclipse-var MYLIB=<dir> → no build_unsupported:",
      (_rcv20, "exportJob" in {e.get("name") for e in _dv20.get("entry_points") or []},
       all("build_unsupported: eclipse classpath variable MYLIB" in (e.get("generation_reasons") or []) for e in _dv20.get("entry_points") or []),
       _rcw20, bool(_dw20.get("entry_points")),
       [r for e in _dw20.get("entry_points") or [] for r in e.get("generation_reasons") or [] if str(r).startswith("build_unsupported:")]),
      (0, True, True, 0, True, []))
_amb20 = _copy_fx(_REPO / "tests" / "variants" / "legacy-ant")
_bx20 = _amb20 / "build.xml"
_bx20.write_text(_bx20.read_text(encoding="utf-8").replace(' default="jar"', "").replace(
    "</project>", '    <target name="jar2" depends="compile">\n        <jar destfile="${build.dir}/legacy-ant-2.jar" basedir="${build.dir}/classes"/>\n    </target>\n</project>'),
    encoding="utf-8")
_rca20, _da20, _ea20 = _ib("--path", str(_amb20), "--list", "--no-save")
check("REQ-597c: ant layout reason (target ambiguous) → entries under the Ant default source root src still listed with build_unsupported: ant target ambiguous (candidates: jar, jar2; use --ant-target) (E2E-V7)",
      (_rca20, bool(_da20.get("entry_points")),
       all("build_unsupported: ant target ambiguous (candidates: jar, jar2; use --ant-target)" in (e.get("generation_reasons") or [])
           for e in _da20.get("entry_points") or [])),
      (0, True, True))
_j11_20 = Path(__import__('os').environ.get("BBTG_JDK11_HOME") or ((Path(__import__("os").environ.get("BBTG_JVM_DIR") or (Path.home() / "Library/Java/JavaVirtualMachines"))) / "corretto-11.0.20/Contents/Home"))
if (_j11_20 / "bin" / "javac").exists():
    _rct20, _dt20, _et20 = _ib("--path", str(_copy_fx(_REPO / "tests" / "variants" / "legacy-ant")), "--list", "--no-save", "--tool-java-home", str(_j11_20))
    check("REQ-600b: inspect --list on legacy-ant with --tool-java-home <JDK 11> → every entry carries build_unsupported: tool JDK 11 < required 17 (use --tool-java-home) (E2E-V7)",
          (_rct20, bool(_dt20.get("entry_points")),
           all("build_unsupported: tool JDK 11 < required 17 (use --tool-java-home)" in (e.get("generation_reasons") or []) for e in _dt20.get("entry_points") or [])),
          (0, True, True))
else:
    print("  SKIP  REQ-600b: inspect tool JDK 11 — JDK 11 없음 (BBTG_JDK11_HOME)")

# ─── 4d Task 23 (carry): 결정적 시계 BBTG_FIXED_NOW — detect_quartz_plain._now/_fires_soon 이 벽시계 대신 고정 시각을 쓴다.
# 원인: java-quartz heartbeat cron 0 0 4 * * ? 가 04:00 UTC 전후 guard 창(150초)에 들면 cohabitant 통제 불가 → agent none 으로 골든이 흔들렸다.
import os as _os23
from datetime import datetime as _dt23, timezone as _tz23
_saved23 = _os23.environ.get("BBTG_FIXED_NOW")
_job23 = {"trigger": {"type": "cron", "cron": "0 0 4 * * ?"}}
try:
    _os23.environ["BBTG_FIXED_NOW"] = "2026-01-01T03:59:00Z"
    _near23 = (detect_quartz_plain._now(), detect_quartz_plain._fires_soon(_job23, 150))
    _os23.environ["BBTG_FIXED_NOW"] = "2026-01-01T12:00:00Z"
    _far23 = (detect_quartz_plain._now(), detect_quartz_plain._fires_soon(_job23, 150))
    _os23.environ["BBTG_FIXED_NOW"] = "not-a-time"
    try:
        detect_quartz_plain._now()
        _bad23 = "no error"
    except ValueError as _exc23:
        _bad23 = "BBTG_FIXED_NOW" in str(_exc23)
    _os23.environ.pop("BBTG_FIXED_NOW", None)
    _wall23 = abs((detect_quartz_plain._now() - _dt23.now(_tz23.utc)).total_seconds()) < 5
finally:
    if _saved23 is None:
        _os23.environ.pop("BBTG_FIXED_NOW", None)
    else:
        _os23.environ["BBTG_FIXED_NOW"] = _saved23
check("REQ-594a: BBTG_FIXED_NOW pins detect_quartz_plain._now (03:59Z → 04:00 cron fires soon; 12:00Z → not), malformed → ValueError naming the env, unset → wall clock",
      (_near23, _far23, _bad23, _wall23),
      ((_dt23(2026, 1, 1, 3, 59, tzinfo=_tz23.utc), True), (_dt23(2026, 1, 1, 12, 0, tzinfo=_tz23.utc), False), True, True))
_rt_src23 = (_REPO / "tests" / "run_tests.py").read_text(encoding="utf-8")
_fg_src23 = (_REPO / "tests" / "forms_golden.py").read_text(encoding="utf-8")
check("REQ-594a: tests/run_tests.py and tests/forms_golden.py set BBTG_FIXED_NOW for inspect-batch golden runs",
      ('os.environ.setdefault("BBTG_FIXED_NOW"' in _rt_src23, 'os.environ.setdefault("BBTG_FIXED_NOW"' in _fg_src23), (True, True))

# ─── 4d Task 23: Boot batch_job launch.property 는 선택된 런타임 어댑터의 job_launch_args 를 따른다 (spec D6·§7 Boot2Adapter) ───
# Boot 2 는 --spring.batch.job.names (Boot 2.7 에 spring.batch.job.name 키가 없다 — job.enabled=true 면 모든 Job 이 돈다). Boot 3 은 그대로 job.name.
_lp23 = {}
for _fx23 in (_REPO / "tests" / "variants" / "springboot2-batch", _REPO / "tests" / "springboot-batch"):
    _rc23, _d23, _e23 = _ib("--path", str(_copy_fx(_fx23)), "--job", "settlementJob", "--no-save")
    _lp23[_fx23.name] = (_rc23, (_d23.get("launch") or {}).get("property"), (_d23.get("runtime_evidence") or {}).get("adapter"))
check("REQ-586a: inspect-batch --job on Boot 2 → launch.property spring.batch.job.names (adapter boot2); Boot 3 keeps spring.batch.job.name (green before and after)",
      _lp23, {"springboot2-batch": (0, "spring.batch.job.names", "boot2"), "springboot-batch": (0, "spring.batch.job.name", "boot3")})

# ─── 4d Task 23 (E2E-V5 재현): cron4j 작업이 바깥 클래스 안의 static 중첩 클래스(legacy-ant CronMain.NightlyTask)여도 작업 본문을 찾는다 ───
_la23 = _copy_fx(_REPO / "tests" / "variants" / "legacy-ant")
_rows23 = _rows(_la23)
_cm23 = {n: [r for r in (e.get("generation_reasons") or []) if "not found in sources" in r or "no observable effect" in r]
         for n, e in _rows23.items() if n.startswith("com.example.legacy.CronMain#")}
check("REQ-597a: legacy-ant CronMain cron4j tasks declared as nested static classes (NightlyTask/AuditTask) resolve — no 'task class … not found' / 'no observable effect' reasons",
      _cm23, {"com.example.legacy.CronMain#execute@0": [], "com.example.legacy.CronMain#execute@1": []})   # 엔트리 이름 = 작업 메서드 (Cron4jMain#execute@0 과 같은 규칙)

# ─── 4d Task 23 (E2E-V5 재현): bbtg agent 는 사이트를 호출 프레임의 소스 줄로 찾는다 — Ant <javac> 기본(debug 꺼짐)은 줄 번호가 없어
# agent 가 조용히 아무것도 하지 않고 readiness 시한 초과로 끝났다. 판정 단계에서 agent 경로 엔트리를 사유로 막는다(fail closed, spec §1.4)
_LINE23 = ("trigger_unavailable: ant <javac> compiles without line numbers (debug off or debuglevel without lines) — bbtg agent sites are matched by "
           "source line; set debug=\"true\" on <javac>")
_dbg23 = {}
for _mode23 in ("off", "on"):
    _ad23 = _copy_fx(_REPO / "tests" / "variants" / "legacy-ant")
    _bx23 = _ad23 / "build.xml"
    _txt23 = _bx23.read_text(encoding="utf-8").replace(' debug="true"', "")
    if _mode23 == "on":
        _txt23 = _txt23.replace("<javac ", '<javac debug="true" ', 1)
    _bx23.write_text(_txt23, encoding="utf-8")
    _dbg23[_mode23] = {n: _LINE23 in (e.get("generation_reasons") or []) for n, e in _rows(_ad23).items()}
check("REQ-597a: ant <javac> without debug=\"true\" → agent-path entries (TimerMain Timer, CronMain cron4j) carry the line-number reason; debug=\"true\" → none",
      _dbg23, {"off": {"com.example.legacy.TimerMain#main@1": True, "com.example.legacy.CronMain#execute@0": True, "com.example.legacy.CronMain#execute@1": True},
               "on": {"com.example.legacy.TimerMain#main@1": False, "com.example.legacy.CronMain#execute@0": False, "com.example.legacy.CronMain#execute@1": False}})

# ─── 4d Task 23 fix round 1 (M1·M2): 줄 번호 판정의 debuglevel·compilerarg -g, 그리고 예상 밖 예외는 fail closed ───
def _lines23(edit):
    d = _copy_fx(_REPO / "tests" / "variants" / "legacy-ant")
    bx = d / "build.xml"
    bx.write_text(edit(bx.read_text(encoding="utf-8")), encoding="utf-8")
    return sorted({_LINE23 in (e.get("generation_reasons") or []) for e in _rows(d).values()})
_JAVAC23 = '<javac srcdir="${src.dir}" destdir="${build.dir}/classes" release="8" debug="true" classpathref="cp" includeantruntime="false"/>'
check("REQ-597a(fix M2): debug=\"true\" debuglevel=\"source\" → no-lines reason; debuglevel=\"lines,source\" → none; debug off + <compilerarg value=\"-g\"/> → none; "
      "<compilerarg value=\"-g:source,lines\"/> → none; <compilerarg value=\"-g:none\"/> with debug=\"true\" → reason",
      [_lines23(lambda s: s.replace(' debug="true"', ' debug="true" debuglevel="source"')),
       _lines23(lambda s: s.replace(' debug="true"', ' debug="true" debuglevel="lines,source"')),
       _lines23(lambda s: s.replace(_JAVAC23, _JAVAC23.replace(' debug="true"', "").replace("/>", '><compilerarg value="-g"/></javac>'))),
       _lines23(lambda s: s.replace(_JAVAC23, _JAVAC23.replace(' debug="true"', "").replace("/>", '><compilerarg value="-g:source,lines"/></javac>'))),
       _lines23(lambda s: s.replace(_JAVAC23, _JAVAC23.replace("/>", '><compilerarg value="-g:none"/></javac>')))],
      [[True], [False], [False], [False], [True]])
_spec23m = importlib.util.spec_from_file_location("ib_cli_m1", _SKILL / "cli.py")
_cli23m = importlib.util.module_from_spec(_spec23m)
_spec23m.loader.exec_module(_cli23m)
from common_lib.build_adapters import ant as _ant23m  # noqa: E402
from common_lib.build_adapters.base import BuildUnsupported as _BU23m  # noqa: E402
_saved23m = _ant23m.AntAdapter.line_numbers
try:
    def _boom23(self, root, opts):
        raise RuntimeError("unexpected")
    _ant23m.AntAdapter.line_numbers = _boom23
    _r_boom = _cli23m._ant_line_reason("ant", Path("/x"), None)
    def _bu23(self, root, opts):
        raise _BU23m("build_unsupported: ant build file unreadable: build.xml")
    _ant23m.AntAdapter.line_numbers = _bu23
    _r_bu = _cli23m._ant_line_reason("ant", Path("/x"), None)
finally:
    _ant23m.AntAdapter.line_numbers = _saved23m
check("REQ-597a(fix M1, final-fix m-2): _ant_line_reason — unexpected exception → no-lines reason + ' (internal: <type>)' (fail closed, prefix kept); BuildUnsupported → None (layout_reason reports it); non-ant → None",
      (_r_boom == _cli23m.ANT_NO_LINES + " (internal: RuntimeError)", _r_bu, _cli23m._ant_line_reason("maven", Path("/x"), None), _cli23m.ANT_NO_LINES == _LINE23), (True, None, None, True))
_src23m = (_SKILL / "cli.py").read_text(encoding="utf-8")
check("REQ-597a(fix M2c): _list computes the ant line-number reason once per scope (not per entry)",
      ("_ant_line_reason(build_id, root, opts))" in _src23m.split("def _list(", 1)[1].split("\ndef ", 1)[0].split("for e in", 1)[-1]), False)

ok = sum(1 for r in _results if r[1])
total = len(_results)
for name, passed, actual, expected in _results:
    if not passed:
        print("  ❌ %s\n     actual:   %r\n     expected: %r" % (name, actual, expected))
print("inspect-batch selftest: %d/%d passed" % (ok, total))
sys.exit(0 if ok == total else 1)
