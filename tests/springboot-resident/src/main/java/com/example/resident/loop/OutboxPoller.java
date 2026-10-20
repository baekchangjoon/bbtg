package com.example.resident.loop;

import com.example.resident.partner.PartnerClient;
import jakarta.annotation.PostConstruct;
import jakarta.annotation.PreDestroy;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.springframework.stereotype.Component;

@Component
public class OutboxPoller {
    private final OutboxRepository outboxRepository;
    private final PartnerClient partnerClient;
    private final ExecutorService executor = Executors.newSingleThreadExecutor();

    public OutboxPoller(OutboxRepository outboxRepository, PartnerClient partnerClient) {
        this.outboxRepository = outboxRepository;
        this.partnerClient = partnerClient;
    }

    @PostConstruct
    public void start() {
        executor.submit(() -> {
            while (true) {
                for (Map<String, Object> row : outboxRepository.pending()) {
                    if (partnerClient.notify(String.valueOf(row.get("payload")))) {
                        outboxRepository.markSent(row.get("id"));
                    }
                }
                try {
                    Thread.sleep(2000);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    return;
                }
            }
        });
    }

    @PreDestroy
    public void stop() {
        executor.shutdownNow();
    }
}
