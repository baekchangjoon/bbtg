package com.example.order.mapper;

import java.math.BigDecimal;
import org.apache.ibatis.annotations.Param;

public interface OrderLedgerMapper {
    void upsert(@Param("orderId") String orderId, @Param("amount") BigDecimal amount);
}
