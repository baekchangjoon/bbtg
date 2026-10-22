package com.example.st;

import java.sql.Connection;
import java.sql.DriverManager;
import org.quartz.Job;
import org.quartz.JobExecutionContext;
import org.quartz.JobExecutionException;

public class BeatJob implements Job {
    @Override
    public void execute(JobExecutionContext context) throws JobExecutionException {
        try (Connection connection = DriverManager.getConnection(System.getProperty("db.url"))) {
            connection.createStatement().executeUpdate("INSERT INTO beat_log (at) VALUES (NOW(3))");
        } catch (Exception e) {
            throw new JobExecutionException(e);
        }
    }
}
