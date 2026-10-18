package com.example.dbjob.mapper;

import org.apache.ibatis.annotations.Param;

public interface MailLogMapper {
    void insert(@Param("mailId") String mailId, @Param("status") String status);
}
