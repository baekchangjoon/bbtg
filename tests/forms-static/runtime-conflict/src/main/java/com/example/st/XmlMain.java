package com.example.st;

import org.springframework.context.support.ClassPathXmlApplicationContext;

public class XmlMain {
    public static void main(String[] args) {
        try (ClassPathXmlApplicationContext ctx = new ClassPathXmlApplicationContext("ctx.xml")) {
            System.out.println(ctx.getBeanDefinitionCount());
        }
    }
}
