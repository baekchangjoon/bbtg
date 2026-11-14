package com.example.mm.common;

import java.math.BigDecimal;
import java.math.RoundingMode;

/** 금액 유틸 — main 없는 공용 라이브러리 모듈. */
public final class Money {
    private Money() {
    }

    public static BigDecimal scale(BigDecimal amount) {
        return amount.setScale(2, RoundingMode.HALF_UP);
    }

    public static BigDecimal fee(BigDecimal amount, BigDecimal rate) {
        return scale(amount.multiply(rate));
    }
}
