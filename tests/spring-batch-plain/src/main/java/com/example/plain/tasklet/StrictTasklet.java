package com.example.plain.tasklet;

import org.springframework.batch.core.StepContribution;
import org.springframework.batch.core.scope.context.ChunkContext;
import org.springframework.batch.core.step.tasklet.Tasklet;
import org.springframework.batch.repeat.RepeatStatus;
import org.springframework.jdbc.core.JdbcTemplate;

public class StrictTasklet implements Tasklet {
    private final JdbcTemplate jdbcTemplate;

    public StrictTasklet(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    @Override
    public RepeatStatus execute(StepContribution contribution, ChunkContext chunkContext) {
        String batchKey = (String) chunkContext.getStepContext().getJobParameters().get("batchKey");
        jdbcTemplate.update("INSERT INTO strict_export (batch_key) VALUES (?)", batchKey);
        return RepeatStatus.FINISHED;
    }
}
