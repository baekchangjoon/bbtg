package com.example.mm.batch;

import com.example.mm.common.Money;
import java.math.BigDecimal;
import java.util.List;
import java.util.Map;
import org.springframework.batch.core.StepContribution;
import org.springframework.batch.core.scope.context.ChunkContext;
import org.springframework.batch.core.step.tasklet.Tasklet;
import org.springframework.batch.repeat.RepeatStatus;
import org.springframework.jdbc.core.JdbcTemplate;

public class SettleTasklet implements Tasklet {
    private final JdbcTemplate jdbcTemplate;

    public SettleTasklet(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    @Override
    public RepeatStatus execute(StepContribution contribution, ChunkContext chunkContext) {
        String batchKey = (String) chunkContext.getStepContext().getJobParameters().get("batchKey");
        List<Map<String, Object>> rows = jdbcTemplate.queryForList(
                "SELECT id, amount FROM mm_source WHERE batch_key = ? AND status = 'NEW'", batchKey);
        for (Map<String, Object> row : rows) {
            BigDecimal amount = Money.scale((BigDecimal) row.get("amount"));
            jdbcTemplate.update("INSERT INTO mm_result (source_id, batch_key, amount) VALUES (?, ?, ?)",
                    row.get("id"), batchKey, amount);
        }
        return RepeatStatus.FINISHED;
    }
}
