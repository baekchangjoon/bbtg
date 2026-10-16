package com.example.settle.batch;

import java.math.BigDecimal;
import java.util.Map;
import javax.sql.DataSource;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.Step;
import org.springframework.batch.core.configuration.annotation.StepScope;
import org.springframework.batch.core.job.DefaultJobParametersValidator;
import org.springframework.batch.core.job.builder.JobBuilder;
import org.springframework.batch.core.repository.JobRepository;
import org.springframework.batch.core.step.builder.StepBuilder;
import org.springframework.batch.item.ItemProcessor;
import org.springframework.batch.item.database.JdbcBatchItemWriter;
import org.springframework.batch.item.database.JdbcCursorItemReader;
import org.springframework.batch.item.database.builder.JdbcBatchItemWriterBuilder;
import org.springframework.batch.item.database.builder.JdbcCursorItemReaderBuilder;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.jdbc.core.ColumnMapRowMapper;
import org.springframework.transaction.PlatformTransactionManager;

/** 미지정 JobParameter 를 거부하는 validator (optional 키가 비어 있지 않아야 미지정 키 거부가 활성화된다 — bbtg.tid 불가). identity_param 은 asOfDate 로 고유화해야 한다. */
@Configuration
public class StrictJobConfig {

    @Bean
    public Job strictJob(JobRepository jobRepository, Step closeLedgerStep) {
        return new JobBuilder("strictJob", jobRepository)
                .validator(new DefaultJobParametersValidator(new String[] {"asOfDate"}, new String[] {"dryRun"}))
                .start(closeLedgerStep)
                .build();
    }

    @Bean
    public Step closeLedgerStep(JobRepository jobRepository, PlatformTransactionManager tx,
                                JdbcCursorItemReader<Map<String, Object>> ledgerReader,
                                JdbcBatchItemWriter<Map<String, Object>> ledgerCloseWriter) {
        return new StepBuilder("closeLedgerStep", jobRepository)
                .<Map<String, Object>, Map<String, Object>>chunk(100, tx)
                .reader(ledgerReader)
                .processor(negativeBalanceGuard())
                .writer(ledgerCloseWriter)
                .build();
    }

    /** 람다 Processor — 잔액이 음수면 예외 (Error Path). */
    @Bean
    public ItemProcessor<Map<String, Object>, Map<String, Object>> negativeBalanceGuard() {
        return item -> {
            BigDecimal balance = (BigDecimal) item.get("BALANCE");
            if (balance.signum() < 0) {
                throw new IllegalStateException("negative balance: " + item.get("LEDGER_ID"));
            }
            return item;
        };
    }

    @Bean
    @StepScope
    public JdbcCursorItemReader<Map<String, Object>> ledgerReader(DataSource dataSource,
                                                                 @Value("#{jobParameters['asOfDate']}") String asOfDate) {
        return new JdbcCursorItemReaderBuilder<Map<String, Object>>()
                .name("ledgerReader")
                .dataSource(dataSource)
                .sql("SELECT LEDGER_ID, AS_OF, ACCOUNT, BALANCE FROM LEDGER WHERE AS_OF = ? AND CLOSED = 'N'")
                .preparedStatementSetter(ps -> ps.setString(1, asOfDate))
                .rowMapper(new ColumnMapRowMapper())
                .build();
    }

    @Bean
    public JdbcBatchItemWriter<Map<String, Object>> ledgerCloseWriter(DataSource dataSource) {
        return new JdbcBatchItemWriterBuilder<Map<String, Object>>()
                .dataSource(dataSource)
                .sql("UPDATE LEDGER SET CLOSED = 'Y' WHERE LEDGER_ID = :LEDGER_ID")
                .columnMapped()
                .build();
    }
}
