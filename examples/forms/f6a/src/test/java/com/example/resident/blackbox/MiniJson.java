package com.example.resident.blackbox;
// bbtg-support-version: 4d
// bbtg support class — copied by generate-scheduled-tests

import java.util.*;

/** 의존성 없는 최소 JSON 파서 — 객체/배열/문자열/숫자/불리언/null. batch-map 읽기 전용. */
final class MiniJson {
    private final String s; private int i;
    private MiniJson(String s) { this.s = s; }
    static Map<String, Object> parse(String json) { MiniJson p = new MiniJson(json); Object v = p.value(); if (!(v instanceof Map)) throw new IllegalArgumentException("JSON 객체가 아님"); return map(v); }
    @SuppressWarnings("unchecked") static Map<String, Object> map(Object o) { return o instanceof Map ? (Map<String, Object>) o : Collections.emptyMap(); }
    @SuppressWarnings("unchecked") static List<Object> list(Object o) { return o instanceof List ? (List<Object>) o : Collections.emptyList(); }
    static String str(Object o) { return o == null ? null : String.valueOf(o); }
    private void ws() { while (i < s.length() && Character.isWhitespace(s.charAt(i))) i++; }
    private Object value() {
        ws(); char c = s.charAt(i);
        if (c == '{') { i++; Map<String, Object> m = new LinkedHashMap<>(); ws(); if (s.charAt(i) == '}') { i++; return m; }
            while (true) { ws(); String k = string(); ws(); expect(':'); m.put(k, value()); ws(); if (s.charAt(i) == ',') { i++; continue; } expect('}'); return m; } }
        if (c == '[') { i++; List<Object> l = new ArrayList<>(); ws(); if (s.charAt(i) == ']') { i++; return l; }
            while (true) { l.add(value()); ws(); if (s.charAt(i) == ',') { i++; continue; } expect(']'); return l; } }
        if (c == '"') return string();
        if (s.startsWith("true", i)) { i += 4; return Boolean.TRUE; }
        if (s.startsWith("false", i)) { i += 5; return Boolean.FALSE; }
        if (s.startsWith("null", i)) { i += 4; return null; }
        int st = i; while (i < s.length() && "+-0123456789.eE".indexOf(s.charAt(i)) >= 0) i++;
        String num = s.substring(st, i); return num.contains(".") || num.contains("e") || num.contains("E") ? (Object) Double.parseDouble(num) : (Object) Long.parseLong(num);
    }
    private String string() {
        expect('"'); StringBuilder b = new StringBuilder();
        while (true) { char c = s.charAt(i++);
            if (c == '"') return b.toString();
            if (c != '\\') { b.append(c); continue; }
            char e = s.charAt(i++);
            switch (e) { case 'n': b.append('\n'); break; case 't': b.append('\t'); break; case 'r': b.append('\r'); break; case 'b': b.append('\b'); break; case 'f': b.append('\f'); break;
                case 'u': b.append((char) Integer.parseInt(s.substring(i, i + 4), 16)); i += 4; break; default: b.append(e); } }
    }
    private void expect(char c) { ws(); if (s.charAt(i) != c) throw new IllegalArgumentException("JSON 구문 오류 @" + i + ": '" + c + "' 기대, '" + s.charAt(i) + "'"); i++; }
}
