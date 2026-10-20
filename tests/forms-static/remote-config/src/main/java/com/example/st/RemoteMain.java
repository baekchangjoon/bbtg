package com.example.st;

import org.springframework.batch.core.Job;
import org.springframework.batch.core.JobParametersBuilder;
import org.springframework.batch.core.launch.JobLauncher;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;

public class RemoteMain {
    public static void main(String[] args) throws Exception {
        try (AnnotationConfigApplicationContext ctx = new AnnotationConfigApplicationContext(RemoteJobConfig.class)) {
            Job job = ctx.getBean(args[0], Job.class);
            JobParametersBuilder params = new JobParametersBuilder();
            for (int i = 1; i < args.length; i++) {
                int eq = args[i].indexOf('=');
                if (eq > 0) {
                    params.addString(args[i].substring(0, eq), args[i].substring(eq + 1));
                }
            }
            ctx.getBean(JobLauncher.class).run(job, params.toJobParameters());
        }
    }
}
