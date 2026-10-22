package com.example.sq;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.util.List;
import java.util.Map;
import org.quartz.Job;
import org.quartz.JobExecutionContext;
import org.quartz.JobExecutionException;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * settle_input 의 행을 settle_result 로 옮기고 파트너에 POST /settle 한다.
 * error_flag=1 행을 만나면 settle_error 를 별도 트랜잭션으로 남긴 뒤 업무 트랜잭션을 롤백하고 실패한다(외부 호출 없음).
 */
public class SettleJob implements Job {
    @Autowired
    private JdbcTemplate jdbcTemplate;
    @Autowired
    private PlatformTransactionManager transactionManager;
    @Value("${partner.base-url}")
    private String partnerBaseUrl;

    @Override
    public void execute(JobExecutionContext context) throws JobExecutionException {
        TransactionTemplate business = new TransactionTemplate(transactionManager);
        TransactionTemplate errorTx = new TransactionTemplate(transactionManager);
        errorTx.setPropagationBehavior(TransactionDefinition.PROPAGATION_REQUIRES_NEW);
        try {
            business.executeWithoutResult(status -> settleAll(errorTx));
        } catch (SettleFailure failure) {
            throw new JobExecutionException("settle failed");
        }
        callPartner();
    }

    private void settleAll(TransactionTemplate errorTx) {
        List<Map<String, Object>> rows = jdbcTemplate.queryForList("SELECT id, tid, error_flag FROM settle_input ORDER BY id");
        if (rows.isEmpty()) {
            jdbcTemplate.update("INSERT INTO settle_result (tid, status) VALUES ('none', 'EMPTY')");
            return;
        }
        for (Map<String, Object> row : rows) {
            String tid = String.valueOf(row.get("tid"));
            if (((Number) row.get("error_flag")).intValue() == 1) {
                errorTx.executeWithoutResult(status ->
                        jdbcTemplate.update("INSERT INTO settle_error (tid, message) VALUES (?, ?)", tid, "settle failed"));
                throw new SettleFailure();
            }
            jdbcTemplate.update("INSERT INTO settle_result (tid, status) VALUES (?, 'DONE')", tid);
        }
    }

    private void callPartner() throws JobExecutionException {
        try {
            HttpRequest request = HttpRequest.newBuilder(URI.create(partnerBaseUrl + "/settle"))
                    .POST(HttpRequest.BodyPublishers.ofString("{}"))
                    .header("Content-Type", "application/json")
                    .build();
            HttpClient.newHttpClient().send(request, HttpResponse.BodyHandlers.discarding());
        } catch (Exception e) {
            throw new JobExecutionException("partner call failed", e);
        }
    }

    private static final class SettleFailure extends RuntimeException {
    }
}
