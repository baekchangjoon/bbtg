package com.example.order.service;

import com.example.order.mapper.OrderMapper;
import org.springframework.stereotype.Service;

import java.util.Map;

@Service
public class PartnerService {

    private final OrderMapper orderMapper;

    public PartnerService(OrderMapper orderMapper) {
        this.orderMapper = orderMapper;
    }

    public PartnerModel getPartner(Long partnerId) {
        var row = orderMapper.getPartner(partnerId);
        if (row == null) {
            throw new RuntimeException("1010");
        }
        PartnerModel model = new PartnerModel();
        model.setEncKey((String) row.get("ENC_KEY"));
        model.setPartnerName((String) row.get("PARTNER_NAME"));
        return model;
    }

    public static class PartnerModel {
        private String encKey;
        private String partnerName;

        public String getEncKey() { return encKey; }
        public void setEncKey(String encKey) { this.encKey = encKey; }
        public String getPartnerName() { return partnerName; }
        public void setPartnerName(String partnerName) { this.partnerName = partnerName; }
    }
}
