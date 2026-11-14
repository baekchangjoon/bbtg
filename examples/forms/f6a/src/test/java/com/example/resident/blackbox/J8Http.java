package com.example.resident.blackbox;
// bbtg-support-version: 4d

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.Charset;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;

/** java.net.http.HttpClient 대신 쓰는 Java 8 HTTP 헬퍼 (bbtg 지원 클래스 공용, 4d — HttpURLConnection 기반). HttpClient 기본 동작과 맞춘다:
 *  리다이렉트를 따르지 않고(Redirect.NEVER), 4xx/5xx 도 예외 없이 Response 로 돌려주며(본문은 error stream), 응답 본문은 Content-Type 의
 *  charset(없거나 모르는 이름이면 UTF-8)으로, 요청 본문은 UTF-8 로 인코딩한다. 연결·읽기 타임아웃은 모두 timeout 이고 넘으면
 *  java.net.SocketTimeoutException(IOException)이 난다. 헤더 맵은 이름 대소문자를 무시하는 불변 맵(상태줄의 null 키 없음). 내부 클래스 import 없음. */
final class J8Http {
    private J8Http() {}

    private static final java.util.Set<String> SUPPORTED_METHODS =
            new java.util.HashSet<>(java.util.Arrays.asList("GET", "POST", "PUT", "DELETE", "HEAD", "OPTIONS", "TRACE"));

    static final class Response {
        final int status;
        final String body;
        final Map<String, List<String>> headers;

        Response(int status, String body, Map<String, List<String>> headers) {
            this.status = status;
            this.body = body;
            this.headers = headers;
        }

        @Override public String toString() { return "Response[status=" + status + ", body=" + body + "]"; }
    }

    static Response get(String url, Duration timeout) throws IOException {
        return send("GET", url, Collections.<String, String>emptyMap(), null, timeout);
    }

    static Response post(String url, String contentType, String body, Duration timeout) throws IOException {
        Map<String, String> headers = new TreeMap<>(String.CASE_INSENSITIVE_ORDER);
        if (contentType != null) headers.put("Content-Type", contentType);
        return send("POST", url, headers, body == null ? new byte[0] : body.getBytes(StandardCharsets.UTF_8), timeout);
    }

    static Response delete(String url, Duration timeout) throws IOException {
        return send("DELETE", url, Collections.<String, String>emptyMap(), null, timeout);
    }

    /** body == null 이면 요청 본문 없음. headers 는 요청 헤더(null 이면 없음).
     *  HttpURLConnection 의 한계를 조용히 다른 요청으로 바꾸지 않도록 미리 거부한다(IllegalArgumentException): 본문 있는 GET(HttpURLConnection 은
     *  POST 로 바꿔 보낸다), 본문 있는 DELETE(JDK 8 은 ProtocolException), PATCH 등 HttpURLConnection 이 모르는 메서드
     *  (GET·POST·PUT·DELETE·HEAD·OPTIONS·TRACE 만). 현재 지원 클래스는 GET·POST·DELETE 만 쓴다. */
    static Response send(String method, String url, Map<String, String> headers, byte[] body, Duration timeout) throws IOException {
        if (!SUPPORTED_METHODS.contains(method))
            throw new IllegalArgumentException("J8Http: HTTP method not supported by HttpURLConnection: " + method);
        if (body != null && ("GET".equals(method) || "DELETE".equals(method) || "HEAD".equals(method)))
            throw new IllegalArgumentException("J8Http: " + method + " with a request body is not supported (HttpURLConnection would change or reject it)");
        int millis = (int) Math.min(Integer.MAX_VALUE, Math.max(1L, timeout.toMillis()));   // 0 은 무한 대기라 쓰지 않는다
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        try {
            c.setInstanceFollowRedirects(false);
            c.setUseCaches(false);
            c.setConnectTimeout(millis);
            c.setReadTimeout(millis);
            c.setRequestMethod(method);
            if (headers != null) {
                for (Map.Entry<String, String> h : headers.entrySet()) c.setRequestProperty(h.getKey(), h.getValue());
            }
            if (body != null) {
                c.setDoOutput(true);
                c.setFixedLengthStreamingMode(body.length);
                try (OutputStream os = c.getOutputStream()) { os.write(body); }
            }
            int status = c.getResponseCode();
            InputStream in = status >= 400 ? c.getErrorStream() : c.getInputStream();
            byte[] bytes = new byte[0];
            if (in != null) {
                try (InputStream stream = in) { bytes = readAll(stream); }
            }
            return new Response(status, new String(bytes, charsetOf(c.getContentType())), headersOf(c.getHeaderFields()));
        } catch (IOException | RuntimeException e) {
            c.disconnect();                                   // 실패한 연결은 keep-alive 풀에 돌려주지 않는다
            throw e;
        }
    }

    /** Content-Type 의 charset 파라미터 — 없거나 지원하지 않는 이름이면 UTF-8 (HttpClient BodyHandlers.ofString 과 같음). */
    static Charset charsetOf(String contentType) {
        if (contentType == null) return StandardCharsets.UTF_8;
        for (String part : contentType.split(";")) {
            String p = part.trim();
            if (p.regionMatches(true, 0, "charset=", 0, 8)) {
                String name = p.substring(8).trim();
                if (name.length() >= 2 && name.startsWith("\"") && name.endsWith("\"")) name = name.substring(1, name.length() - 1);
                try {
                    return Charset.forName(name);
                } catch (IllegalArgumentException unsupported) {   // IllegalCharsetName·UnsupportedCharset
                    return StandardCharsets.UTF_8;
                }
            }
        }
        return StandardCharsets.UTF_8;
    }

    private static Map<String, List<String>> headersOf(Map<String, List<String>> raw) {
        Map<String, List<String>> out = new TreeMap<>(String.CASE_INSENSITIVE_ORDER);
        for (Map.Entry<String, List<String>> e : raw.entrySet()) {
            if (e.getKey() == null) continue;                 // 상태줄
            List<String> values = out.get(e.getKey());
            if (values == null) out.put(e.getKey(), values = new ArrayList<>());
            values.addAll(e.getValue());
        }
        for (Map.Entry<String, List<String>> e : out.entrySet()) e.setValue(Collections.unmodifiableList(e.getValue()));
        return Collections.unmodifiableMap(out);
    }

    private static byte[] readAll(InputStream in) throws IOException {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] buf = new byte[8192];
        int n;
        while ((n = in.read(buf)) >= 0) out.write(buf, 0, n);
        return out.toByteArray();
    }
}
