package com.example.plain.config;

import com.example.plain.tasklet.StrictTasklet;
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
import org.springframework.context.annotation.PropertySource;
import org.springframework.context.support.PropertySourcesPlaceholderConfigurer;
import org.springframework.core.io.ClassPathResource;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.support.JdbcTransactionManager;
import org.springframework.transaction.PlatformTransactionManager;

@Configuration
@PropertySource("classpath:strict.properties")
@EnableBatchProcessing(dataSourceRef = "dataSource", transactionManagerRef = "transactionManager")
public class StrictJobConfig {
    @Bean
    public static PropertySourcesPlaceholderConfigurer strictPlaceholders() {
        PropertySourcesPlaceholderConfigurer configurer = new PropertySourcesPlaceholderConfigurer();
        configurer.setLocation(new ClassPathResource("strict.properties"));
        configurer.setLocalOverride(true);                          // 로컬 파일이 시스템 프로퍼티를 이긴다 → -D 재정의 무시 (프로브 음성)
        return configurer;
    }

    @Bean(destroyMethod = "close")
    public HikariDataSource dataSource(@Value("${strict.db.url}") String url, @Value("${strict.db.user}") String user,
                                       @Value("${strict.db.password}") String password) {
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
    public StrictTasklet strictTasklet(DataSource dataSource) {
        return new StrictTasklet(new JdbcTemplate(dataSource));
    }

    @Bean
    public Step strictStep(JobRepository jobRepository, PlatformTransactionManager transactionManager, StrictTasklet strictTasklet) {
        return new StepBuilder("strictStep", jobRepository).tasklet(strictTasklet, transactionManager).build();
    }

    @Bean(name = "strictExport")
    public Job strictExportJob(JobRepository jobRepository, Step strictStep) {
        return new JobBuilder("strictExport", jobRepository).start(strictStep).build();
    }
}
