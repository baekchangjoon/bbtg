package com.example.plain.config;

import com.zaxxer.hikari.HikariDataSource;
import javax.annotation.PostConstruct;
import javax.sql.DataSource;
import org.springframework.batch.core.configuration.annotation.EnableBatchProcessing;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.PropertySource;
import org.springframework.context.support.PropertySourcesPlaceholderConfigurer;
import org.springframework.jdbc.core.JdbcTemplate;

/** 공용 배치 인프라 — JobRepository·JobLauncher 는 @EnableBatchProcessing(Batch 4) 이 dataSource 로 만든다. */
@Configuration
@PropertySource("classpath:batch.properties")
@EnableBatchProcessing
public class InfraConfig {
    private boolean ready;

    @PostConstruct
    void markReady() {
        ready = true;
    }

    @Bean
    public static PropertySourcesPlaceholderConfigurer placeholders() {
        return new PropertySourcesPlaceholderConfigurer();          // localOverride=false — 시스템 프로퍼티(-D)가 파일 값을 이긴다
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
}
