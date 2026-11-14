package bbtg.selftest;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.util.ArrayList;
import java.util.List;
import java.util.Set;
import java.util.concurrent.atomic.AtomicInteger;

/** TestSchema 자식 JVM 진입점 (REQ-130·131·136). H2(MySQL 모드) + -Dtest.schema.dialect=h2 -Dtest.schema.grant=false 로 실행한다.
 *  --create <tid> | --exists <name> | --suite <workDir> | --mysql-units. 결과는 "R <key>=<value>". */
public class SchemaProbe {
    static void r(String key, Object value) { System.out.println("R " + key + "=" + value); System.out.flush(); }

    static boolean exists(String name) throws SQLException, InterruptedException {
        try (Connection c = TestSchema.adminConnection();
             PreparedStatement ps = c.prepareStatement("SELECT COUNT(*) FROM INFORMATION_SCHEMA.SCHEMATA WHERE SCHEMA_NAME = ?")) {
            ps.setString(1, name);
            try (ResultSet rs = ps.executeQuery()) { rs.next(); return rs.getInt(1) > 0; }
        }
    }

    static long tableCount(String schema, String table) throws SQLException, InterruptedException {
        try (Connection c = TestSchema.adminConnection();
             PreparedStatement ps = c.prepareStatement("SELECT COUNT(*) FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_SCHEMA = ? AND TABLE_NAME = ?")) {
            ps.setString(1, schema);
            ps.setString(2, table);
            try (ResultSet rs = ps.executeQuery()) { rs.next(); return rs.getLong(1); }
        }
    }

    public static void main(String[] a) throws Exception {
        switch (a[0]) {
            case "--create": {
                try {
                    TestSchema s = TestSchema.create(a[1]);
                    r("created", s.name());
                } catch (Exception e) {
                    r("failed", e.getClass().getName());
                }
                return;
            }
            case "--interrupt": {                                       // '+' 기록 뒤 pause 중 인터럽트 → '-' 도 기록돼야 한다
                Thread worker = new Thread(() -> {
                    try {
                        TestSchema.create(a[1]);
                        r("interrupt", "none");
                    } catch (InterruptedException e) {
                        r("interrupt", "InterruptedException");
                    } catch (Exception e) {
                        r("interrupt", e.getClass().getName());
                    }
                });
                worker.start();
                Path reg = Paths.get(System.getProperty("test.schema.registry"));
                long deadline = System.currentTimeMillis() + 20_000;
                while (System.currentTimeMillis() < deadline && !(Files.exists(reg) && !J8.isBlank(J8.readString(reg)))) Thread.sleep(20);
                worker.interrupt();
                worker.join(20_000);
                return;
            }
            case "--exists": {
                r("exists", exists(a[1]));
                return;
            }
            case "--mysql-units": {
                r("dialect", TestSchema.DIALECT);
                r("alreadyExists1049", TestSchema.alreadyExists(new SQLException("", "HY000", 1049)));
                r("alreadyExists1007", TestSchema.alreadyExists(new SQLException("", "HY000", 1007)));
                r("hostUrl", TestSchema.rewriteDb("jdbc:mysql://localhost:13307/settledb?useSSL=false", "settledb_T1"));
                r("containerUrl", TestSchema.rewriteDb("jdbc:mysql://db:3306/settledb", "settledb_T1"));
                r("keepTz", TestSchema.rewriteDb("jdbc:mariadb://db:3306/settledb?timezone=UTC", "settledb_T1"));
                String n = TestSchema.schemaName(J8.repeat("x", 55), "Tabcdefghij12340001");
                r("nameLen", n.length());
                r("namePrefix40", n.startsWith(J8.repeat("x", 40) + "_T"));
                r("name", n);
                return;
            }
            case "--suite": {
                suite(Paths.get(a[1]));
                return;
            }
            default:
                throw new IllegalArgumentException(a[0]);
        }
    }

    static void suite(Path work) throws Exception {
        Path biz = work.resolve("01-schema.sql"), shed = work.resolve("02-shedlock.sql"), broken = work.resolve("09-broken.sql");
        J8.writeString(biz, "CREATE TABLE ORDERS (ID INT PRIMARY KEY, NOTE VARCHAR(20));\nINSERT INTO ORDERS VALUES (1, 'a;b');\n", StandardCharsets.UTF_8);
        J8.writeString(shed, "CREATE TABLE shedlock (name VARCHAR(64) PRIMARY KEY, lock_until TIMESTAMP(3), locked_at TIMESTAMP(3), locked_by VARCHAR(255));\n", StandardCharsets.UTF_8);
        J8.writeString(broken, "CREATE TABLE OK1 (ID INT);\nCREATE TABLEX BROKEN;\n", StandardCharsets.UTF_8);

        // (b)(e) 정상 생성: 순서 로그 + DDL 적용 + URL
        System.setProperty("test.schema.registry", work.resolve("reg-b.txt").toString());
        System.setProperty("test.schema.ddl", biz + "," + shed);
        System.setProperty("test.schema.ddl-strategy", "files");
        System.out.println("--- b");
        try (TestSchema s = TestSchema.create("T10")) {
            r("b.name", s.name());
            r("b.ordersRows", s.db().count("SELECT COUNT(*) FROM ORDERS"));
            r("b.hostUrl", s.hostJdbcUrl());
            r("b.containerUrl", s.containerJdbcUrl());
        }
        r("b.existsAfterClose", exists("settledb_T10"));
        r("b.registry", String.join("|", Files.readAllLines(work.resolve("reg-b.txt"))));

        // (c) 깨진 DDL → DROP + '-' + 예외
        System.setProperty("test.schema.registry", work.resolve("reg-c.txt").toString());
        System.setProperty("test.schema.ddl", biz + "," + broken);
        System.out.println("--- c");
        try {
            TestSchema.create("T11");
            r("c.thrown", "none");
        } catch (SQLException e) {
            r("c.thrown", e.getClass().getSimpleName());
        }
        r("c.exists", exists("settledb_T11"));
        r("c.registry", String.join("|", Files.readAllLines(work.resolve("reg-c.txt"))));

        // (d) app_migration → 업무 DDL 건너뜀, shedlock 만
        System.setProperty("test.schema.registry", work.resolve("reg-d.txt").toString());
        System.setProperty("test.schema.ddl", biz + "," + shed);
        System.setProperty("test.schema.ddl-strategy", "app_migration");
        System.out.println("--- d");
        try (TestSchema s = TestSchema.create("T12")) {
            r("d.orders", tableCount(s.name(), "ORDERS"));
            r("d.shedlock", tableCount(s.name(), "shedlock"));
        }
        // (h) 인프라 DDL 판정은 파일 이름만 — 상위 디렉터리 quartz-settle 의 업무 DDL 은 건너뛰고, Spring Batch 메타 DDL 은 적용 (최종 리뷰 #6·#7)
        Path qdir = Files.createDirectories(work.resolve("quartz-settle"));
        Path qbiz = qdir.resolve("00-init-schema.sql"), qbatch = qdir.resolve("01-spring-batch-schema.sql");
        J8.writeString(qbiz, "CREATE TABLE INVOICE (ID INT PRIMARY KEY);\n", StandardCharsets.UTF_8);
        J8.writeString(qbatch, "CREATE TABLE BATCH_JOB_INSTANCE (JOB_INSTANCE_ID BIGINT PRIMARY KEY);\n", StandardCharsets.UTF_8);
        System.setProperty("test.schema.registry", work.resolve("reg-h.txt").toString());
        System.setProperty("test.schema.ddl", qbiz + "," + qbatch + "," + shed);
        System.out.println("--- h");
        try (TestSchema s = TestSchema.create("T14")) {
            r("h.invoice", tableCount(s.name(), "INVOICE"));
            r("h.batch", tableCount(s.name(), "BATCH_JOB_INSTANCE"));
            r("h.shedlock", tableCount(s.name(), "shedlock"));
        }
        System.setProperty("test.schema.ddl-strategy", "files");

        // (g) 이미 존재하는 스키마 → DROP 후 재생성
        System.setProperty("test.schema.ddl", shed.toString());
        System.out.println("--- g");
        try (Connection c = TestSchema.adminConnection(); Statement st = c.createStatement()) {
            st.execute(TestSchema.createSql("settledb_T13"));
            st.execute("CREATE TABLE \"settledb_T13\".LEFTOVER (ID INT)");
        }
        try (TestSchema s = TestSchema.create("T13")) {
            r("g.created", s.name());
            r("g.leftover", tableCount(s.name(), "LEFTOVER"));
        }

        // REQ-131a: 8스레드 × 100회 create/drop
        Path reg = work.resolve("reg-131.txt");
        System.setProperty("test.schema.registry", reg.toString());
        System.setProperty("test.schema.ddl", "");
        System.setProperty("test.schema.trace", "false");
        System.out.println("--- 131a");
        AtomicInteger errors = new AtomicInteger();
        List<Thread> threads = new ArrayList<>();
        for (int t = 0; t < 8; t++) {
            final int tn = t;
            Thread th = new Thread(() -> {
                for (int i = 0; i < 100; i++) {
                    try (TestSchema s = TestSchema.create(String.format("TC%d%03d", tn, i))) {
                        s.name();
                    } catch (Exception e) {
                        errors.incrementAndGet();
                        System.out.println("131a error " + e);
                    }
                }
            });
            threads.add(th);
            th.start();
        }
        for (Thread th : threads) th.join();
        List<String> lines = Files.readAllLines(reg);
        long torn = lines.stream().filter(l -> !l.matches("[+-]settledb_TC\\d{4}")).count();
        Set<String> residual = TestSchema.residual(reg);
        r("131a.errors", errors.get());
        r("131a.lines", lines.size());
        r("131a.plus", lines.stream().filter(l -> l.startsWith("+")).count());
        r("131a.minus", lines.stream().filter(l -> l.startsWith("-")).count());
        r("131a.torn", torn);
        r("131a.residual", residual.size());
    }
}
