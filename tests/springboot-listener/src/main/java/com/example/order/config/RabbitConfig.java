package com.example.order.config;

import org.aopalliance.aop.Advice;
import org.springframework.amqp.core.Binding;
import org.springframework.amqp.core.BindingBuilder;
import org.springframework.amqp.core.DirectExchange;
import org.springframework.amqp.core.Queue;
import org.springframework.amqp.core.TopicExchange;
import org.springframework.amqp.rabbit.config.RetryInterceptorBuilder;
import org.springframework.amqp.rabbit.config.SimpleRabbitListenerContainerFactory;
import org.springframework.amqp.rabbit.connection.ConnectionFactory;
import org.springframework.amqp.rabbit.retry.RejectAndDontRequeueRecoverer;
import org.springframework.amqp.support.converter.Jackson2JsonMessageConverter;
import org.springframework.amqp.support.converter.MessageConverter;
import org.springframework.boot.autoconfigure.amqp.SimpleRabbitListenerContainerFactoryConfigurer;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
public class RabbitConfig {

    @Bean
    public MessageConverter jsonMessageConverter() {
        return new Jackson2JsonMessageConverter();
    }

    @Bean
    public TopicExchange inventoryExchange() {
        return new TopicExchange("inventory");
    }

    @Bean
    public DirectExchange inventoryDlx() {
        return new DirectExchange("inventory.dlx");
    }

    @Bean
    public Queue stockDlq() {
        return new Queue("stock.dlq", true);
    }

    @Bean
    public Binding stockDlqBinding(Queue stockDlq, DirectExchange inventoryDlx) {
        return BindingBuilder.bind(stockDlq).to(inventoryDlx).with("stock.dead");
    }

    @Bean
    public Queue slowQueue() {
        return new Queue("slow.q", true);
    }

    @Bean
    public SimpleRabbitListenerContainerFactory retryingFactory(
            SimpleRabbitListenerContainerFactoryConfigurer configurer, ConnectionFactory connectionFactory) {
        SimpleRabbitListenerContainerFactory factory = new SimpleRabbitListenerContainerFactory();
        configurer.configure(factory, connectionFactory);   // Boot listener 프로퍼티 적용
        factory.setAdviceChain(new Advice[] {
                RetryInterceptorBuilder.stateless().maxAttempts(3).recoverer(new RejectAndDontRequeueRecoverer()).build()});
        return factory;
    }
}
