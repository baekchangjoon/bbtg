package com.example.plain.tasklet;

import java.util.Map;
import javax.sql.DataSource;
import org.springframework.batch.core.StepContribution;
import org.springframework.batch.core.scope.context.ChunkContext;
import org.springframework.batch.core.step.tasklet.Tasklet;
import org.springframework.batch.repeat.RepeatStatus;
import org.springframework.jdbc.core.JdbcTemplate;

public class ArchiveTasklet implements Tasklet {
    private final JdbcTemplate jdbcTemplate;

    public ArchiveTasklet(DataSource dataSource) {
        this.jdbcTemplate = new JdbcTemplate(dataSource);
    }

    @Override
    public RepeatStatus execute(StepContribution contribution, ChunkContext chunkContext) {
        String batchKey = (String) chunkContext.getStepContext().getJobParameters().get("batchKey");
        for (Map<String, Object> row : jdbcTemplate.queryForList(
                "SELECT id, payload, status FROM archive_source WHERE batch_key = ? ORDER BY id", batchKey)) {
            if ("BAD".equals(row.get("status"))) {
                throw new IllegalStateException("archive_source " + row.get("id") + " is BAD");
            }
            jdbcTemplate.update("INSERT INTO archive_target (source_id, batch_key, payload) VALUES (?, ?, ?)",
                    row.get("id"), batchKey, row.get("payload"));
        }
        return RepeatStatus.FINISHED;
    }
}
