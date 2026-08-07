package com.example.legacy.controller;

import com.example.legacy.external.LegacyApiClient;
import com.example.legacy.service.UserService;
import javax.servlet.http.HttpServletRequest;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.web.bind.annotation.*;

import java.util.HashMap;
import java.util.Map;

@RestController
@RequestMapping("/user")
public class UserController {

    @Autowired
    private UserService userService;

    @PostMapping("/register")
    public Map<String, Object> registerUser(HttpServletRequest request) {
        Map<String, Object> result = new HashMap<>();

        String userName = request.getParameter("user_name");
        String email = request.getParameter("email");
        String phone = request.getParameter("phone");

        if (userName == null || userName.trim().isEmpty()) {
            result.put("Result", "fail");
            result.put("ResultCode", "5001");
            return result;
        }

        try {
            userService.register(userName, email, phone);
        } catch (Exception e) {
            result.put("Result", "fail");
            result.put("ResultCode", "5002");
            return result;
        }

        // static 호출 — 외부 레거시 API
        String legacyResult = LegacyApiClient.syncUser(userName);

        result.put("Result", "success");
        result.put("ResultCode", "0000");
        result.put("LegacySync", legacyResult);
        return result;
    }

    @GetMapping("/info")
    public Map<String, Object> getUserInfo(@RequestParam("user_id") String userId) {
        Map<String, Object> result = new HashMap<>();

        var user = userService.findById(userId);
        if (user == null) {
            result.put("Result", "fail");
            result.put("ResultCode", "5003");
            return result;
        }

        result.put("Result", "success");
        result.put("UserName", user.get("USER_NAME"));
        result.put("Email", user.get("EMAIL"));
        return result;
    }
}
