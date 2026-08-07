package com.example.order.config.interceptor;

import com.example.order.service.AuthService;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Component;
import org.springframework.web.servlet.HandlerInterceptor;

@Component
public class AuthInterceptor implements HandlerInterceptor {

    @Autowired
    private AuthService authService;

    @Override
    public boolean preHandle(HttpServletRequest request, HttpServletResponse response, Object handler) throws Exception {
        String apiId = request.getHeader("Api-Id");
        String accessKey = request.getHeader("Access-Key");
        String serviceId = request.getHeader("Service-Id");

        if (apiId == null || accessKey == null) {
            response.setStatus(401);
            throw new RuntimeException("1002");
        }

        var authModel = authService.getApiAuth(apiId, accessKey, serviceId);

        if (authModel == null) {
            throw new RuntimeException("1003");
        }

        if (!"Y".equals(authModel.getUseYn())) {
            throw new RuntimeException("1004");
        }

        if ("T".equals(authModel.getKeyType())) {
            throw new RuntimeException("1005");
        }

        if (!"P".equals(authModel.getStatus())) {
            throw new RuntimeException("1006");
        }

        request.setAttribute("authModel", authModel);
        return true;
    }
}
