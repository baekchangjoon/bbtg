package com.example.dbjob.mapper;

import org.apache.ibatis.annotations.Param;

public interface NotificationMapper {
    void insert(@Param("userId") String userId);
}
