package com.example.legacy.external;

import java.net.HttpURLConnection;
import java.net.URL;
import java.io.BufferedReader;
import java.io.InputStreamReader;

/**
 * 레거시 외부 API 클라이언트 — static 메서드로 호출하는 패턴.
 * detect-external-calls에서 static_call로 탐지됨.
 */
public class LegacyApiClient {

    private static final String API_URL = "http://legacy.example.com/api";

    public static String syncUser(String userName) {
        try {
            URL url = new URL(API_URL + "/sync?user=" + userName);
            HttpURLConnection conn = (HttpURLConnection) url.openConnection();
            conn.setRequestMethod("GET");
            BufferedReader reader = new BufferedReader(new InputStreamReader(conn.getInputStream()));
            String result = reader.readLine();
            reader.close();
            conn.disconnect();
            return result;
        } catch (Exception e) {
            return "SYNC_FAILED";
        }
    }
}
