package com.example.sq;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.scheduling.quartz.CronTriggerFactoryBean;
import org.springframework.scheduling.quartz.JobDetailFactoryBean;
import org.springframework.scheduling.quartz.SchedulerFactoryBean;

/** RAM 스케줄러. 스케줄러 이름은 빈 이름(settleScheduler), 크론은 외부 프로퍼티. */
@Configuration
public class SettleQuartzConfig {

    @Bean
    public JobDetailFactoryBean settleJobDetail() {
        JobDetailFactoryBean detail = new JobDetailFactoryBean();
        detail.setJobClass(SettleJob.class);
        detail.setGroup("settle");
        detail.setName("settleJob");
        detail.setDurability(true);
        return detail;
    }

    @Bean
    public CronTriggerFactoryBean settleTrigger(@Value("${quartz.settle.cron}") String settleCron) {
        CronTriggerFactoryBean trigger = new CronTriggerFactoryBean();
        trigger.setJobDetail(settleJobDetail().getObject());
        trigger.setGroup("settle");
        trigger.setName("settleTrigger");
        trigger.setCronExpression(settleCron);
        return trigger;
    }

    @Bean
    public SchedulerFactoryBean settleScheduler(SpringJobFactory springJobFactory,
                                                @Value("${quartz.settle.cron}") String settleCron) {
        SchedulerFactoryBean scheduler = new SchedulerFactoryBean();
        scheduler.setJobFactory(springJobFactory);
        scheduler.setJobDetails(settleJobDetail().getObject());
        scheduler.setTriggers(settleTrigger(settleCron).getObject());
        return scheduler;
    }
}
