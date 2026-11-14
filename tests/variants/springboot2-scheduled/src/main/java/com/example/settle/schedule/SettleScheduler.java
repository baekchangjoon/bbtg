package com.example.settle.schedule;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.sql.Timestamp;
import java.time.Instant;
import net.javacrumbs.shedlock.spring.annotation.SchedulerLock;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Transactional;
import com.example.settle.mapper.OrderMapper;
import com.example.settle.model.Order;

@Component
public class SettleScheduler {
    private final OrderMapper orderMapper;
    private final JdbcTemplate jdbc;

    public SettleScheduler(OrderMapper orderMapper, JdbcTemplate jdbc) {
        this.orderMapper = orderMapper;
        this.jdbc = jdbc;
    }

    @Scheduled(cron = "${app.settle.cron}")
    @SchedulerLock(name = "settleDaily", lockAtMostFor = "PT10M")
    @Transactional
    public void settleDaily() {
        Timestamp now = Timestamp.from(Instant.now());
        for (Order o : orderMapper.findPending()) {
            BigDecimal krw = o.getAmountUsd().multiply(new BigDecimal("1350")).setScale(2, RoundingMode.HALF_UP);
            jdbc.update("INSERT INTO SETTLEMENT(order_id, partner_id, amount_krw, status, processed_at) VALUES (?,?,?,?,?)",
                    o.getOrderId(), o.getPartnerId(), krw, "DONE", now);
            jdbc.update("UPDATE ORDERS SET status = 'DONE', processed_at = ? WHERE order_id = ?", now, o.getOrderId());
        }
    }
}
