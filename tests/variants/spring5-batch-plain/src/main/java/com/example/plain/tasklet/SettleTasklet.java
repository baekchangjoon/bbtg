package com.example.plain.tasklet;

import com.example.plain.partner.PartnerClient;
import java.util.List;
import java.util.Map;
import org.springframework.batch.core.StepContribution;
import org.springframework.batch.core.scope.context.ChunkContext;
import org.springframework.batch.core.step.tasklet.Tasklet;
import org.springframework.batch.repeat.RepeatStatus;
import org.springframework.jdbc.core.JdbcTemplate;

public class SettleTasklet implements Tasklet {
    private final JdbcTemplate jdbcTemplate;
    private final PartnerClient partnerClient;

    public SettleTasklet(JdbcTemplate jdbcTemplate, PartnerClient partnerClient) {
        this.jdbcTemplate = jdbcTemplate;
        this.partnerClient = partnerClient;
    }

    @Override
    public RepeatStatus execute(StepContribution contribution, ChunkContext chunkContext) {
        String batchKey = (String) chunkContext.getStepContext().getJobParameters().get("batchKey");
        List<Map<String, Object>> rows = jdbcTemplate.queryForList(
                "SELECT id, amount FROM settle_source WHERE batch_key = ? AND status = 'NEW'", batchKey);
        for (Map<String, Object> row : rows) {
            partnerClient.notify("{\"sourceId\":" + row.get("id") + "}");
            jdbcTemplate.update("INSERT INTO settle_result (source_id, batch_key, amount) VALUES (?, ?, ?)",
                    row.get("id"), batchKey, row.get("amount"));
        }
        return RepeatStatus.FINISHED;
    }
}
