package com.example.settle.batch;

import javax.sql.DataSource;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.Step;
import org.springframework.batch.core.job.builder.JobBuilder;
import org.springframework.batch.core.repository.JobRepository;
import org.springframework.batch.core.step.builder.StepBuilder;
import org.springframework.batch.item.database.JdbcBatchItemWriter;
import org.springframework.batch.item.database.JdbcCursorItemReader;
import org.springframework.batch.item.database.builder.JdbcBatchItemWriterBuilder;
import org.springframework.batch.item.database.builder.JdbcCursorItemReaderBuilder;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.jdbc.core.BeanPropertyRowMapper;
import org.springframework.transaction.PlatformTransactionManager;
import com.example.settle.model.Order;

/** 파티션 키 없이 ORDERS 전체를 스캔해 PENDING → EXPIRED 로 바꾼다 (parallel_safety: shared_scan). */
@Configuration
public class FullScanJobConfig {

    @Bean
    public Job fullScanJob(JobRepository jobRepository, Step expireStep) {
        return new JobBuilder("fullScanJob", jobRepository).start(expireStep).build();
    }

    @Bean
    public Step expireStep(JobRepository jobRepository, PlatformTransactionManager tx,
                           JdbcCursorItemReader<Order> pendingOrderReader, JdbcBatchItemWriter<Order> expireWriter) {
        return new StepBuilder("expireStep", jobRepository)
                .<Order, Order>chunk(50, tx)
                .reader(pendingOrderReader)
                .writer(expireWriter)
                .build();
    }

    @Bean
    public JdbcCursorItemReader<Order> pendingOrderReader(DataSource dataSource) {
        return new JdbcCursorItemReaderBuilder<Order>()
                .name("pendingOrderReader")
                .dataSource(dataSource)
                .sql("SELECT ORDER_ID, PARTNER_ID, AMOUNT, CURRENCY, STATUS FROM ORDERS WHERE STATUS = 'PENDING'")
                .rowMapper(new BeanPropertyRowMapper<>(Order.class))
                .build();
    }

    @Bean
    public JdbcBatchItemWriter<Order> expireWriter(DataSource dataSource) {
        return new JdbcBatchItemWriterBuilder<Order>()
                .dataSource(dataSource)
                .sql("UPDATE ORDERS SET STATUS = 'EXPIRED' WHERE ORDER_ID = :orderId")
                .beanMapped()
                .build();
    }
}
