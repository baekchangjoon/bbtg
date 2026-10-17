package com.example.settle.blackbox;

import java.io.IOException;
import java.math.BigDecimal;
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
 *  1차 Db 의 static API 는 그대로 두고(고정 테스트 호환), 리소스 읽기·SQL 분할은 Db 의 static 헬퍼를 재사용한다. 내부 클래스 import 없음. */
final class SchemaDb {
    private static final Pattern PLACEHOLDER = Pattern.compile("\\$\\{([A-Z_]+)}");
    private final String url, user, password;

    SchemaDb(String url, String user, String password) { this.url = url; this.user = user; this.password = password; }

    String url() { return url; }

    /** 접속 재시도 — 컨테이너 DB 초기화가 끝날 때까지 Db.CONNECT_TIMEOUT_MS 동안 1초 간격. */
    Connection connect() throws SQLException, InterruptedException {
        long deadline = System.currentTimeMillis() + Db.CONNECT_TIMEOUT_MS;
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
        executeScript(Db.resource(resourcePath), params);
    }

    void executeScript(String script, Map<String, String> params) throws SQLException, InterruptedException {
        try (Connection c = connect()) {
            for (String statement : Db.splitSqlStatements(script)) {
                List<String> values = new ArrayList<>();
                Matcher m = PLACEHOLDER.matcher(statement);
                StringBuilder sql = new StringBuilder();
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
}
