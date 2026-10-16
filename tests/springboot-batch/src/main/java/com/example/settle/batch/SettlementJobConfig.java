package com.example.settle.batch;

import java.util.Arrays;
import java.util.Collections;
import javax.sql.DataSource;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.Step;
import org.springframework.batch.core.configuration.annotation.StepScope;
import org.springframework.batch.core.job.DefaultJobParametersValidator;
import org.springframework.batch.core.job.builder.JobBuilder;
import org.springframework.batch.core.repository.JobRepository;
import org.springframework.batch.core.step.builder.StepBuilder;
import org.springframework.batch.item.database.BeanPropertyItemSqlParameterSourceProvider;
import org.springframework.batch.item.database.JdbcBatchItemWriter;
import org.springframework.batch.item.database.JdbcCursorItemReader;
import org.springframework.batch.item.database.builder.JdbcBatchItemWriterBuilder;
import org.springframework.batch.item.database.builder.JdbcCursorItemReaderBuilder;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.jdbc.core.BeanPropertyRowMapper;
import org.springframework.transaction.PlatformTransactionManager;
import com.example.settle.model.Order;
import com.example.settle.model.Settlement;

@Configuration
public class SettlementJobConfig {

    @Bean
    public Job settlementJob(JobRepository jobRepository, Step settleStep) {
        DefaultJobParametersValidator validator = new DefaultJobParametersValidator(
                new String[] {"partnerId"}, new String[] {"bbtg.tid"});
        return new JobBuilder("settlementJob", jobRepository)
                .validator(validator)
                .start(settleStep)
                .build();
    }

    @Bean
    public Step settleStep(JobRepository jobRepository, PlatformTransactionManager tx,
                           JdbcCursorItemReader<Order> paidOrderReader, SettlementProcessor settlementProcessor,
                           JdbcBatchItemWriter<Settlement> settlementWriter) {
        return new StepBuilder("settleStep", jobRepository)
                .<Order, Settlement>chunk(100, tx)
                .reader(paidOrderReader)
                .processor(settlementProcessor)
                .writer(settlementWriter)
                .faultTolerant()
                .skip(RateUnavailableException.class)
                .skipLimit(10)
                .build();
    }

    @Bean
    @StepScope
    public JdbcCursorItemReader<Order> paidOrderReader(DataSource dataSource,
                                                      @Value("#{jobParameters['partnerId']}") String partnerId) {
        return new JdbcCursorItemReaderBuilder<Order>()
                .name("paidOrderReader")
                .dataSource(dataSource)
                .sql("SELECT ORDER_ID, PARTNER_ID, AMOUNT, CURRENCY, STATUS FROM ORDERS WHERE PARTNER_ID = ? AND STATUS = 'PAID' ORDER BY ORDER_ID")
                .preparedStatementSetter(ps -> ps.setString(1, partnerId))
                .rowMapper(new BeanPropertyRowMapper<>(Order.class))
                .build();
    }

    @Bean
    public JdbcBatchItemWriter<Settlement> settlementWriter(DataSource dataSource) {
        return new JdbcBatchItemWriterBuilder<Settlement>()
                .dataSource(dataSource)
                .sql("INSERT INTO SETTLEMENT (ORDER_ID, PARTNER_ID, AMOUNT_KRW, FEE_KRW, RATE) VALUES (:orderId, :partnerId, :amountKrw, :feeKrw, :rate)")
                .itemSqlParameterSourceProvider(new BeanPropertyItemSqlParameterSourceProvider<>())
                .build();
    }
}
