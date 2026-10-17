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

ok = sum(1 for r in _results if r[1])
total = len(_results)
for name, passed, actual, expected in _results:
    if not passed:
        print("  ❌ %s\n     actual:   %r\n     expected: %r" % (name, actual, expected))
print("inspect-batch selftest: %d/%d passed" % (ok, total))
sys.exit(0 if ok == total else 1)
