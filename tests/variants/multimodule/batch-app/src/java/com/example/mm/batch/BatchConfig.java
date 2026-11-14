package com.example.mm.batch;

import com.zaxxer.hikari.HikariDataSource;
import javax.sql.DataSource;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.Step;
import org.springframework.batch.core.configuration.annotation.EnableBatchProcessing;
import org.springframework.batch.core.configuration.annotation.JobBuilderFactory;
import org.springframework.batch.core.configuration.annotation.StepBuilderFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.PropertySource;
import org.springframework.context.support.PropertySourcesPlaceholderConfigurer;
import org.springframework.jdbc.core.JdbcTemplate;

@Configuration
@PropertySource("classpath:batch.properties")
@EnableBatchProcessing
public class BatchConfig {
    @Bean
    public static PropertySourcesPlaceholderConfigurer placeholders() {
        return new PropertySourcesPlaceholderConfigurer();
    }

    @Bean(destroyMethod = "close")
    public HikariDataSource dataSource(@Value("${batch.db.url}") String url, @Value("${batch.db.user}") String user,
                                       @Value("${batch.db.password}") String password) {
        HikariDataSource dataSource = new HikariDataSource();
        dataSource.setJdbcUrl(url);
        dataSource.setUsername(user);
        dataSource.setPassword(password);
        dataSource.setMaximumPoolSize(4);
        return dataSource;
    }

    @Bean
    public JdbcTemplate jdbcTemplate(DataSource dataSource) {
        return new JdbcTemplate(dataSource);
    }

    @Bean
    public SettleTasklet settleTasklet(JdbcTemplate jdbcTemplate) {
        return new SettleTasklet(jdbcTemplate);
    }

    @Bean
    public Step settleStep(StepBuilderFactory steps, SettleTasklet settleTasklet) {
        return steps.get("settleStep").tasklet(settleTasklet).build();
    }

    @Bean(name = "settleJob")
    public Job settleJob(JobBuilderFactory jobs, Step settleStep) {
        return jobs.get("settleJob").start(settleStep).build();
    }
}
