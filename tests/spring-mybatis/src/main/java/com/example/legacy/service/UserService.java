package com.example.legacy.service;

import com.example.legacy.mapper.UserMapper;
import org.springframework.stereotype.Service;

import java.util.Map;

@Service
public class UserService {

    private final UserMapper userMapper;

    public UserService(UserMapper userMapper) {
        this.userMapper = userMapper;
    }

    public void register(String userName, String email, String phone) {
        if (email == null) {
            throw new IllegalArgumentException("5010");
        }

        var existing = userMapper.findByEmail(email);
        if (existing != null) {
            throw new RuntimeException("5011");
        }

        try {
            userMapper.insertUser(userName, email, phone);
        } catch (Exception e) {
            throw new RuntimeException("5012");
        }
    }

    public Map<String, Object> findById(String userId) {
        if (userId == null) {
            throw new IllegalArgumentException("5020");
        }
        return userMapper.findById(userId);
    }
}
