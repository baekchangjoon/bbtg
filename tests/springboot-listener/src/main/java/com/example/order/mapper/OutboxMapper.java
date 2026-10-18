package com.example.order.mapper;

import java.util.List;
import org.apache.ibatis.annotations.Param;

public interface OutboxMapper {
    record Outbox(String id, String payload, String status) { }

    List<Outbox> findNew();

    void markSent(@Param("id") String id);
}
