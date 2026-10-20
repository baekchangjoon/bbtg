package com.example.st;

import org.springframework.batch.core.launch.JobOperator;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;

public class OpMain {
    public static void main(String[] args) throws Exception {
        try (AnnotationConfigApplicationContext ctx = new AnnotationConfigApplicationContext(OpJobConfig.class)) {
            ctx.getBean(JobOperator.class).start("opJob", "k=v");
        }
    }
}
