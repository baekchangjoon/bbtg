package com.example.legacy.mapper;

import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Param;

import java.util.Map;

@Mapper
public interface UserMapper {

    Map<String, Object> findById(@Param("userId") String userId);

    Map<String, Object> findByEmail(@Param("email") String email);

    void insertUser(@Param("userName") String userName,
                    @Param("email") String email,
                    @Param("phone") String phone);
}
