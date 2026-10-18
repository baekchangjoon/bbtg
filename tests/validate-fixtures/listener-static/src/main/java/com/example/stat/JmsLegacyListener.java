package com.example.stat;

import org.springframework.jms.annotation.JmsListener;
import org.springframework.stereotype.Component;

@Component
public class JmsLegacyListener {
    @JmsListener(destination = "legacy")
    public void onLegacy(String message) {
    }
}
