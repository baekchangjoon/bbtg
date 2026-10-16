package com.example.settle.batch;

import java.util.ArrayDeque;
import java.util.Deque;
import org.springframework.batch.item.ItemReader;
import org.springframework.jdbc.core.BeanPropertyRowMapper;
import org.springframework.jdbc.core.JdbcTemplate;
import com.example.settle.model.Order;

/** SQL 이 Reader Bean 설정에 보이지 않는 커스텀 Reader (parallel_safety: unknown). */
public class LegacyOrderReader implements ItemReader<Order> {
    private final JdbcTemplate jdbc;
    private Deque<Order> buffer;

    public LegacyOrderReader(JdbcTemplate jdbc) { this.jdbc = jdbc; }

    @Override
    public Order read() {
        if (buffer == null) {
            buffer = new ArrayDeque<>(jdbc.query(
                    "SELECT ORDER_ID, PARTNER_ID, AMOUNT, CURRENCY, STATUS FROM ORDERS WHERE STATUS = 'LEGACY'",
                    new BeanPropertyRowMapper<>(Order.class)));
        }
        return buffer.pollFirst();
    }
}
