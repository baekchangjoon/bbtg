package com.example.order.listener;

import com.example.order.mapper.PaymentMapper;
import com.example.order.partner.PartnerClient;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.messaging.handler.annotation.SendTo;
import org.springframework.stereotype.Component;

@Component
public class PaymentListener {

    private final PaymentMapper mapper;
    private final PartnerClient partner;

    public PaymentListener(PaymentMapper mapper, PartnerClient partner) {
        this.mapper = mapper;
        this.partner = partner;
    }

    @KafkaListener(topics = "payments", groupId = "payment-svc",
            properties = "spring.json.value.default.type=com.example.order.listener.PaymentRequested")
    @SendTo("payment-results")
    public PaymentResult onPayment(PaymentRequested req) {
        String ref = partner.approve(req.paymentId());   // 5xx 면 RestClientException -> 재시도 -> payments.DLT
        mapper.insert(req.paymentId(), "APPROVED", ref);
        return new PaymentResult(req.paymentId(), "APPROVED", ref);
    }
}
