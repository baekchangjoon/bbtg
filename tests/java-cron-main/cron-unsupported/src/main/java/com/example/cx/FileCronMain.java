package com.example.cx;

import it.sauronsoftware.cron4j.Scheduler;
import java.io.File;

/** F9 fixture: crontab 파일 스케줄링(scheduleFile)은 지원하지 않는다(trigger_unavailable). */
public class FileCronMain {
    public static void main(String[] args) throws Exception {
        Scheduler s = new Scheduler();
        s.scheduleFile(new File("crontab"));
        s.start();
        System.out.println("cron-unsupported file app started");
        Thread.currentThread().join();
    }
}
