package com.example.order.mapper;

import org.apache.ibatis.annotations.Param;

public interface CouponMapper {
    void insert(@Param("code") String code);
}
