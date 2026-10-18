package com.example.dbjob.mapper;

import org.apache.ibatis.annotations.Param;

public interface HeartbeatMapper {
    void insert(@Param("id") String id);
}
