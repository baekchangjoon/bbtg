package com.example.st;

import org.springframework.context.annotation.AnnotationConfigApplicationContext;

public class App {
    public static void main(String[] args) throws Exception {
        try (AnnotationConfigApplicationContext ctx = new AnnotationConfigApplicationContext(PrefixConfig.class)) {
            System.out.println("quartz app context started");
            Thread.currentThread().join();
        }
    }
}
