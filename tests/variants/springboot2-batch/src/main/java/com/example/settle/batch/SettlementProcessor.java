package com.example.settle.batch;

import java.math.BigDecimal;
import java.math.RoundingMode;
import org.springframework.batch.core.configuration.annotation.StepScope;
import org.springframework.batch.item.ItemProcessor;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import com.example.settle.external.RateClient;
import com.example.settle.mapper.PartnerMapper;
import com.example.settle.model.Order;
import com.example.settle.model.Settlement;

@Component
@StepScope
public class SettlementProcessor implements ItemProcessor<Order, Settlement> {
    private final RateClient rateClient;
    private final PartnerMapper partnerMapper;

    @Value("#{jobParameters['partnerId']}")
    private String partnerId;

    @Value("${settlement.fee-threshold}")
    private int feeThreshold;

    public SettlementProcessor(RateClient rateClient, PartnerMapper partnerMapper) {
        this.rateClient = rateClient;
        this.partnerMapper = partnerMapper;
    }

    @Override
    public Settlement process(Order item) {
        if (!partnerId.equals(item.getPartnerId())) {
            return null;                                   // 파티션 밖 행은 필터 (FILTER_COUNT)
        }
        BigDecimal rate = rateClient.getRate(item.getCurrency(), item.getOrderId());
        BigDecimal amountKrw = rate.multiply(BigDecimal.valueOf(item.getAmount()))
                                   .setScale(2, RoundingMode.HALF_UP);
        BigDecimal feeRate = partnerMapper.findFeeRate(partnerId);
        BigDecimal fee;
        if (item.getAmount() >= feeThreshold) {
            fee = amountKrw.multiply(feeRate).setScale(2, RoundingMode.HALF_UP);   // 고액: 수수료 부과
        } else {
            fee = BigDecimal.ZERO.setScale(2);                                      // 소액: 수수료 면제
        }
        Settlement s = new Settlement();
        s.setOrderId(item.getOrderId());
        s.setPartnerId(partnerId);
        s.setAmountKrw(amountKrw);
        s.setFeeKrw(fee);
        s.setRate(rate);
        return s;
    }
}
