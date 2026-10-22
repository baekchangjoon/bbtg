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
public class DynConfig {
    @Bean
    public JobDetailFactoryBean nameJobDetail() {
        JobDetailFactoryBean factory = new JobDetailFactoryBean();
        factory.setJobClass(NameJob.class);
        factory.setName("nameJob");
        factory.setGroup("name");
        factory.setDurability(true);
        return factory;
    }

    @Bean
    public CronTriggerFactoryBean nameTrigger(JobDetail nameJobDetail) {
        CronTriggerFactoryBean factory = new CronTriggerFactoryBean();
        factory.setJobDetail(nameJobDetail);
        factory.setCronExpression("0 0 3 * * ?");
        return factory;
    }

    @Bean
    public SchedulerFactoryBean dynScheduler(CronTrigger nameTrigger) {
        SchedulerFactoryBean factory = new SchedulerFactoryBean();
        factory.setSchedulerName("sched-" + System.currentTimeMillis());
        factory.setTriggers(nameTrigger);
        return factory;
    }
}
