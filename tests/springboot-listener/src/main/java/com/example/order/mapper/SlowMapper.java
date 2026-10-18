package com.example.order.mapper;

import org.apache.ibatis.annotations.Param;

public interface SlowMapper {
    void mark(@Param("id") String id);
}
