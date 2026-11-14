package com.example.plain.config;

import com.example.plain.partner.PartnerClient;
import com.example.plain.tasklet.SettleTasklet;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.Step;
import org.springframework.batch.core.configuration.annotation.JobBuilderFactory;
import org.springframework.batch.core.configuration.annotation.StepBuilderFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Import;
import org.springframework.jdbc.core.JdbcTemplate;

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
    public Step settleStep(StepBuilderFactory steps, SettleTasklet settleTasklet) {
        return steps.get("settleStep").tasklet(settleTasklet).build();
    }

    @Bean(name = "settle")
    public Job settleJob(JobBuilderFactory jobs, Step settleStep) {
        return jobs.get("settle").start(settleStep).build();
    }
}
