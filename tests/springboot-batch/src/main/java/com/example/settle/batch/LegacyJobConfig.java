package com.example.settle.batch;

import javax.sql.DataSource;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.Step;
import org.springframework.batch.core.job.builder.JobBuilder;
import org.springframework.batch.core.repository.JobRepository;
import org.springframework.batch.core.step.builder.StepBuilder;
import org.springframework.batch.item.database.JdbcBatchItemWriter;
import org.springframework.batch.item.database.builder.JdbcBatchItemWriterBuilder;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.PlatformTransactionManager;
import com.example.settle.model.Order;

@Configuration
public class LegacyJobConfig {

    @Bean
    public Job legacyJob(JobRepository jobRepository, Step migrateStep) {
        return new JobBuilder("legacyJob", jobRepository).start(migrateStep).build();
    }

    @Bean
    public Step migrateStep(JobRepository jobRepository, PlatformTransactionManager tx,
                            LegacyOrderReader legacyOrderReader, JdbcBatchItemWriter<Order> migrateWriter) {
        return new StepBuilder("migrateStep", jobRepository)
                .<Order, Order>chunk(50, tx)
                .reader(legacyOrderReader)
                .writer(migrateWriter)
                .build();
    }

    @Bean
    public LegacyOrderReader legacyOrderReader(JdbcTemplate jdbcTemplate) { return new LegacyOrderReader(jdbcTemplate); }

    @Bean
    public JdbcBatchItemWriter<Order> migrateWriter(DataSource dataSource) {
        return new JdbcBatchItemWriterBuilder<Order>()
                .dataSource(dataSource)
                .sql("UPDATE ORDERS SET STATUS = 'MIGRATED' WHERE ORDER_ID = :orderId")
                .beanMapped()
                .build();
    }
}
