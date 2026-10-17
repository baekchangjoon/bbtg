import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.Statement;

/**
 * BatchMeta 검증용 프로브 (selftest 전용, H2 필요). BatchMeta 와 같은(기본) 패키지에서 컴파일된다.
 * 5.x 스키마와 6.x 합성 스키마(5.x 와 동일 컬럼 + VERSION)를 각각 별도 인메모리 DB 에 만들어 4개 시나리오와 빈 DB(메타 스키마 부재) 시나리오를 실행한다.
 * Spring Batch 6.0 이 BATCH_JOB_EXECUTION_PARAMS 컬럼을 바꾸지 않는다는 가정(코어 6.x JAR 를 로컬에서 확인하지 못함)을 합성 스키마에 고정한다.
 */
public class MetaProbe {
    static final String USER = "sa";
    static final String PASSWORD = "";

    static void ddl(String url, boolean v6) throws Exception {
        try (Connection c = DriverManager.getConnection(url, USER, PASSWORD); Statement s = c.createStatement()) {
            s.execute("CREATE TABLE BATCH_JOB_INSTANCE (JOB_INSTANCE_ID BIGINT PRIMARY KEY, VERSION BIGINT, JOB_NAME VARCHAR(100) NOT NULL, JOB_KEY VARCHAR(32) NOT NULL)");
            s.execute("CREATE TABLE BATCH_JOB_EXECUTION (JOB_EXECUTION_ID BIGINT PRIMARY KEY, VERSION BIGINT, JOB_INSTANCE_ID BIGINT NOT NULL,"
                    + " STATUS VARCHAR(10), EXIT_CODE VARCHAR(2500), EXIT_MESSAGE VARCHAR(2500))");
            s.execute("CREATE TABLE BATCH_JOB_EXECUTION_PARAMS (JOB_EXECUTION_ID BIGINT NOT NULL, PARAMETER_NAME VARCHAR(100) NOT NULL,"
                    + " PARAMETER_TYPE VARCHAR(100) NOT NULL, PARAMETER_VALUE VARCHAR(2500), IDENTIFYING CHAR(1) NOT NULL"
                    + (v6 ? ", VERSION BIGINT DEFAULT 0" : "") + ")");
            s.execute("CREATE TABLE BATCH_STEP_EXECUTION (STEP_EXECUTION_ID BIGINT PRIMARY KEY, VERSION BIGINT, STEP_NAME VARCHAR(100) NOT NULL,"
                    + " JOB_EXECUTION_ID BIGINT NOT NULL, STATUS VARCHAR(10), READ_COUNT BIGINT, FILTER_COUNT BIGINT, WRITE_COUNT BIGINT,"
                    + " READ_SKIP_COUNT BIGINT, WRITE_SKIP_COUNT BIGINT, PROCESS_SKIP_COUNT BIGINT, COMMIT_COUNT BIGINT, ROLLBACK_COUNT BIGINT)");
        }
    }

    static void insertExecution(String url, long execId, String jobName, String paramValue) throws Exception {
        try (Connection c = DriverManager.getConnection(url, USER, PASSWORD); Statement s = c.createStatement()) {
            s.execute("INSERT INTO BATCH_JOB_INSTANCE VALUES (" + execId + ", 0, '" + jobName + "', 'k" + execId + "')");
            s.execute("INSERT INTO BATCH_JOB_EXECUTION VALUES (" + execId + ", 0, " + execId + ", 'COMPLETED', 'COMPLETED', '')");
            s.execute("INSERT INTO BATCH_JOB_EXECUTION_PARAMS (JOB_EXECUTION_ID, PARAMETER_NAME, PARAMETER_TYPE, PARAMETER_VALUE, IDENTIFYING)"
                    + " VALUES (" + execId + ", 'run.id', 'java.lang.String', '" + paramValue + "', 'Y')");
            s.execute("INSERT INTO BATCH_STEP_EXECUTION VALUES (" + execId + ", 0, 'step1', " + execId + ", 'COMPLETED', 10, 1, 9, 0, 0, 0, 2, 0)");
        }
    }

    static void useDb(String url) {
        System.setProperty("test.db.url", url);
        System.setProperty("test.db.user", USER);
        System.setProperty("test.db.password", PASSWORD);
    }

    public static void main(String[] args) throws Exception {
        String url5 = "jdbc:h2:mem:probe;DB_CLOSE_DELAY=-1";
        String url6 = "jdbc:h2:mem:probe6;DB_CLOSE_DELAY=-1";
        ddl(url5, false);
        ddl(url6, true);

        // (a) 5.x: 1건 식별
        useDb(url5);
        insertExecution(url5, 1, "jobA", "ONE");
        BatchMeta.Execution e = BatchMeta.findExecutionByParam("jobA", "run.id", "ONE");
        if ("COMPLETED".equals(e.status()) && e.step("step1").readCount() == 10 && e.step("step1").filterCount() == 1) System.out.println("V5:OK");

        // (b) 같은 파라미터 2건 -> 즉시 "식별 중복"
        insertExecution(url5, 2, "jobA", "DUPVAL");
        insertExecution(url5, 3, "jobA", "DUPVAL");
        long t0 = System.currentTimeMillis();
        try {
            BatchMeta.findExecutionByParam("jobA", "run.id", "DUPVAL");
            System.out.println("DUP:no-error");
        } catch (AssertionError ae) {
            long ms = System.currentTimeMillis() - t0;
            if (ae.getMessage().contains("식별 중복")) System.out.println("DUP:식별 중복");
            if (ms < 1000) System.out.println("DUP_MS<1000");
        }

        // (c) 0건 -> polling 후 "메타 미기록" (약 10초)
        t0 = System.currentTimeMillis();
        try {
            BatchMeta.findExecutionByParam("jobA", "run.id", "NOPE");
            System.out.println("NONE:no-error");
        } catch (AssertionError ae) {
            long ms = System.currentTimeMillis() - t0;
            if (ae.getMessage().contains("메타 미기록") && ms >= 10_000) System.out.println("NONE:메타 미기록");
            else System.out.println("NONE:unexpected ms=" + ms + " msg=" + ae.getMessage());
        }

        // (d) 6.x 합성 스키마 (별도 DB): columns() 기반 분기가 1건을 식별
        useDb(url6);
        insertExecution(url6, 1, "jobB", "SIX");
        BatchMeta.Execution e6 = BatchMeta.findExecutionByParam("jobB", "run.id", "SIX");
        if ("COMPLETED".equals(e6.status()) && e6.step("step1").writeCount() == 9) System.out.println("V6:OK");

        // (e) 메타 스키마 부재 (빈 DB, H2 2.x 는 42S04) -> polling 없이 "메타 미기록"
        useDb("jdbc:h2:mem:probeEmpty;DB_CLOSE_DELAY=-1");
        t0 = System.currentTimeMillis();
        try {
            BatchMeta.findExecutionByParam("jobA", "run.id", "ANY");
            System.out.println("EMPTY:no-error");
        } catch (AssertionError ae) {
            long ms = System.currentTimeMillis() - t0;
            if (ae.getMessage().contains("메타 미기록") && ae.getMessage().contains("메타 스키마 부재") && ms < 5_000) System.out.println("EMPTY:메타 미기록");
            else System.out.println("EMPTY:unexpected ms=" + ms + " msg=" + ae.getMessage());
        }
    }
}
