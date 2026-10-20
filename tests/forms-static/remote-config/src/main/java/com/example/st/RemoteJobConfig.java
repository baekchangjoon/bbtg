package com.example.st;

import org.springframework.batch.core.Job;
import org.springframework.batch.core.Step;
import org.springframework.batch.core.configuration.annotation.EnableBatchProcessing;
import org.springframework.batch.core.job.builder.JobBuilder;
import org.springframework.batch.core.repository.JobRepository;
import org.springframework.cloud.config.client.ConfigClientProperties;
import org.springframework.cloud.config.client.ConfigServicePropertySourceLocator;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
@EnableBatchProcessing
public class RemoteJobConfig {
    @Bean
    public ConfigServicePropertySourceLocator remoteConfig(ConfigClientProperties properties) {
        return new ConfigServicePropertySourceLocator(properties);
    }

    @Bean(name = "remoteJob")
    public Job remoteJob(JobRepository jobRepository, Step step) {
        return new JobBuilder("remoteJob", jobRepository).start(step).build();
    }
}
