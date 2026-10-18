package com.example.order.mapper;

import org.apache.ibatis.annotations.Param;

public interface PaymentMapper {
    void insert(@Param("paymentId") String paymentId, @Param("status") String status, @Param("ref") String ref);
}
