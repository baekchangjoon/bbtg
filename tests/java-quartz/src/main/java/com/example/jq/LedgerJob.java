package com.example.jq;

import java.math.BigDecimal;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import org.quartz.Job;
import org.quartz.JobExecutionContext;
import org.quartz.JobExecutionException;

/**
 * ledger_input 을 ledger_entry 로 옮긴다.
 * error_flag=1 행을 만나면 ledger_error 를 별도 커넥션으로 커밋한 뒤 업무 트랜잭션을 롤백하고 JobExecutionException 으로 실패한다.
 */
public class LedgerJob implements Job {
    @Override
    public void execute(JobExecutionContext context) throws JobExecutionException {
        try (Connection connection = LedgerDb.connect()) {
            connection.setAutoCommit(false);
            try {
                moveRows(connection);
                connection.commit();
            } catch (LedgerFailure failure) {
                connection.rollback();
                recordError(failure.tid);
                throw new JobExecutionException("ledger failed");
            }
        } catch (SQLException e) {
            throw new JobExecutionException(e);
        }
    }

    private void moveRows(Connection connection) throws SQLException {
        boolean any = false;
        try (Statement select = connection.createStatement();
             ResultSet rows = select.executeQuery("SELECT tid, amount, error_flag FROM ledger_input ORDER BY id")) {
            while (rows.next()) {
                any = true;
                if (rows.getInt("error_flag") == 1) {
                    throw new LedgerFailure(rows.getString("tid"));
                }
                insertEntry(connection, rows.getString("tid"), rows.getBigDecimal("amount"));
            }
        }
        if (!any) {
            insertEntry(connection, "none", BigDecimal.ZERO);
        }
    }

    private void insertEntry(Connection connection, String tid, BigDecimal amount) throws SQLException {
        try (PreparedStatement insert = connection.prepareStatement(
                "INSERT INTO ledger_entry (tid, amount, created_at) VALUES (?, ?, NOW())")) {
            insert.setString(1, tid);
            insert.setBigDecimal(2, amount);
            insert.executeUpdate();
        }
    }

    /** 업무 트랜잭션과 별개의 커넥션(자동 커밋)으로 오류 기록을 남긴다. */
    private void recordError(String tid) throws SQLException {
        try (Connection errorConnection = LedgerDb.connect();
             PreparedStatement insert = errorConnection.prepareStatement(
                     "INSERT INTO ledger_error (tid, message) VALUES (?, ?)")) {
            insert.setString(1, tid);
            insert.setString(2, "ledger failed");
            insert.executeUpdate();
        }
    }

    private static final class LedgerFailure extends RuntimeException {
        private final String tid;

        LedgerFailure(String tid) {
            this.tid = tid;
        }
    }
}
