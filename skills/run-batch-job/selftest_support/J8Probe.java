package bbtg.selftest;

import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.OpenOption;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * J8·J8Http 동작 프로브 (run-batch-job selftest 전용, 4d Task 8 — REQ-601b). javac --release 8 로 컴파일한 같은 바이트코드를
 * JDK 17 과 JDK 8 에서 돌려 출력이 같은지 본다.
 *   behavior      : J8 구현으로 입력 20여 개의 결과를 한 줄씩 찍는다.
 *   behavior-ref  : 같은 입력을 JDK 11+ 실제 메서드(리플렉션 — --release 8 로 컴파일 가능)로 찍는다(JDK 11+ 에서만). behavior 와 같아야 한다.
 *   http          : 로컬 com.sun.net.httpserver.HttpServer 에 J8Http 로 GET/POST/DELETE·charset·302·500·타임아웃을 보낸다.
 * 출력은 ASCII 만(비ASCII 는 \\uXXXX) — JDK 8/17 의 stdout 기본 인코딩 차이를 피한다.
 */
public final class J8Probe {
    /** J8 와 JDK 11 의 같은 연산 — 두 구현을 같은 입력으로 돌린다. */
    interface Ops {
        List<Object> listOf(Object... xs) throws Exception;
        Map<Object, Object> mapOf(Object... kv) throws Exception;
        Set<Object> setOf(Object... xs) throws Exception;
        boolean isBlank(String s) throws Exception;
        String strip(String s) throws Exception;
        String stripLeading(String s) throws Exception;
        String stripTrailing(String s) throws Exception;
        String repeat(String s, int n) throws Exception;
        List<String> lines(String s) throws Exception;
        String readString(Path p) throws Exception;
        void writeString(Path p, String s) throws Exception;
        byte[] readAllBytes(InputStream in) throws Exception;
        long transferTo(InputStream in, OutputStream out) throws Exception;
        List<Object> copyOf(Collection<Object> c) throws Exception;
    }

    static final class J8Ops implements Ops {
        public List<Object> listOf(Object... xs) { return J8.listOf(xs); }
        public Map<Object, Object> mapOf(Object... kv) { return J8.mapOf(kv); }
        public Set<Object> setOf(Object... xs) { return J8.setOf(xs); }
        public boolean isBlank(String s) { return J8.isBlank(s); }
        public String strip(String s) { return J8.strip(s); }
        public String stripLeading(String s) { return J8.stripLeading(s); }
        public String stripTrailing(String s) { return J8.stripTrailing(s); }
        public String repeat(String s, int n) { return J8.repeat(s, n); }
        public List<String> lines(String s) { return J8.lines(s); }
        public String readString(Path p) throws IOException { return J8.readString(p); }
        public void writeString(Path p, String s) throws IOException { J8.writeString(p, s); }
        public byte[] readAllBytes(InputStream in) throws IOException { return J8.readAllBytes(in); }
        public long transferTo(InputStream in, OutputStream out) throws IOException { return J8.transferTo(in, out); }
        public List<Object> copyOf(Collection<Object> c) { return J8.copyOf(c); }
    }

    /** JDK 11+ 실제 메서드 — 리플렉션이라 --release 8 로 컴파일된다. InvocationTargetException 은 원인을 그대로 던진다. */
    static final class JdkOps implements Ops {
        private static Object call(Class<?> owner, Object target, String name, Class<?>[] types, Object... args) throws Exception {
            Method m = owner.getMethod(name, types);
            try {
                return m.invoke(target, args);
            } catch (InvocationTargetException e) {
                Throwable c = e.getCause();
                if (c instanceof Exception) throw (Exception) c;
                if (c instanceof Error) throw (Error) c;
                throw e;
            }
        }
        @SuppressWarnings("unchecked")
        public List<Object> listOf(Object... xs) throws Exception { return (List<Object>) call(List.class, null, "of", new Class<?>[] {Object[].class}, (Object) xs); }
        @SuppressWarnings("unchecked")
        public Map<Object, Object> mapOf(Object... kv) throws Exception {
            if (kv.length % 2 != 0) throw new IllegalArgumentException("odd");   // Map.of 는 홀수 오버로드가 없다 — J8.mapOf 계약(IAE)과 같은 입력 거부
            Class<?>[] types = new Class<?>[kv.length];
            Arrays.fill(types, Object.class);
            return (Map<Object, Object>) call(Map.class, null, "of", types, kv);
        }
        @SuppressWarnings("unchecked")
        public Set<Object> setOf(Object... xs) throws Exception { return (Set<Object>) call(Set.class, null, "of", new Class<?>[] {Object[].class}, (Object) xs); }
        public boolean isBlank(String s) throws Exception { return (Boolean) call(String.class, s, "isBlank", new Class<?>[0]); }
        public String strip(String s) throws Exception { return (String) call(String.class, s, "strip", new Class<?>[0]); }
        public String stripLeading(String s) throws Exception { return (String) call(String.class, s, "stripLeading", new Class<?>[0]); }
        public String stripTrailing(String s) throws Exception { return (String) call(String.class, s, "stripTrailing", new Class<?>[0]); }
        public String repeat(String s, int n) throws Exception { return (String) call(String.class, s, "repeat", new Class<?>[] {int.class}, n); }
        @SuppressWarnings("unchecked")
        public List<String> lines(String s) throws Exception {
            Object stream = call(String.class, s, "lines", new Class<?>[0]);
            return (List<String>) ((java.util.stream.Stream<String>) stream).collect(java.util.stream.Collectors.toList());
        }
        public String readString(Path p) throws Exception { return (String) call(Files.class, null, "readString", new Class<?>[] {Path.class}, p); }
        public void writeString(Path p, String s) throws Exception {
            call(Files.class, null, "writeString", new Class<?>[] {Path.class, CharSequence.class, OpenOption[].class}, p, s, new OpenOption[0]);
        }
        public byte[] readAllBytes(InputStream in) throws Exception { return (byte[]) call(InputStream.class, in, "readAllBytes", new Class<?>[0]); }
        public long transferTo(InputStream in, OutputStream out) throws Exception {
            return (Long) call(InputStream.class, in, "transferTo", new Class<?>[] {OutputStream.class}, out);
        }
        @SuppressWarnings("unchecked")
        public List<Object> copyOf(Collection<Object> c) throws Exception { return (List<Object>) call(List.class, null, "copyOf", new Class<?>[] {Collection.class}, c); }
    }

    interface Body { Object run() throws Exception; }

    /** 결과 또는 예외 단순명. 문자열은 따옴표로 감싸고 비ASCII 는 \\uXXXX. */
    static String show(Body b) {
        try {
            Object v = b.run();
            return v instanceof String ? "\"" + ascii((String) v) + "\"" : ascii(String.valueOf(v));
        } catch (Throwable t) {
            return t.getClass().getSimpleName();
        }
    }

    static String ascii(String s) {
        StringBuilder sb = new StringBuilder();
        for (char c : s.toCharArray()) {
            if (c < 0x20 || c > 0x7e) sb.append(String.format("\\u%04x", (int) c)); else sb.append(c);
        }
        return sb.toString();
    }

    static void behavior(final Ops o) throws IOException {
        final Path dir = Files.createTempDirectory("j8probe");
        final Path utf8 = dir.resolve("u.txt");
        Files.write(utf8, "h\u00e9llo\n\uD83D\uDE00".getBytes(StandardCharsets.UTF_8));
        final Path bad = dir.resolve("bad.txt");
        Files.write(bad, new byte[] {'a', (byte) 0xC3, (byte) 0x28});
        final Path out = dir.resolve("w.txt");
        List<String> lines = new ArrayList<>();
        lines.add("listOf(1,2)=" + show(() -> o.listOf(1, 2)));
        lines.add("listOf(1,2).add=" + show(() -> o.listOf(1, 2).add(3)));
        lines.add("listOf(null)=" + show(() -> o.listOf("a", null)));
        lines.add("listOf().size=" + show(() -> o.listOf().size()));
        lines.add("mapOf(a,1,b,2)=" + show(() -> new java.util.TreeMap<Object, Object>(o.mapOf("b", 2, "a", 1)).toString()));   // Map.of 반복 순서는 비결정 — 정렬해 비교
        lines.add("mapOf.put=" + show(() -> o.mapOf("a", 1).put("b", 2)));
        lines.add("mapOf(odd)=" + show(() -> o.mapOf("a", 1, "b")));
        lines.add("mapOf(dup)=" + show(() -> o.mapOf("a", 1, "a", 2)));
        lines.add("mapOf(nullValue)=" + show(() -> o.mapOf("a", null)));
        lines.add("setOf(x).contains=" + show(() -> o.setOf("x", "y").contains("y")));
        lines.add("setOf(dup)=" + show(() -> o.setOf("x", "x")));
        lines.add("setOf.add=" + show(() -> o.setOf("x").add("z")));
        lines.add("isBlank(\"\")=" + show(() -> o.isBlank("")));
        lines.add("isBlank(\" \\t\")=" + show(() -> o.isBlank(" \t")));
        lines.add("isBlank(\" a \")=" + show(() -> o.isBlank(" a ")));
        lines.add("isBlank(\\u2003)=" + show(() -> o.isBlank("\u2003\n")));
        lines.add("isBlank(null)=" + show(() -> o.isBlank(null)));
        lines.add("strip(\" a \")=" + show(() -> o.strip(" a ")));
        lines.add("strip(\\u2003a\\u2003)=" + show(() -> o.strip("\u2003a\u2003")));
        lines.add("strip(\\u00a0a)=" + show(() -> o.strip("\u00a0a")));
        lines.add("stripLeading(\"  a \")=" + show(() -> o.stripLeading("  a ")));
        lines.add("stripTrailing(\"  a \")=" + show(() -> o.stripTrailing("  a ")));
        lines.add("strip(\"   \")=" + show(() -> o.strip("   ")));
        lines.add("repeat(\"ab\",3)=" + show(() -> o.repeat("ab", 3)));
        lines.add("repeat(\"ab\",0)=" + show(() -> o.repeat("ab", 0)));
        lines.add("repeat(\"x\",-1)=" + show(() -> o.repeat("x", -1)));
        lines.add("lines(\"a\\nb\\r\\nc\")=" + show(() -> o.lines("a\nb\r\nc")));
        lines.add("lines(\"a\\n\\nb\\n\")=" + show(() -> o.lines("a\n\nb\n").toString()));
        lines.add("lines(\"a\\rb\\r\")=" + show(() -> o.lines("a\rb\r")));
        lines.add("lines(\"\")=" + show(() -> o.lines("")));
        lines.add("readString(utf8)=" + show(() -> o.readString(utf8)));
        lines.add("readString(malformed)=" + show(() -> o.readString(bad)));
        lines.add("writeString+read=" + show(() -> { o.writeString(out, "x\u00e9\n"); return Arrays.toString(Files.readAllBytes(out)); }));
        lines.add("writeString(loneSurrogate)=" + show(() -> { o.writeString(out, "a\uD800"); return "written"; }));
        lines.add("readAllBytes(3)=" + show(() -> Arrays.toString(o.readAllBytes(new ByteArrayInputStream(new byte[] {1, 2, 3})))));
        lines.add("readAllBytes(100000).length=" + show(() -> o.readAllBytes(new ByteArrayInputStream(new byte[100000])).length));
        lines.add("transferTo(5)=" + show(() -> {
            ByteArrayOutputStream bo = new ByteArrayOutputStream();
            long n = o.transferTo(new ByteArrayInputStream("hello".getBytes(StandardCharsets.US_ASCII)), bo);
            return n + ":" + bo.toString("US-ASCII");
        }));
        lines.add("copyOf([a,b])=" + show(() -> o.copyOf(new ArrayList<Object>(Arrays.asList("a", "b")))));
        lines.add("copyOf.add=" + show(() -> o.copyOf(new ArrayList<Object>(Arrays.asList("a"))).add("c")));
        lines.add("copyOf(null elem)=" + show(() -> o.copyOf(new ArrayList<Object>(Arrays.asList("a", null)))));
        lines.add("listOf.equals(ArrayList)=" + show(() -> o.listOf("a", "b").equals(new ArrayList<Object>(Arrays.asList("a", "b")))));
        for (String l : lines) System.out.println(l);
    }

    // ── J8Http ──

    static void respond(HttpExchange ex, int status, String contentType, byte[] body) throws IOException {
        if (contentType != null) ex.getResponseHeaders().set("Content-Type", contentType);
        ex.sendResponseHeaders(status, body.length == 0 ? -1 : body.length);
        try (OutputStream os = ex.getResponseBody()) { os.write(body); }
    }

    static void http() throws Exception {
        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/utf8", ex -> respond(ex, 200, "text/plain; charset=UTF-8", "h\u00e9llo \uD55C".getBytes(StandardCharsets.UTF_8)));
        server.createContext("/latin", ex -> respond(ex, 200, "text/plain;charset=\"ISO-8859-1\"", "caf\u00e9".getBytes(StandardCharsets.ISO_8859_1)));
        server.createContext("/nocharset", ex -> respond(ex, 200, "application/json", "{\"k\":\"\u00e9\"}".getBytes(StandardCharsets.UTF_8)));
        server.createContext("/echo", ex -> {
            byte[] in = J8.readAllBytes(ex.getRequestBody());
            String echo = ex.getRequestMethod() + "|" + ex.getRequestHeaders().getFirst("Content-Type") + "|" + ex.getRequestHeaders().getFirst("X-Test")
                    + "|" + new String(in, StandardCharsets.UTF_8);
            respond(ex, 201, "text/plain; charset=utf-8", echo.getBytes(StandardCharsets.UTF_8));
        });
        server.createContext("/redirect", ex -> {
            ex.getResponseHeaders().set("Location", "/utf8");
            respond(ex, 302, "text/plain", "moved".getBytes(StandardCharsets.UTF_8));
        });
        server.createContext("/fail", ex -> respond(ex, 500, "text/plain", "boom \u00e9".getBytes(StandardCharsets.UTF_8)));
        server.createContext("/missing", ex -> respond(ex, 404, null, new byte[0]));
        server.createContext("/slow", ex -> {
            try { Thread.sleep(3_000); } catch (InterruptedException e) { Thread.currentThread().interrupt(); }
            respond(ex, 200, "text/plain", "late".getBytes(StandardCharsets.UTF_8));
        });
        server.setExecutor(java.util.concurrent.Executors.newCachedThreadPool(r -> { Thread t = new Thread(r); t.setDaemon(true); return t; }));
        server.start();
        String base = "http://127.0.0.1:" + server.getAddress().getPort();
        final Duration t = Duration.ofSeconds(5);
        try {
            List<String> out = new ArrayList<>();
            out.add("GET utf8=" + show(() -> brief(J8Http.get(base + "/utf8", t))));
            out.add("GET latin=" + show(() -> brief(J8Http.get(base + "/latin", t))));
            out.add("GET nocharset=" + show(() -> brief(J8Http.get(base + "/nocharset", t))));
            out.add("POST echo=" + show(() -> brief(J8Http.post(base + "/echo", "application/json", "{\"v\":\"\u00e9\"}", t))));
            out.add("DELETE echo=" + show(() -> brief(J8Http.delete(base + "/echo", t))));
            Map<String, String> h = new LinkedHashMap<>();
            h.put("X-Test", "x1");
            h.put("Content-Type", "text/plain");
            out.add("SEND PUT echo=" + show(() -> brief(J8Http.send("PUT", base + "/echo", h, "b\u00e9".getBytes(StandardCharsets.UTF_8), t))));
            out.add("SEND GET+body=" + show(() -> brief(J8Http.send("GET", base + "/echo", null, new byte[] {1}, t))));
            out.add("SEND DELETE+body=" + show(() -> brief(J8Http.send("DELETE", base + "/echo", null, new byte[] {1}, t))));
            out.add("SEND PATCH=" + show(() -> brief(J8Http.send("PATCH", base + "/echo", null, null, t))));
            out.add("GET redirect=" + show(() -> brief(J8Http.get(base + "/redirect", t)) + " location=" + J8Http.get(base + "/redirect", t).headers.get("location")));
            out.add("GET fail=" + show(() -> brief(J8Http.get(base + "/fail", t))));
            out.add("GET missing=" + show(() -> brief(J8Http.get(base + "/missing", t))));
            out.add("headers ci=" + show(() -> {
                J8Http.Response r = J8Http.get(base + "/utf8", t);
                return r.headers.get("content-type") + "," + r.headers.get("CONTENT-TYPE") + ",nullKey=" + r.headers.keySet().stream().anyMatch(k -> k == null);
            }));
            out.add("headers immutable=" + show(() -> J8Http.get(base + "/utf8", t).headers.put("x", null)));
            long t0 = System.nanoTime();
            out.add("GET slow timeout=" + show(() -> brief(J8Http.get(base + "/slow", Duration.ofMillis(500)))));
            long ms = (System.nanoTime() - t0) / 1_000_000;
            out.add("timeout within 2500ms=" + (ms < 2_500));
            for (String l : out) System.out.println(l);
        } finally {
            server.stop(0);
        }
    }

    static String brief(J8Http.Response r) { return r.status + " " + r.body; }

    public static void main(String[] args) throws Exception {
        String mode = args.length > 0 ? args[0] : "behavior";
        if ("behavior".equals(mode)) behavior(new J8Ops());
        else if ("behavior-ref".equals(mode)) behavior(new JdkOps());
        else if ("http".equals(mode)) http();
        else throw new IllegalArgumentException("mode: " + mode);
    }
}
