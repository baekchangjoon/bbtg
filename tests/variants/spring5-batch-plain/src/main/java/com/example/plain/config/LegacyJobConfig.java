package com.example.plain.config;

import com.example.plain.tasklet.LegacyTasklet;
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
import org.springframework.context.support.PropertySourcesPlaceholderConfigurer;
import org.springframework.jdbc.core.JdbcTemplate;

@Configuration
@EnableBatchProcessing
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
    public LegacyTasklet legacyTasklet(DataSource dataSource) {
        return new LegacyTasklet(new JdbcTemplate(dataSource));
    }

    @Bean
    public Step legacyStep(StepBuilderFactory steps, LegacyTasklet legacyTasklet) {
        return steps.get("legacyStep").tasklet(legacyTasklet).build();
    }

    @Bean(name = "legacyExport")
    public Job legacyExportJob(JobBuilderFactory jobs, Step legacyStep) {
        return jobs.get("legacyExport").start(legacyStep).build();
    }
}
