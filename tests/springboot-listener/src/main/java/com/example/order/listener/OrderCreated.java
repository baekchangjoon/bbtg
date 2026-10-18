package com.example.order.listener;

import java.math.BigDecimal;

public record OrderCreated(String orderId, BigDecimal amount) { }
