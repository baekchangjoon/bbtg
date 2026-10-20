package com.example.st;

import java.io.FileInputStream;
import java.io.InputStream;
import java.util.Properties;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.JobParametersBuilder;
import org.springframework.batch.core.launch.JobLauncher;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;
import org.springframework.core.env.PropertiesPropertySource;

public class FsMain {
    public static void main(String[] args) throws Exception {
        Properties props = new Properties();
        try (InputStream in = new FileInputStream("/etc/app/db.properties")) {
            props.load(in);
        }
        try (AnnotationConfigApplicationContext ctx = new AnnotationConfigApplicationContext()) {
            ctx.getEnvironment().getPropertySources().addFirst(new PropertiesPropertySource("fs", props));
            ctx.register(FsJobConfig.class);
            ctx.refresh();
            JobParametersBuilder params = new JobParametersBuilder();
            for (String arg : args) {
                int eq = arg.indexOf('=');
                if (eq > 0) {
                    params.addString(arg.substring(0, eq), arg.substring(eq + 1));
                }
            }
            ctx.getBean(JobLauncher.class).run(ctx.getBean("fsJob", Job.class), params.toJobParameters());
        }
    }
}
