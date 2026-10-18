package com.example.dbjob.service;

import com.example.dbjob.mapper.ChainMapper;
import java.util.UUID;
import org.springframework.stereotype.Service;

@Service
public class ChainService {

    private final ChainMapper chainMapper;

    public ChainService(ChainMapper chainMapper) {
        this.chainMapper = chainMapper;
    }

    public String start() {
        String id = UUID.randomUUID().toString();
        chainMapper.insert(id, "START");
        return id;
    }

    public void follow(String id) {
        chainMapper.insert(id + "-F", "FOLLOW");
    }
}
