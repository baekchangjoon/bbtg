package com.example.settle.batch;

import javax.sql.DataSource;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.Step;
import org.springframework.batch.core.configuration.annotation.JobBuilderFactory;
import org.springframework.batch.core.configuration.annotation.StepBuilderFactory;
import org.springframework.batch.item.database.JdbcBatchItemWriter;
import org.springframework.batch.item.database.builder.JdbcBatchItemWriterBuilder;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.jdbc.core.JdbcTemplate;
import com.example.settle.model.Order;

@Configuration
public class LegacyJobConfig {

    @Bean
    public Job legacyJob(JobBuilderFactory jobs, Step migrateStep) {
        return jobs.get("legacyJob").start(migrateStep).build();
    }

    @Bean
    public Step migrateStep(StepBuilderFactory steps,
                            LegacyOrderReader legacyOrderReader, JdbcBatchItemWriter<Order> migrateWriter) {
        return steps.get("migrateStep")
                .<Order, Order>chunk(50)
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
