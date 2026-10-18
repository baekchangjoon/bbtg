package com.example.order.partner;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

@Component
public class PartnerClient {

    private final RestClient client;

    public PartnerClient(RestClient.Builder builder, @Value("${app.partner.base-url}") String baseUrl) {
        this.client = builder.baseUrl(baseUrl).build();
    }

    /** POST {base}/t/{tid}/approve — tid 는 paymentId 의 첫 '-' 앞부분. 응답 본문이 partner_ref 다. */
    public String approve(String paymentId) {
        int dash = paymentId.indexOf('-');
        String tid = dash < 0 ? paymentId : paymentId.substring(0, dash);
        return client.post().uri("/t/{tid}/approve", tid).body(paymentId).retrieve().body(String.class);
    }
}
