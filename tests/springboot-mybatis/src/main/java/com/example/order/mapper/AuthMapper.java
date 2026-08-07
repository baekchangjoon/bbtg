package com.example.order.mapper;

import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Param;

import java.util.Map;

@Mapper
public interface AuthMapper {

    Map<String, Object> getApiAuth(@Param("apiId") String apiId,
                                   @Param("accessKey") String accessKey,
                                   @Param("serviceId") String serviceId);
}
