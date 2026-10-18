package com.example.dbjob;

import org.mybatis.spring.annotation.MapperScan;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;

@SpringBootApplication
@MapperScan("com.example.dbjob.mapper")
public class DbJobApplication {
    public static void main(String[] args) {
        SpringApplication.run(DbJobApplication.class, args);
    }
}
