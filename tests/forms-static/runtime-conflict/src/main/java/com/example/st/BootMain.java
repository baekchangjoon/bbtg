package com.example.st;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.context.support.ClassPathXmlApplicationContext;

/** 한 main 이 인자에 따라 Boot 기동과 XML 컨텍스트 기동으로 분기한다 — 기동 경로를 정적으로 정할 수 없는 진짜 충돌(REQ-501d, spec §18 E-19). */
@SpringBootApplication
public class BootMain {
    public static void main(String[] args) {
        if (args.length > 0 && "xml".equals(args[0])) {
            try (ClassPathXmlApplicationContext ctx = new ClassPathXmlApplicationContext("ctx.xml")) {
                System.out.println(ctx.getBeanDefinitionCount());
            }
            return;
        }
        SpringApplication.run(BootMain.class, args);
    }
}
