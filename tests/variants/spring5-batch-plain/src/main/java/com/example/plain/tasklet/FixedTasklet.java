package com.example.plain.tasklet;

import org.springframework.batch.core.StepContribution;
import org.springframework.batch.core.scope.context.ChunkContext;
import org.springframework.batch.core.step.tasklet.Tasklet;
import org.springframework.batch.repeat.RepeatStatus;
import org.springframework.jdbc.core.JdbcTemplate;

public class FixedTasklet implements Tasklet {
    private final JdbcTemplate jdbcTemplate;

    public FixedTasklet(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    @Override
    public RepeatStatus execute(StepContribution contribution, ChunkContext chunkContext) {
        String runDate = (String) chunkContext.getStepContext().getJobParameters().get("runDate");
        jdbcTemplate.update("INSERT INTO fixed_log (run_date) VALUES (?)", runDate);
        return RepeatStatus.FINISHED;
    }
}
