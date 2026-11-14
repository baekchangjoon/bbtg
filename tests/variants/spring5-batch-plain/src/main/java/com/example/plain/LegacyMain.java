package com.example.plain;

import com.example.plain.config.LegacyJobConfig;
import java.io.InputStream;
import java.util.Properties;
import org.springframework.batch.core.BatchStatus;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.JobExecution;
import org.springframework.batch.core.JobParametersBuilder;
import org.springframework.batch.core.launch.JobLauncher;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;
import org.springframework.core.env.PropertiesPropertySource;

/** classpath 의 legacy-db.properties 를 직접 읽어 Environment 맨 앞에 둔다 — -D 로는 덮을 수 없고 overlay 파일로만 바뀐다. */
public class LegacyMain {
    public static void main(String[] args) throws Exception {
        Properties legacy = new Properties();
        try (InputStream in = LegacyMain.class.getClassLoader().getResourceAsStream("legacy-db.properties")) {
            legacy.load(in);
        }
        try (AnnotationConfigApplicationContext ctx = new AnnotationConfigApplicationContext()) {
            ctx.getEnvironment().getPropertySources().addFirst(new PropertiesPropertySource("legacy", legacy));
            ctx.register(LegacyJobConfig.class);
            ctx.refresh();
            Job job = ctx.getBean("legacyExport", Job.class);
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
