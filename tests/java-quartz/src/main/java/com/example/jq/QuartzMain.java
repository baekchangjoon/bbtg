package com.example.jq;

import java.io.InputStream;
import java.util.Properties;
import org.quartz.CronScheduleBuilder;
import org.quartz.JobBuilder;
import org.quartz.JobDetail;
import org.quartz.JobKey;
import org.quartz.Scheduler;
import org.quartz.Trigger;
import org.quartz.TriggerBuilder;
import org.quartz.impl.StdSchedulerFactory;

/** 순수 Java Quartz 앱: RAM 스케줄러(start 먼저)와 JDBC 스케줄러(ledgerSched)를 띄운다. */
public class QuartzMain {
    public static void main(String[] args) throws Exception {
        Scheduler ramScheduler = new StdSchedulerFactory("quartz.properties").getScheduler();
        ramScheduler.start();
        JobDetail heartbeatJob = JobBuilder.newJob(HeartbeatJob.class).withIdentity("heartbeatJob", "ram").build();
        Trigger heartbeatTrigger = TriggerBuilder.newTrigger().withIdentity("heartbeatTrigger", "ram")
                .withSchedule(CronScheduleBuilder.cronSchedule("0 0 4 * * ?")).build();
        ramScheduler.scheduleJob(heartbeatJob, heartbeatTrigger);

        Properties props = new Properties();
        try (InputStream in = QuartzMain.class.getClassLoader().getResourceAsStream("quartz-jdbc.properties")) {
            props.load(in);
        }
        Scheduler ledgerScheduler = new StdSchedulerFactory(props).getScheduler();
        JobDetail ledgerJob = JobBuilder.newJob(LedgerJob.class).withIdentity("ledgerJob", "jdbc").storeDurably().build();
        Trigger ledgerTrigger = TriggerBuilder.newTrigger().withIdentity("ledgerTrigger", "jdbc")
                .withSchedule(CronScheduleBuilder.cronSchedule(props.getProperty("ledger.cron"))).build();
        ledgerScheduler.deleteJob(new JobKey("ledgerJob", "jdbc"));
        ledgerScheduler.scheduleJob(ledgerJob, ledgerTrigger);
        ledgerScheduler.start();

        System.out.println("java quartz schedulers started");
        Thread.currentThread().join();
    }
}
