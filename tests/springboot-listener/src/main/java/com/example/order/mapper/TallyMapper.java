package com.example.order.mapper;

import org.apache.ibatis.annotations.Param;

public interface TallyMapper {
    void increment(@Param("name") String name);
}
