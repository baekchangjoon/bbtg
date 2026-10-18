package com.example.stat;

import org.jobrunr.scheduling.JobScheduler;
import org.jobrunr.scheduling.cron.Cron;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.stereotype.Component;

@Component
class DynamicScheduler implements ApplicationRunner {
    private final JobScheduler jobScheduler;
    private final DynService svc;

    DynamicScheduler(JobScheduler jobScheduler, DynService svc) {
        this.jobScheduler = jobScheduler;
        this.svc = svc;
    }

    @Override
    public void run(ApplicationArguments args) {
        jobScheduler.scheduleRecurrently("dyn-a", Cron.daily(), () -> svc.run());
    }
}

@Component
class DynService {
    public void run() { }
}
