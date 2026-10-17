package com.example.settle.mapper;

import java.util.List;
import org.apache.ibatis.annotations.Mapper;
import com.example.settle.model.Order;

@Mapper
public interface OrderMapper {
    List<Order> findPending();
}
