package com.example.plain.config;

import com.example.plain.tasklet.FixedTasklet;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.Step;
import org.springframework.batch.core.job.builder.JobBuilder;
import org.springframework.batch.core.repository.JobRepository;
import org.springframework.batch.core.step.builder.StepBuilder;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Import;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.PlatformTransactionManager;

@Configuration
@Import(InfraConfig.class)
public class FixedJobConfig {
    @Bean
    public FixedTasklet fixedTasklet(JdbcTemplate jdbcTemplate) {
        return new FixedTasklet(jdbcTemplate);
    }

    @Bean
    public Step fixedStep(JobRepository jobRepository, PlatformTransactionManager transactionManager, FixedTasklet fixedTasklet) {
        return new StepBuilder("fixedStep", jobRepository).tasklet(fixedTasklet, transactionManager).build();
    }

    @Bean(name = "fixedMain")
    public Job fixedMainJob(JobRepository jobRepository, Step fixedStep) {
        return new JobBuilder("fixedMain", jobRepository).start(fixedStep).build();
    }
}
