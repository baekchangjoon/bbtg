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

/** ledger_input 을 ledger_entry 로 옮긴다. error_flag=1 행을 만나면 롤백하고 JobExecutionException 으로 실패한다. */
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
                    throw new LedgerFailure();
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

    private static final class LedgerFailure extends RuntimeException {
    }
}
