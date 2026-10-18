package com.example.dbjob.mapper;

import org.apache.ibatis.annotations.Param;

public interface PartnerSyncMapper {
    void insert(@Param("id") String id, @Param("partnerRef") String partnerRef);
}
