package com.example.order.external;

import java.net.HttpURLConnection;
import java.net.URL;

/**
 * SMS 발송 어댑터 — new 인스턴스로 생성하여 사용하는 외부 연동 패턴.
 * DI로 주입받지 않고 Controller에서 직접 new SmsAdapter()로 생성.
 */
public class SmsAdapter {

    private static final String SMS_API_URL = "https://sms.example.com/send";

    public void sendOrderConfirmation(String phone, String orderId) {
        try {
            URL url = new URL(SMS_API_URL);
            HttpURLConnection conn = (HttpURLConnection) url.openConnection();
            conn.setRequestMethod("POST");
            conn.setDoOutput(true);
            conn.getOutputStream().write(("{\"phone\":\"" + phone + "\",\"orderId\":\"" + orderId + "\"}").getBytes());
            conn.getResponseCode();
            conn.disconnect();
        } catch (Exception e) {
            // SMS 실패는 무시
        }
    }
}
