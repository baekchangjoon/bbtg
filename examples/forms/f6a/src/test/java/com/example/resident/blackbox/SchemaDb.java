package com.example.resident.blackbox;
// bbtg-support-version: 4d

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.math.BigDecimal;
import java.nio.charset.StandardCharsets;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** 테스트별 스키마 전용 인스턴스 JDBC 헬퍼 (bbtg generate-scheduled-tests 템플릿). TestSchema.db() 가 돌려준다.
 *  자립형 — 1차 Db 에 의존하지 않는다(프로젝트 고유 Db 를 재사용해도 SchemaDb·TestSchema 는 그대로 컴파일된다). 리소스 읽기·SQL 분할 규칙은
 *  1차 Db 와 같다. 내부 클래스 import 없음. */
final class SchemaDb {
    /** 컨테이너 DB 초기화가 끝날 때까지의 접속 재시도 상한 (1차 Db 와 같은 값). */
    static final long CONNECT_TIMEOUT_MS = 120_000;
    private static final Pattern PLACEHOLDER = Pattern.compile("\\$\\{([A-Z_]+)}");
    private final String url, user, password;

    SchemaDb(String url, String user, String password) { this.url = url; this.user = user; this.password = password; }

    String url() { return url; }

    /** 접속 재시도 — 컨테이너 DB 초기화가 끝날 때까지 CONNECT_TIMEOUT_MS 동안 1초 간격. */
    Connection connect() throws SQLException, InterruptedException {
        long deadline = System.currentTimeMillis() + CONNECT_TIMEOUT_MS;
        while (true) {
            try {
                return DriverManager.getConnection(url, user, password);
            } catch (SQLException e) {
                if (System.currentTimeMillis() > deadline) {
                    throw e;
                }
                Thread.sleep(1_000);
            }
        }
    }

    /** 단일 문장 실행 (파라미터 바인딩). */
    void execute(String sql, Object... args) throws SQLException, InterruptedException {
        try (Connection c = connect(); PreparedStatement ps = prepare(c, sql, args)) {
            ps.execute();
        }
    }

    /** classpath SQL 리소스 실행. `${KEY}` 는 문자열 치환이 아니라 PreparedStatement 파라미터로 바인딩한다 (Db.execute 와 같은 규칙). */
    void executeFile(String resourcePath, Map<String, String> params) throws SQLException, InterruptedException, IOException {
        executeScript(resource(resourcePath), params);
    }

    void executeScript(String script, Map<String, String> params) throws SQLException, InterruptedException {
        try (Connection c = connect()) {
            for (String statement : splitSqlStatements(script)) {
                List<String> values = new ArrayList<>();
                Matcher m = PLACEHOLDER.matcher(statement);
                StringBuffer sql = new StringBuffer();             // Java 8 Matcher.appendReplacement 는 StringBuffer 만 받는다
                while (m.find()) {
                    String key = m.group(1);
                    if (!params.containsKey(key)) {
                        throw new IllegalArgumentException("SQL 플레이스홀더 값 없음: ${" + key + "}");
                    }
                    values.add(params.get(key));
                    m.appendReplacement(sql, "?");
                }
                m.appendTail(sql);
                try (PreparedStatement ps = c.prepareStatement(sql.toString())) {
                    for (int i = 0; i < values.size(); i++) {
                        ps.setString(i + 1, values.get(i));
                    }
                    ps.execute();
                }
            }
        }
    }

    int update(String sql, Object... args) throws SQLException, InterruptedException {
        try (Connection c = connect(); PreparedStatement ps = prepare(c, sql, args)) {
            return ps.executeUpdate();
        }
    }

    long count(String sql, Object... args) throws SQLException, InterruptedException {
        try (Connection c = connect(); PreparedStatement ps = prepare(c, sql, args); ResultSet rs = ps.executeQuery()) {
            if (!rs.next()) {
                throw new AssertionError("COUNT 결과 행 없음: " + sql);
            }
            return rs.getLong(1);
        }
    }

    /** 단일 값 조회 — 행이 없으면 null. */
    BigDecimal decimal(String sql, Object... args) throws SQLException, InterruptedException {
        try (Connection c = connect(); PreparedStatement ps = prepare(c, sql, args); ResultSet rs = ps.executeQuery()) {
            return rs.next() ? rs.getBigDecimal(1) : null;
        }
    }

    /** 단일 값 조회 — 행이 없으면 null. */
    String string(String sql, Object... args) throws SQLException, InterruptedException {
        try (Connection c = connect(); PreparedStatement ps = prepare(c, sql, args); ResultSet rs = ps.executeQuery()) {
            return rs.next() ? rs.getString(1) : null;
        }
    }

    /** 첫 컬럼 전체 — 행이 없으면 빈 목록. */
    List<String> strings(String sql, Object... args) throws SQLException, InterruptedException {
        List<String> out = new ArrayList<>();
        try (Connection c = connect(); PreparedStatement ps = prepare(c, sql, args); ResultSet rs = ps.executeQuery()) {
            while (rs.next()) {
                out.add(rs.getString(1));
            }
        }
        return out;
    }

    private static PreparedStatement prepare(Connection c, String sql, Object... args) throws SQLException {
        PreparedStatement ps = c.prepareStatement(sql);
        for (int i = 0; i < args.length; i++) {
            ps.setObject(i + 1, args[i]);
        }
        return ps;
    }

    /** classpath 리소스를 UTF-8 문자열로 읽는다. */
    static String resource(String path) throws IOException {
        try (InputStream in = SchemaDb.class.getClassLoader().getResourceAsStream(path)) {
            if (in == null) {
                throw new IllegalArgumentException("classpath 리소스 없음: " + path);
            }
            return new String(readAll(in), StandardCharsets.UTF_8);
        }
    }

    /** InputStream 전체 (Java 8 — InputStream.readAllBytes 대응; 다른 지원 클래스에 기대지 않는다). */
    private static byte[] readAll(InputStream in) throws IOException {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] buf = new byte[8192];
        int n;
        while ((n = in.read(buf)) >= 0) {
            out.write(buf, 0, n);
        }
        return out.toByteArray();
    }

    /** 따옴표·주석 인지 분할 — 문자열 리터럴 안의 세미콜론에서 문장을 끊지 않는다 (1차 Db.splitSqlStatements 와 같은 규칙). */
    static List<String> splitSqlStatements(String script) {
        List<String> out = new ArrayList<>();
        StringBuilder cur = new StringBuilder();
        char quote = 0;
        for (int i = 0; i < script.length(); i++) {
            char ch = script.charAt(i);
            if (quote != 0) {
                cur.append(ch);
                if (ch == quote) {
                    quote = 0;
                }
                continue;
            }
            if (ch == '-' && i + 1 < script.length() && script.charAt(i + 1) == '-') {
                while (i < script.length() && script.charAt(i) != '\n') {
                    i++;
                }
                cur.append('\n');
                continue;
            }
            if (ch == '\'' || ch == '"' || ch == '`') {
                quote = ch;
                cur.append(ch);
                continue;
            }
            if (ch == ';') {
                addIfNotBlank(out, cur);
                cur.setLength(0);
                continue;
            }
            cur.append(ch);
        }
        addIfNotBlank(out, cur);
        return out;
    }

    private static void addIfNotBlank(List<String> out, StringBuilder statement) {
        String s = statement.toString().trim();
        if (!s.isEmpty()) {
            out.add(s);
        }
    }
}
