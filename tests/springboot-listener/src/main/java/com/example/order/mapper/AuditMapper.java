package com.example.order.mapper;

import org.apache.ibatis.annotations.Param;

public interface AuditMapper {
    void add(@Param("n") int n);
}
