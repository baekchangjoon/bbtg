package com.example.plain.config;

import com.example.plain.partner.PartnerClient;
import com.example.plain.tasklet.SettleTasklet;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.Step;
import org.springframework.batch.core.job.builder.JobBuilder;
import org.springframework.batch.core.repository.JobRepository;
import org.springframework.batch.core.step.builder.StepBuilder;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Import;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.PlatformTransactionManager;

@Configuration
@Import(InfraConfig.class)
public class SettleJobConfig {
    @Bean
    public PartnerClient partnerClient(@Value("${partner.base-url}") String baseUrl) {
        return new PartnerClient(baseUrl);
    }

    @Bean
    public SettleTasklet settleTasklet(JdbcTemplate jdbcTemplate, PartnerClient partnerClient) {
        return new SettleTasklet(jdbcTemplate, partnerClient);
    }

    @Bean
    public Step settleStep(JobRepository jobRepository, PlatformTransactionManager transactionManager, SettleTasklet settleTasklet) {
        return new StepBuilder("settleStep", jobRepository).tasklet(settleTasklet, transactionManager).build();
    }

    @Bean(name = "settle")
    public Job settleJob(JobRepository jobRepository, Step settleStep) {
        return new JobBuilder("settle", jobRepository).start(settleStep).build();
    }
}
