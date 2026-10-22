package com.example.st;

import org.quartz.CronScheduleBuilder;
import org.quartz.JobBuilder;
import org.quartz.JobDetail;
import org.quartz.Scheduler;
import org.quartz.Trigger;
import org.quartz.TriggerBuilder;
import org.quartz.impl.StdSchedulerFactory;

public class Main {
    public static void main(String[] args) throws Exception {
        Scheduler scheduler = new StdSchedulerFactory().getScheduler();
        JobDetail job = JobBuilder.newJob(BeatJob.class).withIdentity("beatJob", "beat").build();
        Trigger trigger = TriggerBuilder.newTrigger().withIdentity("beatTrigger", "beat")
                .withSchedule(CronScheduleBuilder.cronSchedule("0 0 3 * * ?")).build();
        scheduler.scheduleJob(job, trigger);
        scheduler.start();
        System.out.println("default quartz scheduler started");
    }
}
