package com.example.jq;

import java.sql.Connection;
import java.sql.SQLException;
import java.sql.Statement;
import org.quartz.Job;
import org.quartz.JobExecutionContext;
import org.quartz.JobExecutionException;

public class HeartbeatJob implements Job {
    @Override
    public void execute(JobExecutionContext context) throws JobExecutionException {
        try (Connection connection = LedgerDb.connect(); Statement statement = connection.createStatement()) {
            statement.executeUpdate("INSERT INTO hb_log (created_at) VALUES (NOW())");
        } catch (SQLException e) {
            throw new JobExecutionException(e);
        }
    }
}
