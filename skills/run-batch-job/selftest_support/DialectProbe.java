import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.Statement;

/**
 * BatchMeta.dialect·BatchLauncher.metaRecordedSql 검증용 프로브 (selftest 전용, H2 필요). BatchMeta 와 같은(기본) 패키지에서 컴파일된다.
 * H2 합성 테이블: PARAMETER_NAME(5.x) · KEY_NAME(4.x, 소문자 식별자 — PostgreSQL 흉내) · 둘 다 없음.
 */
public class DialectProbe {
    static final String USER = "sa";

    static void exec(String url, String... sql) throws Exception {
        try (Connection c = DriverManager.getConnection(url, USER, ""); Statement s = c.createStatement()) {
            for (String q : sql) s.execute(q);
        }
    }

    static String dialectOf(String url) throws Exception {
        try (Connection c = DriverManager.getConnection(url, USER, "")) {
            return BatchMeta.dialect(c).name();
        } catch (AssertionError e) {
            return "ERR:" + e.getMessage();
        }
    }

    public static void main(String[] args) throws Exception {
        String u5 = "jdbc:h2:mem:d5;DB_CLOSE_DELAY=-1";
        String u4 = "jdbc:h2:mem:d4;DB_CLOSE_DELAY=-1";
        String uN = "jdbc:h2:mem:dn;DB_CLOSE_DELAY=-1";
        exec(u5, "CREATE TABLE BATCH_JOB_EXECUTION_PARAMS (JOB_EXECUTION_ID BIGINT, PARAMETER_NAME VARCHAR(100), PARAMETER_VALUE VARCHAR(2500), IDENTIFYING CHAR(1))");
        // 4.x — 소문자 식별자(PostgreSQL 흉내). 조회 SQL 은 대문자 이름이므로 H2 는 DATABASE_TO_UPPER=false 가 아니면 못 찾는다 → 4.x 조회 검증은 아래 대문자 DB(u4u)로 한다
        exec(u4, "CREATE TABLE \"batch_job_execution_params\" (\"job_execution_id\" BIGINT, \"key_name\" VARCHAR(100), \"type_cd\" VARCHAR(6), \"string_val\" VARCHAR(250), \"identifying\" CHAR(1))");
        exec(uN, "CREATE TABLE BATCH_JOB_EXECUTION_PARAMS (JOB_EXECUTION_ID BIGINT, SOMETHING VARCHAR(10))");
        System.out.println("D5:" + dialectOf(u5));
        System.out.println("D4:" + dialectOf(u4));
        System.out.println("DN:" + dialectOf(uN));

        // BATCH4 조회: KEY_NAME/STRING_VAL 로 tid 행을 찾는다 (BatchMeta.findExecutionByParam + BatchLauncher.metaRecordedSql)
        String u4u = "jdbc:h2:mem:d4u;DB_CLOSE_DELAY=-1";
        MetaProbe.ddl(u4u, false);
        exec(u4u, "DROP TABLE BATCH_JOB_EXECUTION_PARAMS",
                "CREATE TABLE BATCH_JOB_EXECUTION_PARAMS (JOB_EXECUTION_ID BIGINT NOT NULL, TYPE_CD VARCHAR(6) NOT NULL, KEY_NAME VARCHAR(100) NOT NULL,"
                        + " STRING_VAL VARCHAR(250), DATE_VAL TIMESTAMP, LONG_VAL BIGINT, DOUBLE_VAL DOUBLE PRECISION, IDENTIFYING CHAR(1) NOT NULL)",
                "INSERT INTO BATCH_JOB_INSTANCE VALUES (1, 0, 'jobA', 'k1')",
                "INSERT INTO BATCH_JOB_EXECUTION VALUES (1, 0, 1, 'COMPLETED', 'COMPLETED', '')",
                "INSERT INTO BATCH_JOB_EXECUTION_PARAMS (JOB_EXECUTION_ID, TYPE_CD, KEY_NAME, STRING_VAL, IDENTIFYING) VALUES (1, 'STRING', 'bbtg.tid', 'T4', 'Y')",
                "INSERT INTO BATCH_STEP_EXECUTION VALUES (1, 0, 'step1', 1, 'COMPLETED', 7, 0, 7, 0, 0, 0, 1, 0)");
        System.setProperty("test.db.url", u4u);
        System.setProperty("test.db.user", USER);
        System.setProperty("test.db.password", "");
        BatchMeta.Execution e = BatchMeta.findExecutionByParam("jobA", "bbtg.tid", "T4");
        System.out.println("Q4:" + ("COMPLETED".equals(e.status()) && e.step("step1").readCount() == 7 ? "OK" : "BAD"));
        try (Connection c = DriverManager.getConnection(u4u, USER, "")) {
            System.out.println("L4:" + BatchMeta.paramsLookupSql(c).contains("P.KEY_NAME = ? AND P.STRING_VAL = ?"));
            System.out.println("LR4:" + BatchLauncher.metaRecorded("T4") + "/" + BatchLauncher.metaRecorded("NOPE"));
        }
    }
}
