package com.example.order.external;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestTemplate;

import java.util.HashMap;
import java.util.Map;

@Component
public class PaymentClient {

    private final RestTemplate restTemplate;

    @Value("${payment.api.url}")
    private String paymentApiUrl;

    public PaymentClient(RestTemplate restTemplate) {
        this.restTemplate = restTemplate;
    }

    public PaymentResult requestPayment(String orderId, int amount) {
        Map<String, Object> body = new HashMap<>();
        body.put("orderId", orderId);
        body.put("amount", amount);

        var response = restTemplate.postForEntity(paymentApiUrl + "/pay", body, Map.class);
        PaymentResult result = new PaymentResult();
        result.setStatus((String) response.getBody().get("status"));
        result.setTransactionId((String) response.getBody().get("transactionId"));
        return result;
    }

    public static class PaymentResult {
        private String status;
        private String transactionId;

        public String getStatus() { return status; }
        public void setStatus(String status) { this.status = status; }
        public String getTransactionId() { return transactionId; }
        public void setTransactionId(String transactionId) { this.transactionId = transactionId; }
    }
}
