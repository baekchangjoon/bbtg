package com.example.settle.model;

import java.math.BigDecimal;

/** Java 8 호환 — 기준 fixture 의 record 를 POJO 로 옮겼다 (MyBatis 가 setter 로 매핑한다). */
public class Order {
    private String orderId;
    private String partnerId;
    private BigDecimal amountUsd;
    private String status;

    public String getOrderId() { return orderId; }
    public void setOrderId(String orderId) { this.orderId = orderId; }
    public String getPartnerId() { return partnerId; }
    public void setPartnerId(String partnerId) { this.partnerId = partnerId; }
    public BigDecimal getAmountUsd() { return amountUsd; }
    public void setAmountUsd(BigDecimal amountUsd) { this.amountUsd = amountUsd; }
    public String getStatus() { return status; }
    public void setStatus(String status) { this.status = status; }
}
