package com.example.dbjob.mapper;

import org.apache.ibatis.annotations.Param;

public interface ExpiringMapper {
    int deleteExpired();
}
