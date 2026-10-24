package com.example.resident.blackbox;

import java.sql.Connection;
import java.sql.DatabaseMetaData;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/** Spring Batch 메타테이블에서 자기 실행을 식별·조회한다 (bbtg 템플릿). identity_param 이 권위 있는 식별자, 시각 조건 없음. */
final class BatchMeta {
    static final long POLL_TIMEOUT_MS = 10_000;
    static final long POLL_INTERVAL_MS = 500;

    record Step(String name, long readCount, long writeCount, long filterCount, long readSkipCount, long processSkipCount,
                long writeSkipCount, long commitCount, long rollbackCount, String status) {}

    record Execution(long jobExecutionId, String status, String exitCode, String exitMessage, List<Step> steps) {
        Step step(String name) {
            return steps.stream().filter(s -> s.name().equals(name)).findFirst()
                    .orElseThrow(() -> new AssertionError("step not found: " + name + " in " + steps));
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

    /** 5.x 와 6.x 의 BATCH_JOB_EXECUTION_PARAMS 컬럼 구성을 동일(PARAMETER_NAME/PARAMETER_VALUE)로 취급한다.
     *  6.x 에서 컬럼이 달라지면 여기서 columns() 로 분기를 추가한다 (현재는 poll 마다 DatabaseMetaData 왕복 없음). */
    static String paramsLookupSql(Connection c) throws SQLException {
        String join = "SELECT P.JOB_EXECUTION_ID FROM BATCH_JOB_EXECUTION_PARAMS P"
                + " JOIN BATCH_JOB_EXECUTION E ON E.JOB_EXECUTION_ID = P.JOB_EXECUTION_ID"
                + " JOIN BATCH_JOB_INSTANCE I ON I.JOB_INSTANCE_ID = E.JOB_INSTANCE_ID"
                + " WHERE I.JOB_NAME = ? AND P.PARAMETER_NAME = ? AND ";
        // 5.x 와 6.x(컬럼 호환 가정, 합성 스키마로 selftest 고정)는 PARAMETER_VALUE. 6.x 에서 컬럼명이 바뀌면 columns(c, ...) 로 분기를 추가한다.
        return join + "P.PARAMETER_VALUE = ?";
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
