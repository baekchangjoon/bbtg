package com.example.product.config.interceptor;

import com.example.product.service.AuthService;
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
        String apiKey = request.getHeader("X-Api-Key");

        if (apiKey == null || apiKey.isEmpty()) {
            response.setStatus(401);
            throw new RuntimeException("AUTH_001");
        }

        var auth = authService.validateApiKey(apiKey);

        if (auth == null) {
            throw new RuntimeException("AUTH_002");
        }

        if (!"ACTIVE".equals(auth.getStatus())) {
            throw new RuntimeException("AUTH_003");
        }

        request.setAttribute("auth", auth);
        return true;
    }
}
