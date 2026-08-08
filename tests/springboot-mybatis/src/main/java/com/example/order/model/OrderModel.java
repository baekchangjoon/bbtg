package com.example.order.model;

import java.util.Map;

public class OrderModel {

    private String orderId;
    private String phone;
    private String giftNo;
    private int amount;
    private String status;

    public static OrderModel fromRow(Map<String, Object> row) {
        if (row == null) {
            return null;
        }
        OrderModel model = new OrderModel();
        model.orderId = row.get("ORDER_ID") == null ? null : String.valueOf(row.get("ORDER_ID"));
        model.phone = (String) row.get("PHONE");
        model.giftNo = (String) row.get("GIFT_NO");
        model.amount = row.get("AMOUNT") == null ? 0 : ((Number) row.get("AMOUNT")).intValue();
        model.status = (String) row.get("STATUS");
        return model;
    }

    public String getOrderId() { return orderId; }
    public String getPhone() { return phone; }
    public String getGiftNo() { return giftNo; }
    public int getAmount() { return amount; }
    public String getStatus() { return status; }
}
