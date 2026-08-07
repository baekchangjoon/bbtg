package com.example.legacy.config.interceptor;

import com.example.legacy.service.AuthService;
import javax.servlet.http.HttpServletRequest;
import javax.servlet.http.HttpServletResponse;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Component;
import org.springframework.web.servlet.HandlerInterceptor;

@Component
public class AuthInterceptor implements HandlerInterceptor {

    @Autowired
    private AuthService authService;

    @Override
    public boolean preHandle(HttpServletRequest request, HttpServletResponse response, Object handler) throws Exception {
        String token = request.getHeader("Authorization");

        if (token == null) {
            response.setStatus(401);
            throw new RuntimeException("AUTH_MISSING");
        }

        var session = authService.validateToken(token);

        if (session == null) {
            throw new RuntimeException("AUTH_INVALID");
        }

        if (!"ACTIVE".equalsIgnoreCase(session.getStatus())) {
            throw new RuntimeException("AUTH_EXPIRED");
        }

        request.setAttribute("session", session);
        return true;
    }
}
