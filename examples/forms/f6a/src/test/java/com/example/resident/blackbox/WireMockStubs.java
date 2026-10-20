package com.example.resident.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** WireMock admin REST 헬퍼 (bbtg 블랙박스 지원 클래스). 스텁은 등록 id 로만 지운다 — 병렬 테스트를 깨는 resetAll 은 쓰지 않는다. */
final class WireMockStubs {
    private static final HttpClient HTTP = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(10)).build();
    private static final Pattern ID = Pattern.compile("\"id\"\\s*:\\s*\"([0-9a-fA-F-]{36})\"");
    private static final Pattern COUNT = Pattern.compile("\"count\"\\s*:\\s*(\\d+)");

    private WireMockStubs() {}

    static String baseUrl() { return System.getProperty("test.wiremock.url", "http://localhost:9091"); }

    /** 스텁 등록 → WireMock 이 부여한 mapping id. */
    static String register(String mappingJson) throws IOException, InterruptedException {
        HttpResponse<String> r = send(HttpRequest.newBuilder(URI.create(baseUrl() + "/__admin/mappings"))
                .header("Content-Type", "application/json").POST(HttpRequest.BodyPublishers.ofString(mappingJson)));
        if (r.statusCode() != 201) {
            throw new AssertionError("WireMock 스텁 등록 실패 status=" + r.statusCode() + " body=" + r.body());
        }
        Matcher m = ID.matcher(r.body());
        if (!m.find()) {
            throw new AssertionError("WireMock 응답에 mapping id 없음: " + r.body());
        }
        return m.group(1);
    }

    static void remove(String mappingId) throws IOException, InterruptedException {
        HttpResponse<String> r = send(HttpRequest.newBuilder(URI.create(baseUrl() + "/__admin/mappings/" + mappingId)).DELETE());
        if (r.statusCode() != 200 && r.statusCode() != 404) {
            throw new AssertionError("WireMock 스텁 삭제 실패 id=" + mappingId + " status=" + r.statusCode());
        }
    }

    /** GET urlPath 요청 수 단언 (O4). tid 프리픽스 경로라 다른 테스트의 요청과 섞이지 않는다. */
    static void verifyCount(int expected, String urlPath) throws IOException, InterruptedException {
        assertEquals(expected, count(urlPath), "WireMock 요청 수 " + urlPath);
    }

    /** GET urlPath 요청 수 (하한 단언처럼 정확한 건수를 정할 수 없을 때). */
    static int count(String urlPath) throws IOException, InterruptedException {
        return count("GET", urlPath);
    }

    /** method(GET·POST…) + urlPath 요청 수 — POST 로 호출하는 외부 API(예: 리스너의 파트너 승인)의 재시도 횟수 단언용. */
    static int count(String method, String urlPath) throws IOException, InterruptedException {
        String body = countBody(method, urlPath);
        HttpResponse<String> r = send(HttpRequest.newBuilder(URI.create(baseUrl() + "/__admin/requests/count"))
                .header("Content-Type", "application/json").POST(HttpRequest.BodyPublishers.ofString(body)));
        Matcher m = COUNT.matcher(r.body());
        if (r.statusCode() != 200 || !m.find()) {
            throw new AssertionError("WireMock 요청 수 조회 실패 status=" + r.statusCode() + " body=" + r.body());
        }
        return Integer.parseInt(m.group(1));
    }

    /** /__admin/requests/count 요청 본문 (순수 함수). */
    static String countBody(String method, String urlPath) {
        return "{\"method\":\"" + method + "\",\"urlPath\":\"" + urlPath + "\"}";
    }

    private static HttpResponse<String> send(HttpRequest.Builder builder) throws IOException, InterruptedException {
        return HTTP.send(builder.timeout(Duration.ofSeconds(30)).build(), HttpResponse.BodyHandlers.ofString());
    }
}
