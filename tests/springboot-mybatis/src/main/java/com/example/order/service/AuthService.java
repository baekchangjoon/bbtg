package com.example.order.service;

import com.example.order.mapper.AuthMapper;
import org.springframework.stereotype.Service;

import java.util.Map;

@Service
public class AuthService {

    private final AuthMapper authMapper;

    public AuthService(AuthMapper authMapper) {
        this.authMapper = authMapper;
    }

    public AuthModel getApiAuth(String apiId, String accessKey, String serviceId) {
        var row = authMapper.getApiAuth(apiId, accessKey, serviceId);
        if (row == null) {
            return null;
        }
        AuthModel model = new AuthModel();
        model.setUseYn((String) row.get("USE_YN"));
        model.setKeyType((String) row.get("KEY_TYPE"));
        model.setStatus((String) row.get("STATUS"));
        return model;
    }

    public static class AuthModel {
        private String useYn;
        private String keyType;
        private String status;

        public String getUseYn() { return useYn; }
        public void setUseYn(String useYn) { this.useYn = useYn; }
        public String getKeyType() { return keyType; }
        public void setKeyType(String keyType) { this.keyType = keyType; }
        public String getStatus() { return status; }
        public void setStatus(String status) { this.status = status; }
    }
}
