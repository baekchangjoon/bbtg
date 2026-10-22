package com.example.sq;

import org.springframework.context.annotation.AnnotationConfigApplicationContext;

/** Spring Framework(비 Boot) + Quartz 앱 진입점. 컨텍스트를 띄운 뒤 종료하지 않고 대기한다. */
public class QuartzApp {
    public static void main(String[] args) throws Exception {
        new AnnotationConfigApplicationContext(AppConfig.class);
        System.out.println("quartz app context started");
        Thread.currentThread().join();
    }
}
