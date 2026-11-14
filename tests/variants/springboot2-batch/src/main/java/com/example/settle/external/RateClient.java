package com.example.settle.external;

import java.math.BigDecimal;
import java.util.Map;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.HttpServerErrorException;
import org.springframework.web.client.RestTemplate;
import com.example.settle.batch.RateUnavailableException;

@Component
public class RateClient {
    private final RestTemplate restTemplate;

    @Value("${settlement.rate-url}")
    private String rateUrl;

    public RateClient(RestTemplate restTemplate) { this.restTemplate = restTemplate; }

    /** 환율 조회. 외부가 5xx 를 주면 RateUnavailableException (skip 대상). */
    public BigDecimal getRate(String currency, String orderId) {
        try {
            Map<?, ?> body = restTemplate.getForObject(rateUrl + "/rates/" + currency + "?ref=" + orderId, Map.class);
            if (body == null || body.get("rate") == null) {
                throw new RateUnavailableException("empty rate body for " + currency);
            }
            return new BigDecimal(body.get("rate").toString());
        } catch (HttpServerErrorException e) {
            throw new RateUnavailableException("rate service 5xx: " + e.getStatusCode());
        }
    }
}
