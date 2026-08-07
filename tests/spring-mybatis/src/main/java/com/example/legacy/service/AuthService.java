package com.example.legacy.service;

import com.example.legacy.mapper.AuthMapper;
import org.springframework.stereotype.Service;

import java.util.Map;

@Service
public class AuthService {

    private final AuthMapper authMapper;

    public AuthService(AuthMapper authMapper) {
        this.authMapper = authMapper;
    }

    public SessionInfo validateToken(String token) {
        var row = authMapper.findByToken(token);
        if (row == null) {
            return null;
        }
        SessionInfo info = new SessionInfo();
        info.setStatus((String) row.get("STATUS"));
        info.setUserId((String) row.get("USER_ID"));
        return info;
    }

    public static class SessionInfo {
        private String status;
        private String userId;

        public String getStatus() { return status; }
        public void setStatus(String status) { this.status = status; }
        public String getUserId() { return userId; }
        public void setUserId(String userId) { this.userId = userId; }
    }
}
