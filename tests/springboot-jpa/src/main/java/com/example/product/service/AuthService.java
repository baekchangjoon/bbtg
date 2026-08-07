package com.example.product.service;

import com.example.product.repository.AuthRepository;
import org.springframework.stereotype.Service;

@Service
public class AuthService {

    private final AuthRepository authRepository;

    public AuthService(AuthRepository authRepository) {
        this.authRepository = authRepository;
    }

    public AuthInfo validateApiKey(String apiKey) {
        var entity = authRepository.findByApiKey(apiKey);
        if (entity == null) {
            return null;
        }
        AuthInfo info = new AuthInfo();
        info.setStatus(entity.getStatus());
        info.setClientName(entity.getClientName());
        return info;
    }

    public static class AuthInfo {
        private String status;
        private String clientName;

        public String getStatus() { return status; }
        public void setStatus(String status) { this.status = status; }
        public String getClientName() { return clientName; }
        public void setClientName(String clientName) { this.clientName = clientName; }
    }
}
