package com.example.resident.blackbox;
// bbtg-support-version: 4d

import java.sql.Connection;
import java.sql.DatabaseMetaData;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Objects;
import java.util.Set;

/** Spring Batch 메타테이블에서 자기 실행을 식별·조회한다 (bbtg 템플릿). identity_param 이 권위 있는 식별자, 시각 조건 없음. */
final class BatchMeta {
    static final long POLL_TIMEOUT_MS = 10_000;
    static final long POLL_INTERVAL_MS = 500;

    /** 스텝 실행 한 건 (Java 8 — record 대신 불변 클래스; 접근자 이름·equals·hashCode·toString 형식은 record 와 같다). */
    static final class Step {
        private final String name;
        private final long readCount, writeCount, filterCount, readSkipCount, processSkipCount, writeSkipCount, commitCount, rollbackCount;
        private final String status;

        Step(String name, long readCount, long writeCount, long filterCount, long readSkipCount, long processSkipCount,
             long writeSkipCount, long commitCount, long rollbackCount, String status) {
            this.name = name; this.readCount = readCount; this.writeCount = writeCount; this.filterCount = filterCount;
            this.readSkipCount = readSkipCount; this.processSkipCount = processSkipCount; this.writeSkipCount = writeSkipCount;
            this.commitCount = commitCount; this.rollbackCount = rollbackCount; this.status = status;
        }

        String name() { return name; }
        long readCount() { return readCount; }
        long writeCount() { return writeCount; }
        long filterCount() { return filterCount; }
        long readSkipCount() { return readSkipCount; }
        long processSkipCount() { return processSkipCount; }
        long writeSkipCount() { return writeSkipCount; }
        long commitCount() { return commitCount; }
        long rollbackCount() { return rollbackCount; }
        String status() { return status; }

        @Override public boolean equals(Object o) {
            if (this == o) return true;
            if (!(o instanceof Step)) return false;
            Step x = (Step) o;
            return Objects.equals(name, x.name) && readCount == x.readCount && writeCount == x.writeCount && filterCount == x.filterCount
                    && readSkipCount == x.readSkipCount && processSkipCount == x.processSkipCount && writeSkipCount == x.writeSkipCount
                    && commitCount == x.commitCount && rollbackCount == x.rollbackCount && Objects.equals(status, x.status);
        }

        @Override public int hashCode() {
            return Objects.hash(name, readCount, writeCount, filterCount, readSkipCount, processSkipCount, writeSkipCount, commitCount, rollbackCount, status);
        }

        @Override public String toString() {
            return "Step[name=" + name + ", readCount=" + readCount + ", writeCount=" + writeCount + ", filterCount=" + filterCount
                    + ", readSkipCount=" + readSkipCount + ", processSkipCount=" + processSkipCount + ", writeSkipCount=" + writeSkipCount
                    + ", commitCount=" + commitCount + ", rollbackCount=" + rollbackCount + ", status=" + status + "]";
        }
    }

    /** 잡 실행 한 건 (Java 8 — record 대신 불변 클래스, record 와 같은 접근자·equals·hashCode·toString). */
    static final class Execution {
        private final long jobExecutionId;
        private final String status, exitCode, exitMessage;
        private final List<Step> steps;

        Execution(long jobExecutionId, String status, String exitCode, String exitMessage, List<Step> steps) {
            this.jobExecutionId = jobExecutionId; this.status = status; this.exitCode = exitCode; this.exitMessage = exitMessage; this.steps = steps;
        }

        long jobExecutionId() { return jobExecutionId; }
        String status() { return status; }
        String exitCode() { return exitCode; }
        String exitMessage() { return exitMessage; }
        List<Step> steps() { return steps; }

        Step step(String name) {
            return steps.stream().filter(s -> s.name().equals(name)).findFirst()
                    .orElseThrow(() -> new AssertionError("step not found: " + name + " in " + steps));
        }

        @Override public boolean equals(Object o) {
            if (this == o) return true;
            if (!(o instanceof Execution)) return false;
            Execution x = (Execution) o;
            return jobExecutionId == x.jobExecutionId && Objects.equals(status, x.status) && Objects.equals(exitCode, x.exitCode)
                    && Objects.equals(exitMessage, x.exitMessage) && Objects.equals(steps, x.steps);
        }

        @Override public int hashCode() { return Objects.hash(jobExecutionId, status, exitCode, exitMessage, steps); }

        @Override public String toString() {
            return "Execution[jobExecutionId=" + jobExecutionId + ", status=" + status + ", exitCode=" + exitCode + ", exitMessage=" + exitMessage
                    + ", steps=" + steps + "]";
        }
    }

    private BatchMeta() {}

    static Connection connect() throws SQLException {
        return DriverManager.getConnection(System.getProperty("test.db.url"), System.getProperty("test.db.user"), System.getProperty("test.db.password", System.getenv("BBTG_DB_PASSWORD")));
    }

    /** 0건이면 최대 10초 polling 후 "메타 미기록" 실패, 2건 이상이면 즉시 "식별 중복" 실패. */
    static Execution findExecutionByParam(String jobName, String paramName, String value) throws SQLException, InterruptedException {
        long started = System.currentTimeMillis();
        long deadline = started + POLL_TIMEOUT_MS;
        try (Connection c = connect()) {
            String sql = paramsLookupSql(c);
            while (true) {
                List<Long> ids = new ArrayList<>();
                try (PreparedStatement ps = c.prepareStatement(sql)) {
                    ps.setString(1, jobName); ps.setString(2, paramName); ps.setString(3, value);
                    try (ResultSet rs = ps.executeQuery()) { while (rs.next()) ids.add(rs.getLong(1)); }
                } catch (SQLException e) {
                    if (!isMissingTable(e)) throw e;
                    // 메타 스키마 부재(provisioning 누락)도 "메타 미기록" 의 한 원인이다 — SQL 예외 대신 같은 진단 메시지로 실패시킨다
                    AssertionError missing = new AssertionError("메타 미기록: job=" + jobName + " " + paramName + "=" + value
                            + " (메타 스키마 부재 — BATCH_* 테이블이 없음. docker/init-db/01-spring-batch-schema.sql provisioning 을 확인)"
                            + " waited=" + (System.currentTimeMillis() - started) + "ms");
                    missing.initCause(e);
                    throw missing;
                }
                if (ids.size() > 1) {
                    throw new AssertionError("식별 중복: job=" + jobName + " " + paramName + "=" + value + " executions=" + ids);
                }
                if (ids.size() == 1) return load(c, ids.get(0));
                if (System.currentTimeMillis() > deadline) {
                    throw new AssertionError("메타 미기록: job=" + jobName + " " + paramName + "=" + value
                            + " (validator 거부·launch 실패·메타 스키마 부재 중 하나 — BATCH_JOB_EXECUTION_PARAMS 에 행이 없음)"
                            + " waited=" + (System.currentTimeMillis() - started) + "ms");
                }
                Thread.sleep(POLL_INTERVAL_MS);
            }
        }
    }

    /** 테이블 없음: SQLState 42S02(MySQL/MariaDB/H2) · 42S04(H2 2.x, 빈 DB) · 42P01(PostgreSQL). */
    static boolean isMissingTable(SQLException e) {
        String state = e.getSQLState();
        return "42S02".equals(state) || "42S04".equals(state) || "42P01".equals(state);
    }

    /** 메타 스키마 방언 — Spring Batch 5.x/6.x(PARAMETER_NAME·PARAMETER_VALUE) 와 4.x(KEY_NAME·STRING_VAL). 연결마다 1회 판정한다. */
    enum Dialect { BATCH5, BATCH4 }

    /** BATCH_JOB_EXECUTION_PARAMS 컬럼으로 방언을 정한다 (컬럼 이름은 대문자로 정규화 — PostgreSQL 소문자도 맞는다). 둘 다 없으면 AssertionError. */
    static Dialect dialect(Connection c) throws SQLException {
        return dialectOf(columns(c, "BATCH_JOB_EXECUTION_PARAMS"));
    }

    static Dialect dialectOf(Set<String> cols) {
        if (cols.contains("PARAMETER_NAME")) return Dialect.BATCH5;
        if (cols.contains("KEY_NAME")) return Dialect.BATCH4;
        throw new AssertionError("batch meta schema unrecognized: " + cols);
    }

    static String paramsLookupSql(Connection c) throws SQLException {
        Set<String> cols = columns(c, "BATCH_JOB_EXECUTION_PARAMS");
        // 컬럼이 하나도 없으면 테이블 자체가 없다 — 5.x 조회를 그대로 실행해 isMissingTable 진단("메타 스키마 부재")으로 이어 간다
        Dialect dialect = cols.isEmpty() ? Dialect.BATCH5 : dialectOf(cols);
        String join = "SELECT P.JOB_EXECUTION_ID FROM BATCH_JOB_EXECUTION_PARAMS P"
                + " JOIN BATCH_JOB_EXECUTION E ON E.JOB_EXECUTION_ID = P.JOB_EXECUTION_ID"
                + " JOIN BATCH_JOB_INSTANCE I ON I.JOB_INSTANCE_ID = E.JOB_INSTANCE_ID"
                + " WHERE I.JOB_NAME = ? AND ";
        return join + (dialect == Dialect.BATCH4 ? "P.KEY_NAME = ? AND P.STRING_VAL = ?" : "P.PARAMETER_NAME = ? AND P.PARAMETER_VALUE = ?");
    }

    static Set<String> columns(Connection c, String table) throws SQLException {
        Set<String> out = new HashSet<>();
        DatabaseMetaData md = c.getMetaData();
        for (String t : new String[] {table, table.toLowerCase()}) {               // MySQL 대소문자 양쪽
            try (ResultSet rs = md.getColumns(null, null, t, null)) {
                while (rs.next()) out.add(rs.getString("COLUMN_NAME").toUpperCase());
            }
        }
        return out;
    }

    static Execution load(Connection c, long id) throws SQLException {
        String status = null, exit = null, msg = null;
        try (PreparedStatement ps = c.prepareStatement("SELECT STATUS, EXIT_CODE, EXIT_MESSAGE FROM BATCH_JOB_EXECUTION WHERE JOB_EXECUTION_ID = ?")) {
            ps.setLong(1, id);
            try (ResultSet rs = ps.executeQuery()) { if (rs.next()) { status = rs.getString(1); exit = rs.getString(2); msg = rs.getString(3); } }
        }
        List<Step> steps = new ArrayList<>();
        try (PreparedStatement ps = c.prepareStatement("SELECT STEP_NAME, READ_COUNT, WRITE_COUNT, FILTER_COUNT, READ_SKIP_COUNT, PROCESS_SKIP_COUNT, WRITE_SKIP_COUNT, COMMIT_COUNT, ROLLBACK_COUNT, STATUS FROM BATCH_STEP_EXECUTION WHERE JOB_EXECUTION_ID = ? ORDER BY STEP_EXECUTION_ID")) {
            ps.setLong(1, id);
            try (ResultSet rs = ps.executeQuery()) {
                while (rs.next()) steps.add(new Step(rs.getString(1), rs.getLong(2), rs.getLong(3), rs.getLong(4), rs.getLong(5), rs.getLong(6), rs.getLong(7), rs.getLong(8), rs.getLong(9), rs.getString(10)));
            }
        }
        return new Execution(id, status, exit, msg, steps);
    }
}
