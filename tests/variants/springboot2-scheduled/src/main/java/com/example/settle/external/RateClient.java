package com.example.settle.external;

import java.math.BigDecimal;
import java.util.Map;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.HttpServerErrorException;
import org.springframework.web.client.RestTemplate;

@Component
public class RateClient {
    private final RestTemplate restTemplate = new RestTemplate();

    @Value("${settlement.rate-url}")
    private String rateUrl;

    /** 환율 조회. 외부가 5xx 를 주면 RateUnavailableException. */
    public BigDecimal getRate(String currency) {
        Map<?, ?> body;
        try {
            body = restTemplate.getForObject(rateUrl + "/rates/{currency}", Map.class, currency);
        } catch (HttpServerErrorException e) {
            throw new RateUnavailableException("rate service 5xx: " + e.getStatusCode());
        }
        if (body == null || body.get("rate") == null) {
            throw new RateUnavailableException("empty rate body for " + currency);
        }
        return new BigDecimal(body.get("rate").toString());
    }
}
