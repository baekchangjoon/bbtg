package com.example.mm.cron;

import it.sauronsoftware.cron4j.Task;
import it.sauronsoftware.cron4j.TaskExecutionContext;
import java.sql.SQLException;

/** 하드코딩 크론 `0 3 * * *`로 등록되는 Task. 표식 행이 있으면 예외를 던진다. */
public class ArchiveTask extends Task {
    @Override
    public void execute(TaskExecutionContext context) throws RuntimeException {
        try {
            Cron4jMain.insert("archive_attempt");
            if (Cron4jMain.exists("archive_marker")) {
                throw new IllegalStateException("archive failed");
            }
            Cron4jMain.insert("archive_log");
        } catch (SQLException e) {
            throw new IllegalStateException(e);
        }
    }
}
