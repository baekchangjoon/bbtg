package com.example.settle.model;

public class Order {
    private String orderId;
    private String partnerId;
    private int amount;
    private String currency;
    private String status;
    public String getOrderId() { return orderId; }
    public void setOrderId(String v) { orderId = v; }
    public String getPartnerId() { return partnerId; }
    public void setPartnerId(String v) { partnerId = v; }
    public int getAmount() { return amount; }
    public void setAmount(int v) { amount = v; }
    public String getCurrency() { return currency; }
    public void setCurrency(String v) { currency = v; }
    public String getStatus() { return status; }
    public void setStatus(String v) { status = v; }
}
