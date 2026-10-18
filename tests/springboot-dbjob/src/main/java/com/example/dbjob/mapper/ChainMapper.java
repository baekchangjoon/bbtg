package com.example.dbjob.mapper;

import org.apache.ibatis.annotations.Param;

public interface ChainMapper {
    void insert(@Param("id") String id, @Param("step") String step);
}
