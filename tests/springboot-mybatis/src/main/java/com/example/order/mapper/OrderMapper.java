package com.example.order.mapper;

import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Param;

import java.util.Map;

@Mapper
public interface OrderMapper {

    Map<String, Object> findByOrderId(@Param("orderId") String orderId);

    Map<String, Object> findByGiftNo(@Param("giftNo") String giftNo);

    void insertOrder(@Param("phone") String phone,
                     @Param("giftNo") String giftNo,
                     @Param("amount") int amount);

    Map<String, Object> getPartner(@Param("partnerId") Long partnerId);
}
