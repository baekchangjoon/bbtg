package com.example.eclipse;

import java.util.Map;
import javax.sql.DataSource;
import org.springframework.batch.core.StepContribution;
import org.springframework.batch.core.launch.support.CommandLineJobRunner;
import org.springframework.batch.core.scope.context.ChunkContext;
import org.springframework.batch.core.step.tasklet.Tasklet;
import org.springframework.batch.repeat.RepeatStatus;
import org.springframework.jdbc.core.JdbcTemplate;

/** F2 fixture: CommandLineJobRunner 로 XML Job(exportJob)을 실행한다. 사용법: BatchMain [key=value ...] */
public class BatchMain {
    public static void main(String[] args) throws Exception {
        String[] runnerArgs = new String[args.length + 2];
        runnerArgs[0] = "jobs.xml";
        runnerArgs[1] = "exportJob";
        System.arraycopy(args, 0, runnerArgs, 2, args.length);
        CommandLineJobRunner.main(runnerArgs);
    }

    public static class ExportTasklet implements Tasklet {
        private final JdbcTemplate jdbcTemplate;

        public ExportTasklet(DataSource dataSource) {
            this.jdbcTemplate = new JdbcTemplate(dataSource);
        }

        @Override
        public RepeatStatus execute(StepContribution contribution, ChunkContext chunkContext) {
            String batchKey = (String) chunkContext.getStepContext().getJobParameters().get("batchKey");
            for (Map<String, Object> row : jdbcTemplate.queryForList("SELECT id, name FROM eclipse_source WHERE batch_key = ?", batchKey)) {
                jdbcTemplate.update("INSERT INTO eclipse_export (source_id, batch_key, name) VALUES (?, ?, ?)",
                        row.get("id"), batchKey, row.get("name"));
            }
            return RepeatStatus.FINISHED;
        }
    }
}
