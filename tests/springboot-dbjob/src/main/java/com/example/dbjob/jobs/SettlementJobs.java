package com.example.dbjob.jobs;

import com.example.dbjob.service.SettlementService;
import org.jobrunr.jobs.annotations.Job;
import org.jobrunr.jobs.annotations.Recurring;
import org.springframework.stereotype.Component;

@Component
public class SettlementJobs {

    private final SettlementService settlementService;

    public SettlementJobs(SettlementService settlementService) {
        this.settlementService = settlementService;
    }

    @Recurring(id = "settle-daily", cron = "${app.jobs.settle-cron}")
    @Job(name = "settle-daily")
    public void settleDaily() {
        settlementService.settlePending();
    }
}
