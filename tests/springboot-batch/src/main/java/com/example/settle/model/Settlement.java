package com.example.settle.model;

import java.math.BigDecimal;

public class Settlement {
    private String orderId;
    private String partnerId;
    private BigDecimal amountKrw;
    private BigDecimal feeKrw;
    private BigDecimal rate;
    public String getOrderId() { return orderId; }
    public void setOrderId(String v) { orderId = v; }
    public String getPartnerId() { return partnerId; }
    public void setPartnerId(String v) { partnerId = v; }
    public BigDecimal getAmountKrw() { return amountKrw; }
    public void setAmountKrw(BigDecimal v) { amountKrw = v; }
    public BigDecimal getFeeKrw() { return feeKrw; }
    public void setFeeKrw(BigDecimal v) { feeKrw = v; }
    public BigDecimal getRate() { return rate; }
    public void setRate(BigDecimal v) { rate = v; }
}
