package com.example.sq;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.scheduling.quartz.CronTriggerFactoryBean;
import org.springframework.scheduling.quartz.JobDetailFactoryBean;
import org.springframework.scheduling.quartz.SchedulerFactoryBean;

/** RAM 스케줄러. 하드코딩 크론. */
@Configuration
public class PurgeQuartzConfig {

    @Bean
    public JobDetailFactoryBean purgeJobDetail() {
        JobDetailFactoryBean detail = new JobDetailFactoryBean();
        detail.setJobClass(PurgeJob.class);
        detail.setGroup("purge");
        detail.setName("purgeJob");
        detail.setDurability(true);
        return detail;
    }

    @Bean
    public CronTriggerFactoryBean purgeTrigger() {
        CronTriggerFactoryBean trigger = new CronTriggerFactoryBean();
        trigger.setJobDetail(purgeJobDetail().getObject());
        trigger.setGroup("purge");
        trigger.setName("purgeTrigger");
        trigger.setCronExpression("0 0 3 * * ?");
        return trigger;
    }

    @Bean
    public SchedulerFactoryBean purgeScheduler(SpringJobFactory springJobFactory) {
        SchedulerFactoryBean scheduler = new SchedulerFactoryBean();
        scheduler.setJobFactory(springJobFactory);
        scheduler.setJobDetails(purgeJobDetail().getObject());
        scheduler.setTriggers(purgeTrigger().getObject());
        return scheduler;
    }
}
