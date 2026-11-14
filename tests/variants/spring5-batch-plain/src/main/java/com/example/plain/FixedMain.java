package com.example.plain;

import com.example.plain.config.FixedJobConfig;
import org.springframework.batch.core.BatchStatus;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.JobExecution;
import org.springframework.batch.core.JobParameters;
import org.springframework.batch.core.JobParametersBuilder;
import org.springframework.batch.core.launch.JobLauncher;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;

public class FixedMain {
    public static void main(String[] args) throws Exception {
        try (AnnotationConfigApplicationContext ctx = new AnnotationConfigApplicationContext(FixedJobConfig.class)) {
            Job job = ctx.getBean("fixedMain", Job.class);
            JobParameters params = new JobParametersBuilder().addString("runDate", "2026-01-01").toJobParameters();
            JobExecution execution = ctx.getBean(JobLauncher.class).run(job, params);
            System.exit(execution.getStatus() == BatchStatus.COMPLETED ? 0 : 1);
        }
    }
}
