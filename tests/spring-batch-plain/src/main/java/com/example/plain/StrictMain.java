package com.example.plain;

import com.example.plain.config.StrictJobConfig;
import org.springframework.batch.core.BatchStatus;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.JobExecution;
import org.springframework.batch.core.JobParametersBuilder;
import org.springframework.batch.core.launch.JobLauncher;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;

public class StrictMain {
    public static void main(String[] args) throws Exception {
        try (AnnotationConfigApplicationContext ctx = new AnnotationConfigApplicationContext(StrictJobConfig.class)) {
            Job job = ctx.getBean("strictExport", Job.class);
            JobParametersBuilder params = new JobParametersBuilder();
            for (String arg : args) {
                int eq = arg.indexOf('=');
                if (eq > 0) {
                    params.addString(arg.substring(0, eq), arg.substring(eq + 1));
                }
            }
            JobExecution execution = ctx.getBean(JobLauncher.class).run(job, params.toJobParameters());
            System.exit(execution.getStatus() == BatchStatus.COMPLETED ? 0 : 1);
        }
    }
}
