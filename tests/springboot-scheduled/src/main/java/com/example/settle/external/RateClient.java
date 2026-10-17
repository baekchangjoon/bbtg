package com.example.settle.external;

import java.math.BigDecimal;
import java.util.Map;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

@Component
public class RateClient {
    private final RestClient restClient = RestClient.create();

    @Value("${settlement.rate-url}")
    private String rateUrl;

    /** 환율 조회. 외부가 5xx 를 주면 RateUnavailableException. */
    public BigDecimal getRate(String currency) {
        Map<?, ?> body = restClient.get()
                .uri(rateUrl + "/rates/{currency}", currency)
                .retrieve()
                .onStatus(status -> status.is5xxServerError(), (request, response) -> {
                    throw new RateUnavailableException("rate service 5xx: " + response.getStatusCode());
                })
                .body(Map.class);
        if (body == null || body.get("rate") == null) {
            throw new RateUnavailableException("empty rate body for " + currency);
        }
        return new BigDecimal(body.get("rate").toString());
    }
}
