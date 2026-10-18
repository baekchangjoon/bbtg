package com.example.order.mapper;

import org.apache.ibatis.annotations.Param;

public interface StatsMapper {
    void increment(@Param("day") String day);
}
