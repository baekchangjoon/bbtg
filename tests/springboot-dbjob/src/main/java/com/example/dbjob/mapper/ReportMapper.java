package com.example.dbjob.mapper;

import java.util.List;
import org.apache.ibatis.annotations.Param;

public interface ReportMapper {
    List<String> selectPendingIds();
    void updatePartnerRef(@Param("id") String id, @Param("partnerRef") String partnerRef);
}
