package com.example.resident.blackbox;
// bbtg-support-version: 4d

import java.io.IOException;
import java.nio.channels.FileChannel;
import java.nio.ByteBuffer;
import java.nio.channels.FileLock;
import java.nio.charset.CodingErrorAction;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.nio.file.StandardOpenOption;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.SQLException;
import java.sql.Statement;
import java.util.LinkedHashSet;
import java.util.Set;
import java.util.concurrent.locks.ReentrantLock;

/** 테스트별 DB 스키마 격리 (bbtg 공통 템플릿 common_lib/java_templates — generate-scheduled-tests·generate-batch-tests 등이 복사, MySQL/MariaDB; selftest 는 H2 dialect).
 *  레지스트리 예약(+) → CREATE → GRANT → DDL; 실패 시 DROP IF EXISTS 보상 + 레지스트리 해제(-). 내부 클래스 import 없음. */
final class TestSchema implements AutoCloseable {
    private static final ReentrantLock REG_LOCK = new ReentrantLock();
    static final String DIALECT = System.getProperty("test.schema.dialect", "mysql");
    private final String name;
    private final String hostUrl, containerUrl;
    private boolean dropped;

    private TestSchema(String name, String hostUrl, String containerUrl) { this.name = name; this.hostUrl = hostUrl; this.containerUrl = containerUrl; }

    static String schemaName(String base, String tid) {
        String b = base.length() > 40 ? base.substring(0, 40) : base;        // 40 + 1 + tid(≤19) ≤ 60 < 64 (MySQL 식별자 한도)
        return b + "_" + tid;
    }

    // --- dialect seam (부록 B.8): 운영은 mysql(MariaDB 동일), selftest 는 h2 ---
    static String createSql(String n) { return "h2".equals(DIALECT) ? "CREATE SCHEMA \"" + n + "\"" : "CREATE DATABASE `" + n + "`"; }
    static String dropSql(String n) { return "h2".equals(DIALECT) ? "DROP SCHEMA IF EXISTS \"" + n + "\" CASCADE" : "DROP DATABASE IF EXISTS `" + n + "`"; }
    static String useSql(String n) { return "h2".equals(DIALECT) ? "SET SCHEMA \"" + n + "\"" : "USE `" + n + "`"; }
    /** MySQL/MariaDB 1007 ER_DB_CREATE_EXISTS 만 already-exists 로 본다 (HY000 전반은 아님), H2 는 90078. */
    static boolean alreadyExists(SQLException e) { return "h2".equals(DIALECT) ? e.getErrorCode() == 90078 : e.getErrorCode() == 1007; }
    static boolean grantEnabled() { return Boolean.parseBoolean(System.getProperty("test.schema.grant", "true")); }

    static TestSchema create(String tid) throws SQLException, IOException, InterruptedException {
        String base = System.getProperty("test.schema.base", "settledb");
        String name = schemaName(base, tid);
        String appUser = System.getProperty("test.db.user");
        registry("+" + name);                                             // CREATE 보다 먼저 — 중단 창 없음 (REQ-130a)
        long t0 = System.nanoTime();
        try {
            long pause = Long.parseLong(System.getProperty("test.schema.pause-before-create-ms", "0"));
            if (pause > 0) Thread.sleep(pause);                           // selftest 크래시 시험: 예약 뒤 kill -9 → '+' 만 (인터럽트면 아래 보상으로 '-')
            createAndApply(name, appUser);
        } catch (SQLException | IOException | RuntimeException | InterruptedException failure) {
            compensateDrop(name);
            registry("-" + name);
            throw failure;
        }
        System.out.println("TestSchema created " + name + " in " + (System.nanoTime() - t0) / 1_000_000 + "ms");
        return new TestSchema(name, rewriteDb(System.getProperty("test.db.url"), name),
                rewriteDb(System.getProperty("test.schema.container-url", "jdbc:mysql://db:3306/" + base), name));
    }

    private static void createAndApply(String name, String appUser) throws SQLException, IOException, InterruptedException {
        try (Connection admin = adminConnection()) {
            try (Statement st = admin.createStatement()) {
                try {
                    st.executeUpdate(createSql(name));
                } catch (SQLException exists) {                               // 같은 run-id 재사용으로 남은 스키마 — 한 번 비우고 재시도
                    if (!alreadyExists(exists)) throw exists;
                    st.executeUpdate(dropSql(name));
                    st.executeUpdate(createSql(name));
                }
                trace("CREATE " + name);
                if (grantEnabled()) {
                    st.executeUpdate("GRANT ALL ON `" + name + "`.* TO '" + appUser + "'@'%'");
                    trace("GRANT " + name + " " + appUser);
                } else {
                    trace("GRANT skipped (test.schema.grant=false)");
                }
            }
            applyDdl(admin, name);
        }
    }

    static void applyDdl(Connection admin, String name) throws SQLException, IOException {
        String strategy = System.getProperty("test.schema.ddl-strategy", "files");
        for (String f : System.getProperty("test.schema.ddl", "").split(",")) {
            if (isBlank(f)) continue;
            if ("app_migration".equals(strategy) && !isInfraDdl(f)) { trace("DDL skipped (app_migration) " + f); continue; }   // 앱 마이그레이션이 업무 테이블을 만든다 (REQ-130d)
            String script = readUtf8(Paths.get(f.trim()));
            try (Statement st = admin.createStatement()) {
                st.execute(useSql(name));
                for (String sql : SchemaDb.splitSqlStatements(script)) st.execute(sql);
            }
            trace("DDL " + f);
        }
    }

    /** String.isBlank 와 같은 판정(Character.isWhitespace 코드 포인트) — Java 8, 자립형이라 J8 에 기대지 않는다(SchemaDb·TestSchema 만으로 컴파일). */
    private static boolean isBlank(String s) {
        for (int i = 0; i < s.length(); ) {
            int cp = s.codePointAt(i);
            if (!Character.isWhitespace(cp)) return false;
            i += Character.charCount(cp);
        }
        return true;
    }

    /** Files.readString(p, UTF_8) 와 같다 — 잘못된 UTF-8 이면 MalformedInputException (치환하지 않는다). */
    private static String readUtf8(Path p) throws IOException {
        return StandardCharsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT).onUnmappableCharacter(CodingErrorAction.REPORT)
                .decode(ByteBuffer.wrap(Files.readAllBytes(p))).toString();
    }

    /** 앱 마이그레이션이 만들지 않는 인프라 DDL(ShedLock·QRTZ_*·Spring Batch 메타·db-scheduler)인가 — 파일 이름만 본다(상위 디렉터리 이름 무관,
     *  Python startup_probe.is_infra_ddl 과 같은 규칙). */
    static boolean isInfraDdl(String file) {
        String n = Paths.get(file.trim()).getFileName().toString();
        return n.contains("shedlock") || n.contains("quartz") || n.contains("spring-batch") || n.contains("dbscheduler");
    }

    /** JDBC URL 의 DB 명을 스키마로 바꾸고 세션 TZ 를 UTC 로 고정한다 (spec §2.3 시계 규칙). H2 는 ;SCHEMA= 부착. */
    static String rewriteDb(String jdbcUrl, String name) {
        if (jdbcUrl == null) return null;
        if (jdbcUrl.startsWith("jdbc:h2:")) {
            String stripped = jdbcUrl.replaceAll(";SCHEMA=[^;]*", "");
            return stripped + ";SCHEMA=" + name;
        }
        String url = jdbcUrl.replaceFirst("(jdbc:(?:mysql|mariadb)://[^/]+/)[^?]+", "$1" + name);
        if (!url.contains("connectionTimeZone=") && !url.contains("timezone=")) url += (url.contains("?") ? "&" : "?") + "connectionTimeZone=UTC";
        return url;
    }

    private static void compensateDrop(String name) {
        try (Connection admin = adminConnection(); Statement st = admin.createStatement()) {
            st.executeUpdate(dropSql(name));
            trace("compensate DROP " + name);
        } catch (SQLException e) {
            trace("compensate DROP failed " + name + ": " + e.getMessage());  /* 누수 게이트가 잔존을 드러낸다 */
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }

    /** admin 접속 재시도 — 기본 SchemaDb.CONNECT_TIMEOUT_MS, test.schema.connect-timeout-ms 로 단축 가능(selftest).
     *  비밀번호는 -Dtest.db.admin.password, 없으면 env BBTG_DB_ADMIN_PASSWORD (4c run-batch-job: 관리자 비밀번호를 argv 대신 env 로만 넘긴다). */
    static Connection adminConnection() throws SQLException, InterruptedException {
        long deadline = System.currentTimeMillis() + Long.getLong("test.schema.connect-timeout-ms", SchemaDb.CONNECT_TIMEOUT_MS);
        String pw = System.getProperty("test.db.admin.password");
        if (pw == null) pw = System.getenv("BBTG_DB_ADMIN_PASSWORD");
        while (true) {
            try {
                return DriverManager.getConnection(System.getProperty("test.db.admin.url", System.getProperty("test.db.url")),
                        System.getProperty("test.db.admin.user"), pw);
            } catch (SQLException e) {
                if (System.currentTimeMillis() >= deadline) throw e;
                Thread.sleep(1_000);
            }
        }
    }

    /** append-only 레지스트리: JVM 전역 락 + FileChannel.lock (포크된 JVM 간) — 줄 단위라 찢어지지 않는다 (REQ-131). */
    static void registry(String line) throws IOException {
        String path = System.getProperty("test.schema.registry", "");
        if (path.isEmpty()) return;
        REG_LOCK.lock();
        try (FileChannel ch = FileChannel.open(Paths.get(path), StandardOpenOption.CREATE, StandardOpenOption.WRITE, StandardOpenOption.APPEND)) {
            try (FileLock lock = ch.lock()) { ch.write(StandardCharsets.UTF_8.encode(line + "\n")); }
        } finally { REG_LOCK.unlock(); }
    }

    /** 레지스트리의 +/- 를 상쇄한 잔존 스키마 집합. */
    static Set<String> residual(Path registry) throws IOException {
        Set<String> live = new LinkedHashSet<>();
        if (!Files.exists(registry)) return live;
        for (String l : Files.readAllLines(registry, StandardCharsets.UTF_8)) {
            if (l.startsWith("+")) live.add(l.substring(1));
            else if (l.startsWith("-")) live.remove(l.substring(1));
        }
        return live;
    }

    private static void trace(String step) {
        if (Boolean.getBoolean("test.schema.trace")) System.out.println("TestSchema: " + step);
    }

    /** 스키마별 인스턴스 JDBC 헬퍼 (앱 사용자 자격). 비밀번호는 -Dtest.db.password, 없으면 env BBTG_DB_PASSWORD(4c: 실행기가 argv 대신 env 로만),
     *  그것도 없으면 env BBTG_SCHED_DB_PASSWORD (4b 비 Boot: run-scheduled-job 이 runtime.json container_db.password 를 env 로만 넘긴다). */
    SchemaDb db() {
        String pw = System.getProperty("test.db.password", System.getenv("BBTG_DB_PASSWORD"));
        return new SchemaDb(hostUrl, System.getProperty("test.db.user"), pw != null ? pw : System.getenv("BBTG_SCHED_DB_PASSWORD"));
    }
    String name() { return name; }
    String hostJdbcUrl() { return hostUrl; }
    String containerJdbcUrl() { return containerUrl; }

    void drop() throws SQLException, IOException, InterruptedException {
        if (dropped) return;
        try (Connection admin = adminConnection(); Statement st = admin.createStatement()) { st.executeUpdate(dropSql(name)); }
        registry("-" + name);
        dropped = true;
    }

    @Override public void close() throws SQLException, IOException, InterruptedException { drop(); }

    /** selftest: --infra <file…> — 파일마다 isInfraDdl 결과(true|false)를 한 줄씩 출력한다 (REQ-328e). */
    public static void main(String[] a) {
        if (a.length >= 1 && "--infra".equals(a[0])) for (int i = 1; i < a.length; i++) System.out.println(isInfraDdl(a[i]));
    }
}
