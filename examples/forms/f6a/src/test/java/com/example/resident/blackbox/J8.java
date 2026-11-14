package com.example.resident.blackbox;
// bbtg-support-version: 4d

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.ByteBuffer;
import java.nio.CharBuffer;
import java.nio.charset.Charset;
import java.nio.charset.CodingErrorAction;
import java.nio.charset.MalformedInputException;
import java.nio.charset.StandardCharsets;
import java.nio.charset.UnmappableCharacterException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Collection;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

/** JDK 9~11 편의 API 의 Java 8 대응 (bbtg 지원 클래스 공용 헬퍼, 4d). 동작은 JDK 11 의 같은 이름 메서드와 같다 —
 *  불변 컬렉션(null 원소·중복 키 거부), 문자열 공백 판정은 Character.isWhitespace(코드 포인트), 파일 읽기·쓰기는 잘못된 바이트·문자를 거부한다.
 *  호출은 항상 `J8.listOf(…)` 처럼 J8 수신자로 한다. 내부 클래스 import 없음. */
final class J8 {
    private J8() {}

    /** List.of 대응 — 불변, null 원소면 NullPointerException. */
    @SafeVarargs
    static <T> List<T> listOf(T... xs) {
        List<T> out = new ArrayList<>(xs.length);
        for (T x : xs) out.add(Objects.requireNonNull(x));
        return Collections.unmodifiableList(out);
    }

    /** Map.of 대응 (k1, v1, k2, v2, …) — 삽입 순서 불변 맵. 홀수 인자·중복 키면 IllegalArgumentException, null 키·값이면 NullPointerException. */
    @SuppressWarnings("unchecked")
    static <K, V> Map<K, V> mapOf(Object... kv) {
        if (kv.length % 2 != 0) throw new IllegalArgumentException("mapOf needs key/value pairs: " + kv.length + " arguments");
        Map<K, V> out = new LinkedHashMap<>();
        for (int i = 0; i < kv.length; i += 2) {
            K k = (K) Objects.requireNonNull(kv[i]);
            V v = (V) Objects.requireNonNull(kv[i + 1]);
            if (out.put(k, v) != null) throw new IllegalArgumentException("duplicate key: " + k);
        }
        return Collections.unmodifiableMap(out);
    }

    /** Set.of 대응 — 불변(반복 순서는 인자 순서), null 이면 NullPointerException, 중복이면 IllegalArgumentException. */
    @SafeVarargs
    static <T> Set<T> setOf(T... xs) {
        Set<T> out = new LinkedHashSet<>();
        for (T x : xs) {
            if (!out.add(Objects.requireNonNull(x))) throw new IllegalArgumentException("duplicate element: " + x);
        }
        return Collections.unmodifiableSet(out);
    }

    /** List.copyOf 대응 — 불변 사본, null 원소면 NullPointerException. */
    static <T> List<T> copyOf(Collection<? extends T> c) {
        List<T> out = new ArrayList<>(c.size());
        for (T x : c) out.add(Objects.requireNonNull(x));
        return Collections.unmodifiableList(out);
    }

    /** String.isBlank 대응 — 비었거나 모든 코드 포인트가 Character.isWhitespace. */
    static boolean isBlank(String s) {
        return firstNonWhitespace(s) == s.length();
    }

    /** String.strip 대응 (Character.isWhitespace 기준 — trim 과 달리 U+2003 등도 지운다). */
    static String strip(String s) {
        int start = firstNonWhitespace(s);
        if (start == s.length()) return "";
        return s.substring(start, lastNonWhitespace(s));
    }

    static String stripLeading(String s) {
        return s.substring(firstNonWhitespace(s));
    }

    static String stripTrailing(String s) {
        return s.substring(0, lastNonWhitespace(s));
    }

    private static int firstNonWhitespace(String s) {
        int i = 0;
        while (i < s.length()) {
            int cp = s.codePointAt(i);
            if (!Character.isWhitespace(cp)) break;
            i += Character.charCount(cp);
        }
        return i;
    }

    /** 마지막 비공백 코드 포인트 다음 인덱스 (모두 공백이면 0). */
    private static int lastNonWhitespace(String s) {
        int i = s.length();
        while (i > 0) {
            int cp = s.codePointBefore(i);
            if (!Character.isWhitespace(cp)) break;
            i -= Character.charCount(cp);
        }
        return i;
    }

    /** String.repeat 대응 — n < 0 이면 IllegalArgumentException, 결과가 int 범위를 넘으면 OutOfMemoryError. */
    static String repeat(String s, int n) {
        if (n < 0) throw new IllegalArgumentException("count is negative: " + n);
        if (n == 0 || s.isEmpty()) return "";
        if (n == 1) return s;
        if ((long) s.length() * n > Integer.MAX_VALUE)
            throw new OutOfMemoryError("Repeating " + s.length() + " bytes String " + n + " times will produce a String exceeding maximum size.");
        StringBuilder sb = new StringBuilder(s.length() * n);
        for (int i = 0; i < n; i++) sb.append(s);
        return sb.toString();
    }

    /** String.lines 대응 — \n, \r, \r\n 으로 나누고 끝 줄바꿈 뒤의 빈 줄은 넣지 않는다 ("" → 빈 목록). 반환 목록은 수정 가능. */
    static List<String> lines(String s) {
        List<String> out = new ArrayList<>();
        int start = 0;
        int i = 0;
        while (i < s.length()) {
            char c = s.charAt(i);
            if (c == '\n' || c == '\r') {
                out.add(s.substring(start, i));
                if (c == '\r' && i + 1 < s.length() && s.charAt(i + 1) == '\n') i++;
                start = i + 1;
            }
            i++;
        }
        if (start < s.length()) out.add(s.substring(start));
        return out;
    }

    /** Files.readString(p) 대응 (UTF-8) — 잘못된 바이트면 MalformedInputException. */
    static String readString(Path p) throws IOException {
        return readString(p, StandardCharsets.UTF_8);
    }

    /** Files.readString(p, cs) 대응 — 잘못된·매핑 불가 바이트면 CharacterCodingException. */
    static String readString(Path p, Charset cs) throws IOException {
        return cs.newDecoder().onMalformedInput(CodingErrorAction.REPORT).onUnmappableCharacter(CodingErrorAction.REPORT)
                .decode(ByteBuffer.wrap(Files.readAllBytes(p))).toString();
    }

    /** Files.writeString(p, s) 대응 (UTF-8, CREATE·TRUNCATE_EXISTING·WRITE) — 짝 없는 서로게이트면 UnmappableCharacterException. */
    static void writeString(Path p, String s) throws IOException {
        writeString(p, s, StandardCharsets.UTF_8);
    }

    /** Files.writeString(p, s, cs) 대응 — 인코딩할 수 없는 문자면 CharacterCodingException(치환하지 않는다). */
    static void writeString(Path p, String s, Charset cs) throws IOException {
        ByteBuffer bb;
        try {
            bb = cs.newEncoder().onMalformedInput(CodingErrorAction.REPORT).onUnmappableCharacter(CodingErrorAction.REPORT).encode(CharBuffer.wrap(s));
        } catch (MalformedInputException loneSurrogate) {        // JDK Files.writeString 은 짝 없는 서로게이트를 UnmappableCharacterException 으로 낸다
            throw new UnmappableCharacterException(loneSurrogate.getInputLength());
        }
        byte[] bytes = new byte[bb.remaining()];
        bb.get(bytes);
        Files.write(p, bytes);
    }

    /** InputStream.readAllBytes 대응 (스트림은 닫지 않는다). */
    static byte[] readAllBytes(InputStream in) throws IOException {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        transferTo(in, out);
        return out.toByteArray();
    }

    /** InputStream.transferTo 대응 — 옮긴 바이트 수 (두 스트림 모두 닫지 않는다). */
    static long transferTo(InputStream in, OutputStream out) throws IOException {
        Objects.requireNonNull(out, "out");
        byte[] buf = new byte[8192];
        long total = 0;
        int n;
        while ((n = in.read(buf, 0, buf.length)) >= 0) {
            out.write(buf, 0, n);
            total += n;
        }
        return total;
    }

    /** overlay 원본을 찾을 리소스 루트 (4d §5.6, 실행기가 -Dbbtg.resource.roots 로 넘긴다) — File.pathSeparator 구분, 프로젝트 루트 기준 상대.
     *  프로퍼티가 없거나 비면 [projectRoot/src/main/resources]. 결과는 절대·정규화 경로의 불변 목록. */
    static List<Path> resourceRoots(Path projectRoot) {
        Path base = projectRoot.toAbsolutePath().normalize();
        String raw = System.getProperty("bbtg.resource.roots");
        List<Path> out = new ArrayList<>();
        if (raw != null) {
            for (String item : raw.split(java.util.regex.Pattern.quote(java.io.File.pathSeparator))) {
                String rel = item.trim();
                if (!rel.isEmpty()) out.add(base.resolve(rel).normalize());
            }
        }
        if (out.isEmpty()) out.add(base.resolve("src/main/resources").normalize());
        return Collections.unmodifiableList(out);
    }

    /** rel(classpath 상대)이 처음으로 일반 파일로 있는 루트의 경로 — 루트 밖을 가리키면 그 루트는 건너뛴다. 없으면 null. */
    static Path findResource(List<Path> roots, String rel) {
        for (Path root : roots) {
            Path cand = root.resolve(rel).normalize();
            if (cand.startsWith(root) && Files.isRegularFile(cand)) return cand;
        }
        return null;
    }

    /** 오류 문구용 루트 목록 — 프로젝트 루트 기준 상대 경로를 ", " 로 잇는다 (기본값이면 "src/main/resources"). */
    static String rootsLabel(Path projectRoot, List<Path> roots) {
        Path base = projectRoot.toAbsolutePath().normalize();
        StringBuilder sb = new StringBuilder();
        for (Path root : roots) {
            if (sb.length() > 0) sb.append(", ");
            sb.append((root.startsWith(base) ? base.relativize(root) : root).toString().replace('\\', '/'));
        }
        return sb.toString();
    }
}
