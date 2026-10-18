package com.example.stat;

import io.awspring.cloud.sqs.annotation.SqsListener;
import org.springframework.stereotype.Component;

@Component
public class SqsListenerX {
    @SqsListener("q")
    public void onMessage(String message) {
    }
}
