package com.example.st;

import org.springframework.batch.core.Job;
import org.springframework.batch.core.Step;
import org.springframework.batch.core.configuration.annotation.EnableBatchProcessing;
import org.springframework.batch.core.job.builder.JobBuilder;
import org.springframework.batch.core.repository.JobRepository;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
@EnableBatchProcessing
public class OpJobConfig {
    @Bean(name = "opJob")
    public Job opJob(JobRepository jobRepository, Step step) {
        return new JobBuilder("opJob", jobRepository).start(step).build();
    }
}
