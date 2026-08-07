package com.example.product.external;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.reactive.function.client.WebClient;

@Component
public class InventoryClient {

    private final WebClient webClient;

    @Value("${inventory.api.url}")
    private String inventoryApiUrl;

    public InventoryClient(WebClient.Builder webClientBuilder) {
        this.webClient = webClientBuilder.build();
    }

    public StockInfo checkStock(String productCode) {
        return webClient.get()
                .uri(inventoryApiUrl + "/stock/" + productCode)
                .retrieve()
                .bodyToMono(StockInfo.class)
                .block();
    }

    public static class StockInfo {
        private int quantity;
        private String warehouse;

        public int getQuantity() { return quantity; }
        public void setQuantity(int quantity) { this.quantity = quantity; }
        public String getWarehouse() { return warehouse; }
        public void setWarehouse(String warehouse) { this.warehouse = warehouse; }
    }
}
