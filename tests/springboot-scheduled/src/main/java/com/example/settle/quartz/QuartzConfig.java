package com.example.settle.quartz;

import org.quartz.CronScheduleBuilder;
import org.quartz.JobBuilder;
import org.quartz.JobDetail;
import org.quartz.Trigger;
import org.quartz.TriggerBuilder;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
public class QuartzConfig {
    @Bean
    JobDetail nightlyDetail() {
        return JobBuilder.newJob(NightlyReportJob.class).withIdentity("nightly", "settle").storeDurably().build();
    }

    @Bean
    Trigger nightlyTrigger(JobDetail nightlyDetail, @Value("${app.quartz.cron}") String cron) {
        return TriggerBuilder.newTrigger().forJob(nightlyDetail).withIdentity("nightlyTrigger", "settle")
                .withSchedule(CronScheduleBuilder.cronSchedule(cron)).build();
    }

    @Bean
    JobDetail pingDetail() {
        return JobBuilder.newJob(HealthPingJob.class).withIdentity("ping", "health").storeDurably().build();
    }

    @Bean
    Trigger pingTrigger(JobDetail pingDetail) {
        return TriggerBuilder.newTrigger().forJob(pingDetail).withIdentity("pingTrigger", "health")
                .withSchedule(CronScheduleBuilder.cronSchedule("0 0 4 * * ?")).build();
    }
}
