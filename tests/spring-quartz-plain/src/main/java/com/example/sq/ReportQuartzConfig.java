package com.example.sq;

import javax.sql.DataSource;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.scheduling.quartz.CronTriggerFactoryBean;
import org.springframework.scheduling.quartz.JobDetailFactoryBean;
import org.springframework.scheduling.quartz.SchedulerFactoryBean;

/** 같은 Quartz 테이블을 공유하는 JDBC 스케줄러 둘(schedA, schedB). 그룹·이름이 같은 Job 을 각각 둔다. */
@Configuration
public class ReportQuartzConfig {

    @Bean
    public JobDetailFactoryBean dailyReportA() {
        return reportDetail(ReportAJob.class);
    }

    @Bean
    public JobDetailFactoryBean dailyReportB() {
        return reportDetail(ReportBJob.class);
    }

    @Bean
    public CronTriggerFactoryBean dailyReportTriggerA() {
        return reportTrigger(dailyReportA());
    }

    @Bean
    public CronTriggerFactoryBean dailyReportTriggerB() {
        return reportTrigger(dailyReportB());
    }

    @Bean
    public SchedulerFactoryBean schedA(DataSource dataSource, SpringJobFactory springJobFactory) {
        SchedulerFactoryBean scheduler = new SchedulerFactoryBean();
        scheduler.setSchedulerName("schedA");
        scheduler.setDataSource(dataSource);
        scheduler.setJobFactory(springJobFactory);
        scheduler.setOverwriteExistingJobs(true);
        scheduler.setJobDetails(dailyReportA().getObject());
        scheduler.setTriggers(dailyReportTriggerA().getObject());
        return scheduler;
    }

    @Bean
    public SchedulerFactoryBean schedB(DataSource dataSource, SpringJobFactory springJobFactory) {
        SchedulerFactoryBean scheduler = new SchedulerFactoryBean();
        scheduler.setSchedulerName("schedB");
        scheduler.setDataSource(dataSource);
        scheduler.setJobFactory(springJobFactory);
        scheduler.setOverwriteExistingJobs(true);
        scheduler.setJobDetails(dailyReportB().getObject());
        scheduler.setTriggers(dailyReportTriggerB().getObject());
        return scheduler;
    }

    private static JobDetailFactoryBean reportDetail(Class<? extends org.quartz.Job> jobClass) {
        JobDetailFactoryBean detail = new JobDetailFactoryBean();
        detail.setJobClass(jobClass);
        detail.setGroup("report");
        detail.setName("dailyReport");
        detail.setDurability(true);
        return detail;
    }

    private static CronTriggerFactoryBean reportTrigger(JobDetailFactoryBean detail) {
        CronTriggerFactoryBean trigger = new CronTriggerFactoryBean();
        trigger.setJobDetail(detail.getObject());
        trigger.setGroup("report");
        trigger.setName("dailyReportTrigger");
        trigger.setCronExpression("0 0 6 * * ?");
        return trigger;
    }
}
