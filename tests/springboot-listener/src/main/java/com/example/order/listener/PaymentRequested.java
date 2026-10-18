package com.example.order.listener;

import java.math.BigDecimal;

public record PaymentRequested(String paymentId, BigDecimal amount) { }
