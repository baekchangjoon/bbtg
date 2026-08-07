package com.example.order.model;

public class OrderRequest {
    private Long partnerId;
    private String phone;
    private String giftNo;
    private int amount;

    public Long getPartnerId() { return partnerId; }
    public void setPartnerId(Long partnerId) { this.partnerId = partnerId; }
    public String getPhone() { return phone; }
    public void setPhone(String phone) { this.phone = phone; }
    public String getGiftNo() { return giftNo; }
    public void setGiftNo(String giftNo) { this.giftNo = giftNo; }
    public int getAmount() { return amount; }
    public void setAmount(int amount) { this.amount = amount; }
}
