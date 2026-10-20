package com.example.resident.loop;

import java.util.List;
import java.util.Map;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

@Repository
public class OutboxRepository {
    private final JdbcTemplate jdbcTemplate;

    public OutboxRepository(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    public List<Map<String, Object>> pending() {
        return jdbcTemplate.queryForList("SELECT id, payload FROM outbox WHERE status = 'PENDING' ORDER BY id LIMIT 10");
    }

    public void markSent(Object id) {
        jdbcTemplate.update("UPDATE outbox SET status = 'SENT', sent_at = NOW(3) WHERE id = ?", id);
    }
}
