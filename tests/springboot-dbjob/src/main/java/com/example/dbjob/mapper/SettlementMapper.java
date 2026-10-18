package com.example.dbjob.mapper;

import java.util.List;
import org.apache.ibatis.annotations.Param;

public interface SettlementMapper {
    List<String> selectPendingIds();
    void insertSettlement(@Param("id") String id, @Param("reqId") String reqId);
    void markDone(@Param("id") String id);
}
