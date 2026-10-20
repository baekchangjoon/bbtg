package com.example.plain.config;

import com.example.plain.tasklet.LegacyTasklet;
import com.zaxxer.hikari.HikariDataSource;
import javax.sql.DataSource;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.Step;
import org.springframework.batch.core.configuration.annotation.EnableBatchProcessing;
import org.springframework.batch.core.job.builder.JobBuilder;
import org.springframework.batch.core.repository.JobRepository;
import org.springframework.batch.core.step.builder.StepBuilder;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.support.PropertySourcesPlaceholderConfigurer;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.support.JdbcTransactionManager;
import org.springframework.transaction.PlatformTransactionManager;

@Configuration
@EnableBatchProcessing(dataSourceRef = "dataSource", transactionManagerRef = "transactionManager")
public class LegacyJobConfig {
    @Bean
    public static PropertySourcesPlaceholderConfigurer legacyPlaceholders() {
        return new PropertySourcesPlaceholderConfigurer();
    }

    @Bean(destroyMethod = "close")
    public HikariDataSource dataSource(@Value("${legacy.db.url}") String url, @Value("${legacy.db.user}") String user,
                                       @Value("${legacy.db.password}") String password) {
        HikariDataSource dataSource = new HikariDataSource();
        dataSource.setJdbcUrl(url);
        dataSource.setUsername(user);
        dataSource.setPassword(password);
        return dataSource;
    }

    @Bean
    public PlatformTransactionManager transactionManager(DataSource dataSource) {
        return new JdbcTransactionManager(dataSource);
    }

    @Bean
    public LegacyTasklet legacyTasklet(DataSource dataSource) {
        return new LegacyTasklet(new JdbcTemplate(dataSource));
    }

    @Bean
    public Step legacyStep(JobRepository jobRepository, PlatformTransactionManager transactionManager, LegacyTasklet legacyTasklet) {
        return new StepBuilder("legacyStep", jobRepository).tasklet(legacyTasklet, transactionManager).build();
    }

    @Bean(name = "legacyExport")
    public Job legacyExportJob(JobRepository jobRepository, Step legacyStep) {
        return new JobBuilder("legacyExport", jobRepository).start(legacyStep).build();
    }
}
