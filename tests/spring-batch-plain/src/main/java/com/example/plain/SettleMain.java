package com.example.plain;

import com.example.plain.config.SettleJobConfig;
import org.springframework.batch.core.BatchStatus;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.JobExecution;
import org.springframework.batch.core.JobParametersBuilder;
import org.springframework.batch.core.launch.JobLauncher;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;

/** 사용법: SettleMain <jobName> [key=value ...] — key=value 는 식별 파라미터(String)로 옮긴다. */
public class SettleMain {
    public static void main(String[] args) throws Exception {
        if (args.length < 1) {
            System.err.println("usage: SettleMain <jobName> [key=value ...]");
            System.exit(2);
        }
        try (AnnotationConfigApplicationContext ctx = new AnnotationConfigApplicationContext(SettleJobConfig.class)) {
            Job job = ctx.getBean(args[0], Job.class);
            JobParametersBuilder params = new JobParametersBuilder();
            for (int i = 1; i < args.length; i++) {
                int eq = args[i].indexOf('=');
                if (eq > 0) {
                    params.addString(args[i].substring(0, eq), args[i].substring(eq + 1));
                }
            }
            JobExecution execution = ctx.getBean(JobLauncher.class).run(job, params.toJobParameters());
            System.exit(execution.getStatus() == BatchStatus.COMPLETED ? 0 : 1);
        }
    }
}
