package com.example.plain.config;

import com.example.plain.tasklet.FixedTasklet;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.Step;
import org.springframework.batch.core.configuration.annotation.JobBuilderFactory;
import org.springframework.batch.core.configuration.annotation.StepBuilderFactory;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Import;
import org.springframework.jdbc.core.JdbcTemplate;

@Configuration
@Import(InfraConfig.class)
public class FixedJobConfig {
    @Bean
    public FixedTasklet fixedTasklet(JdbcTemplate jdbcTemplate) {
        return new FixedTasklet(jdbcTemplate);
    }

    @Bean
    public Step fixedStep(StepBuilderFactory steps, FixedTasklet fixedTasklet) {
        return steps.get("fixedStep").tasklet(fixedTasklet).build();
    }

    @Bean(name = "fixedMain")
    public Job fixedMainJob(JobBuilderFactory jobs, Step fixedStep) {
        return jobs.get("fixedMain").start(fixedStep).build();
    }
}
