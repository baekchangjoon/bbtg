package com.example.plain.tasklet;

import java.util.Map;
import org.springframework.batch.core.StepContribution;
import org.springframework.batch.core.scope.context.ChunkContext;
import org.springframework.batch.core.step.tasklet.Tasklet;
import org.springframework.batch.repeat.RepeatStatus;
import org.springframework.jdbc.core.JdbcTemplate;

public class LegacyTasklet implements Tasklet {
    private final JdbcTemplate jdbcTemplate;

    public LegacyTasklet(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    @Override
    public RepeatStatus execute(StepContribution contribution, ChunkContext chunkContext) {
        String batchKey = (String) chunkContext.getStepContext().getJobParameters().get("batchKey");
        for (Map<String, Object> row : jdbcTemplate.queryForList("SELECT id, name FROM legacy_source WHERE batch_key = ?", batchKey)) {
            jdbcTemplate.update("INSERT INTO legacy_export (source_id, batch_key, name) VALUES (?, ?, ?)", row.get("id"), batchKey, row.get("name"));
        }
        return RepeatStatus.FINISHED;
    }
}
