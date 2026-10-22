package com.example.st;

import javax.sql.DataSource;
import org.quartz.CronTrigger;
import org.quartz.JobDetail;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.PropertySource;
import org.springframework.scheduling.quartz.CronTriggerFactoryBean;
import org.springframework.scheduling.quartz.JobDetailFactoryBean;
import org.springframework.scheduling.quartz.SchedulerFactoryBean;

@Configuration
public class DupConfig {
    @Bean
    public JobDetailFactoryBean aJobDetail() {
        JobDetailFactoryBean factory = new JobDetailFactoryBean();
        factory.setJobClass(AJob.class);
        factory.setName("aJob");
        factory.setGroup("a");
        factory.setDurability(true);
        return factory;
    }

    @Bean
    public CronTriggerFactoryBean aTrigger(JobDetail aJobDetail) {
        CronTriggerFactoryBean factory = new CronTriggerFactoryBean();
        factory.setJobDetail(aJobDetail);
        factory.setCronExpression("0 0 3 * * ?");
        return factory;
    }

    @Bean
    public JobDetailFactoryBean bJobDetail() {
        JobDetailFactoryBean factory = new JobDetailFactoryBean();
        factory.setJobClass(BJob.class);
        factory.setName("bJob");
        factory.setGroup("b");
        factory.setDurability(true);
        return factory;
    }

    @Bean
    public CronTriggerFactoryBean bTrigger(JobDetail bJobDetail) {
        CronTriggerFactoryBean factory = new CronTriggerFactoryBean();
        factory.setJobDetail(bJobDetail);
        factory.setCronExpression("0 0 3 * * ?");
        return factory;
    }

    @Bean
    public SchedulerFactoryBean firstScheduler(CronTrigger aTrigger) {
        SchedulerFactoryBean factory = new SchedulerFactoryBean();
        factory.setSchedulerName("sharedSched");
        factory.setTriggers(aTrigger);
        return factory;
    }

    @Bean
    public SchedulerFactoryBean secondScheduler(CronTrigger bTrigger) {
        SchedulerFactoryBean factory = new SchedulerFactoryBean();
        factory.setSchedulerName("sharedSched");
        factory.setTriggers(bTrigger);
        return factory;
    }
}
