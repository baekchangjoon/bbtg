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

/** 업무 테이블 직접 JDBC 헬퍼 (bbtg 블랙박스 지원 클래스). 접속 정보는 run-batch-job 이 넘기는 -Dtest.db.* 를 쓴다. 내부 클래스 import 없음. */
final class Db {
    /** run-batch-job 은 `compose up -d` 직후 테스트를 시작하므로 MySQL 초기화(init-db) 가 끝날 때까지 접속을 재시도한다. */
    static final long CONNECT_TIMEOUT_MS = 120_000;
    private static final Pattern PLACEHOLDER = Pattern.compile("\\$\\{([A-Z_]+)}");

    private Db() {}

    static Connection connect() throws SQLException, InterruptedException {
        long deadline = System.currentTimeMillis() + CONNECT_TIMEOUT_MS;
        while (true) {
            try {
                return DriverManager.getConnection(System.getProperty("test.db.url"), System.getProperty("test.db.user"), System.getProperty("test.db.password", System.getenv("BBTG_DB_PASSWORD")));
            } catch (SQLException e) {
                if (System.currentTimeMillis() > deadline) {
                    throw e;
                }
                Thread.sleep(1_000);
            }
        }
    }

    /** classpath 리소스(sql/…, wiremock/…)를 UTF-8 문자열로 읽는다. */
    static String resource(String path) throws IOException {
        try (InputStream in = Db.class.getClassLoader().getResourceAsStream(path)) {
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

    /** SQL 스크립트 실행. `${KEY}` 플레이스홀더는 문자열 치환이 아니라 PreparedStatement 파라미터로 바인딩한다. */
    static void execute(String script, Map<String, String> params) throws SQLException, InterruptedException {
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
                    ps.executeUpdate();
                }
            }
        }
    }

    /** 단일 DML (파라미터 바인딩). */
    static int update(String sql, Object... args) throws SQLException, InterruptedException {
        try (Connection c = connect(); PreparedStatement ps = prepare(c, sql, args)) {
            return ps.executeUpdate();
        }
    }

    static long count(String sql, Object... args) throws SQLException, InterruptedException {
        try (Connection c = connect(); PreparedStatement ps = prepare(c, sql, args); ResultSet rs = ps.executeQuery()) {
            if (!rs.next()) {
                throw new AssertionError("COUNT 결과 행 없음: " + sql);
            }
            return rs.getLong(1);
        }
    }

    /** 단일 값 조회 — 행이 없으면 null. */
    static BigDecimal decimal(String sql, Object... args) throws SQLException, InterruptedException {
        try (Connection c = connect(); PreparedStatement ps = prepare(c, sql, args); ResultSet rs = ps.executeQuery()) {
            return rs.next() ? rs.getBigDecimal(1) : null;
        }
    }

    /** 단일 값 조회 — 행이 없으면 null. */
    static String string(String sql, Object... args) throws SQLException, InterruptedException {
        try (Connection c = connect(); PreparedStatement ps = prepare(c, sql, args); ResultSet rs = ps.executeQuery()) {
            return rs.next() ? rs.getString(1) : null;
        }
    }

    private static PreparedStatement prepare(Connection c, String sql, Object... args) throws SQLException {
        PreparedStatement ps = c.prepareStatement(sql);
        for (int i = 0; i < args.length; i++) {
            ps.setObject(i + 1, args[i]);
        }
        return ps;
    }

    /** 따옴표·주석 인지 분할 — 문자열 리터럴 안의 세미콜론에서 문장을 끊지 않는다 (generate-tests SKILL.md splitSqlStatements). */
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
