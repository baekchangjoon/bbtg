package com.example.order.listener;

import com.example.order.mapper.StockMapper;
import org.springframework.amqp.rabbit.annotation.Argument;
import org.springframework.amqp.rabbit.annotation.Exchange;
import org.springframework.amqp.rabbit.annotation.Queue;
import org.springframework.amqp.rabbit.annotation.QueueBinding;
import org.springframework.amqp.rabbit.annotation.RabbitListener;
import org.springframework.stereotype.Component;

@Component
public class InventoryListener {

    private final StockMapper mapper;

    public InventoryListener(StockMapper mapper) {
        this.mapper = mapper;
    }

    @RabbitListener(bindings = @QueueBinding(
            value = @Queue(value = "${app.rabbit.stock-queue}", durable = "true",
                    arguments = {@Argument(name = "x-dead-letter-exchange", value = "inventory.dlx"),
                                 @Argument(name = "x-dead-letter-routing-key", value = "stock.dead")}),
            exchange = @Exchange(value = "inventory", type = "topic"), key = "stock.updated"),
            containerFactory = "retryingFactory")
    public void onStock(StockUpdated stock) {
        if (stock.qty() < 0) {
            throw new IllegalArgumentException("qty");
        }
        mapper.upsert(stock.sku(), stock.qty());
    }
}
