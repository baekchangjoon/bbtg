package com.example.order.listener;

import com.example.order.mapper.CouponMapper;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.kafka.annotation.RetryableTopic;
import org.springframework.retry.annotation.Backoff;
import org.springframework.stereotype.Component;

@Component
public class CouponListener {

    private final CouponMapper mapper;

    public CouponListener(CouponMapper mapper) {
        this.mapper = mapper;
    }

    @RetryableTopic(attempts = "2", backoff = @Backoff(delay = 200), dltTopicSuffix = "-dlt")
    @KafkaListener(topics = "coupons", groupId = "coupon-svc",
            properties = "spring.json.value.default.type=com.example.order.listener.CouponUse")
    public void onCoupon(CouponUse coupon) {
        if (coupon.code().startsWith("EXPIRED-")) {
            throw new IllegalStateException("expired");
        }
        mapper.insert(coupon.code());
    }
}
