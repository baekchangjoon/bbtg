package com.example.settle.model;

import java.math.BigDecimal;

public record Order(String orderId, String partnerId, BigDecimal amountUsd, String status) {
}
