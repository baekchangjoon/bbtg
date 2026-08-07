package com.example.order.controller;

import com.example.order.external.PaymentClient;
import com.example.order.external.SmsAdapter;
import com.example.order.model.OrderRequest;
import com.example.order.service.OrderService;
import com.example.order.service.PartnerService;
import com.example.order.util.CacheUtil;
import com.example.order.util.AES256Api;
import jakarta.servlet.http.HttpServletRequest;
import org.apache.commons.codec.binary.Base64;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.util.HashMap;
import java.util.Map;

@RestController
@RequestMapping("/order")
public class OrderController {

    private final OrderService orderService;
    private final PartnerService partnerService;
    private final PaymentClient paymentClient;

    public OrderController(OrderService orderService,
                           PartnerService partnerService,
                           PaymentClient paymentClient) {
        this.orderService = orderService;
        this.partnerService = partnerService;
        this.paymentClient = paymentClient;
    }

    @PostMapping("/create")
    public ResponseEntity<Map<String, Object>> createOrder(@RequestBody OrderRequest orderRequest,
                                                           HttpServletRequest request) {
        Map<String, Object> result = new HashMap<>();

        // 암복호화: 클라이언트가 암호화한 PHONE을 복호화
        var partner = partnerService.getPartner(orderRequest.getPartnerId());
        String encKey = partner.getEncKey();
        String decryptedPhone = new AES256Api().decrypt(orderRequest.getPhone(), encKey);

        // static 유틸 호출
        String cachedRate = CacheUtil.get("exchange_rate");

        // 서비스 호출
        var order = orderService.createOrder(decryptedPhone, orderRequest);

        // 외부 결제 연동
        var payResult = paymentClient.requestPayment(order.getOrderId(), order.getAmount());

        if (!"SUCCESS".equals(payResult.getStatus())) {
            result.put("Result", "fail");
            result.put("ResultCode", "3001");
            return ResponseEntity.ok(result);
        }

        // new 인스턴스 외부 연동
        SmsAdapter smsAdapter = new SmsAdapter();
        smsAdapter.sendOrderConfirmation(decryptedPhone, order.getOrderId());

        result.put("Result", "success");
        result.put("ResultCode", "0000");
        result.put("OrderId", order.getOrderId());
        return ResponseEntity.ok(result);
    }

    @GetMapping("/detail")
    public ResponseEntity<Map<String, Object>> getOrderDetail(HttpServletRequest request) {
        Map<String, Object> result = new HashMap<>();

        String orderId = request.getParameter("order_id");
        String format = request.getParameter("format");

        var order = orderService.getOrderDetail(orderId);

        if (order == null) {
            result.put("Result", "fail");
            result.put("ResultCode", "2001");
            return ResponseEntity.ok(result);
        }

        result.put("Result", "success");
        result.put("ResultCode", "0000");
        result.put("OrderId", order.getOrderId());
        result.put("Status", order.getStatus());
        result.put("Amount", order.getAmount());
        return ResponseEntity.ok(result);
    }
}
