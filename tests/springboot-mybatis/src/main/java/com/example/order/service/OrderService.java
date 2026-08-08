package com.example.order.service;

import com.example.order.mapper.OrderMapper;
import com.example.order.model.OrderModel;
import com.example.order.model.OrderRequest;
import org.springframework.stereotype.Service;

import java.util.Map;

@Service
public class OrderService {

    private final OrderMapper orderMapper;

    public OrderService(OrderMapper orderMapper) {
        this.orderMapper = orderMapper;
    }

    public OrderModel createOrder(String phone, OrderRequest request) {
        if (phone == null || phone.isEmpty()) {
            throw new IllegalArgumentException("3010");
        }

        var existing = orderMapper.findByGiftNo(request.getGiftNo());
        if (existing != null) {
            throw new RuntimeException("3011");
        }

        try {
            orderMapper.insertOrder(phone, request.getGiftNo(), request.getAmount());
        } catch (Exception e) {
            throw new RuntimeException("3012");
        }

        var created = orderMapper.findByGiftNo(request.getGiftNo());
        return OrderModel.fromRow(created);
    }

    public OrderModel getOrderDetail(String orderId) {
        if (orderId == null) {
            throw new IllegalArgumentException("2010");
        }

        var order = orderMapper.findByOrderId(orderId);

        if (order != null && "CANCELLED".equals(order.get("STATUS"))) {
            return null;
        }

        return OrderModel.fromRow(order);
    }
}
