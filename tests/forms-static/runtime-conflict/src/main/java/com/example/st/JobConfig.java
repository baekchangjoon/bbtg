package com.example.st;

import org.springframework.batch.core.Job;
import org.springframework.batch.core.Step;
import org.springframework.batch.core.job.builder.JobBuilder;
import org.springframework.batch.core.repository.JobRepository;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
public class JobConfig {
    @Bean(name = "conflictJob")
    public Job conflictJob(JobRepository jobRepository, Step step) {
        return new JobBuilder("conflictJob", jobRepository).start(step).build();
    }
}
