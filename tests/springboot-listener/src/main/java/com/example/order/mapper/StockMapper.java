package com.example.order.mapper;

import org.apache.ibatis.annotations.Param;

public interface StockMapper {
    void upsert(@Param("sku") String sku, @Param("qty") int qty);
}
