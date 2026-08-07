package com.example.legacy.mapper;

import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Param;

import java.util.Map;

@Mapper
public interface AuthMapper {

    Map<String, Object> findByToken(@Param("token") String token);
}
