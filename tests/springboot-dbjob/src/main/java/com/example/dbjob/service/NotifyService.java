package com.example.dbjob.service;

import com.example.dbjob.mapper.NotificationMapper;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

@Service
public class NotifyService {

    private final NotificationMapper notificationMapper;

    public NotifyService(NotificationMapper notificationMapper) {
        this.notificationMapper = notificationMapper;
    }

    /** "FAIL-" 접두 사용자는 실패한다(db-scheduler 재시도 경로 확인용). */
    @Transactional
    public void notify(String userId) {
        if (userId.startsWith("FAIL-")) {
            throw new IllegalStateException("notify failed: " + userId);
        }
        notificationMapper.insert(userId);
    }
}
