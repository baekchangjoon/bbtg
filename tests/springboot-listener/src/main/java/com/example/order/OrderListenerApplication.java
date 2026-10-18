package com.example.order;

import org.mybatis.spring.annotation.MapperScan;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.scheduling.annotation.EnableScheduling;

@SpringBootApplication
@EnableScheduling
@MapperScan("com.example.order.mapper")
public class OrderListenerApplication {
    public static void main(String[] args) {
        SpringApplication.run(OrderListenerApplication.class, args);
    }
}
