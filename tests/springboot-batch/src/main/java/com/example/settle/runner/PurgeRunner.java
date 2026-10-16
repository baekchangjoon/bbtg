package com.example.settle.runner;

import java.util.List;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.boot.ExitCodeGenerator;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

/** 만료 주문 삭제 Runner. --mode=purge|dry-run. 알 수 없는 mode 는 exit 2. */
@Component
public class PurgeRunner implements ApplicationRunner, ExitCodeGenerator {
    private final JdbcTemplate jdbc;
    private int exitCode = 0;

    public PurgeRunner(JdbcTemplate jdbc) { this.jdbc = jdbc; }

    @Override
    public void run(ApplicationArguments args) {
        if (!args.containsOption("mode")) {
            return;                                                       // Spring Batch Job 실행 시에는 아무것도 하지 않는다
        }
        List<String> modes = args.getOptionValues("mode");
        String mode = modes.isEmpty() ? "" : modes.get(0);
        if ("purge".equals(mode)) {
            int deleted = jdbc.update("DELETE FROM ORDERS WHERE STATUS = 'EXPIRED'");
            System.out.println("PURGE deleted=" + deleted);
        } else if ("dry-run".equals(mode)) {
            Integer count = jdbc.queryForObject("SELECT COUNT(*) FROM ORDERS WHERE STATUS = 'EXPIRED'", Integer.class);
            System.out.println("DRY-RUN wouldDelete=" + count);
        } else {
            System.err.println("unknown mode: " + mode);
            exitCode = 2;
        }
    }

    @Override
    public int getExitCode() { return exitCode; }
}
