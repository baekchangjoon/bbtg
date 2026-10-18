package com.example.order.listener;

public class InvalidOrderException extends RuntimeException {
    public InvalidOrderException(String orderId) {
        super("invalid order: " + orderId);
    }
}
