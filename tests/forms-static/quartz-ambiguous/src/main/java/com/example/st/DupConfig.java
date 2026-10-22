package com.example.st;

import javax.sql.DataSource;
import org.quartz.CronTrigger;
import org.quartz.JobDetail;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.PropertySource;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.scheduling.quartz.CronTriggerFactoryBean;
import org.springframework.scheduling.quartz.JobDetailFactoryBean;
import org.springframework.scheduling.quartz.SchedulerFactoryBean;

/** 두 JDBC 스케줄러가 같은 DataSource·기본 tablePrefix·schedulerName·JobKey(a.aJob)를 쓴다 — 같은 QRTZ_ 행을 두고 다툰다. */
@Configuration
@PropertySource("classpath:db.properties")
public class DupConfig {
    @Value("${db.url}")
    private String dbUrl;

    @Bean
    public DataSource dataSource() {
        return new DriverManagerDataSource(dbUrl);
    }

    @Bean
    public JobDetailFactoryBean firstJobDetail() {
        JobDetailFactoryBean factory = new JobDetailFactoryBean();
        factory.setJobClass(AJob.class);
        factory.setName("aJob");
        factory.setGroup("a");
        factory.setDurability(true);
        return factory;
    }

    @Bean
    public CronTriggerFactoryBean firstTrigger(JobDetail firstJobDetail) {
        CronTriggerFactoryBean factory = new CronTriggerFactoryBean();
        factory.setJobDetail(firstJobDetail);
        factory.setCronExpression("0 0 3 * * ?");
        return factory;
    }

    @Bean
    public JobDetailFactoryBean secondJobDetail() {
        JobDetailFactoryBean factory = new JobDetailFactoryBean();
        factory.setJobClass(AJob.class);
        factory.setName("aJob");
        factory.setGroup("a");
        factory.setDurability(true);
        return factory;
    }

    @Bean
    public CronTriggerFactoryBean secondTrigger(JobDetail secondJobDetail) {
        CronTriggerFactoryBean factory = new CronTriggerFactoryBean();
        factory.setJobDetail(secondJobDetail);
        factory.setCronExpression("0 30 3 * * ?");
        return factory;
    }

    @Bean
    public SchedulerFactoryBean firstScheduler(DataSource dataSource, CronTrigger firstTrigger) {
        SchedulerFactoryBean factory = new SchedulerFactoryBean();
        factory.setSchedulerName("sharedSched");
        factory.setDataSource(dataSource);
        factory.setTriggers(firstTrigger);
        return factory;
    }

    @Bean
    public SchedulerFactoryBean secondScheduler(DataSource dataSource, CronTrigger secondTrigger) {
        SchedulerFactoryBean factory = new SchedulerFactoryBean();
        factory.setSchedulerName("sharedSched");
        factory.setDataSource(dataSource);
        factory.setTriggers(secondTrigger);
        return factory;
    }
}
