package com.example.dbjob.jobs;

import com.example.dbjob.service.ChainService;
import org.jobrunr.jobs.annotations.Recurring;
import org.jobrunr.scheduling.BackgroundJob;
import org.springframework.stereotype.Component;

@Component
public class ChainJobs {

    private final ChainService chainService;

    public ChainJobs(ChainService chainService) {
        this.chainService = chainService;
    }

    @Recurring(id = "chain-kickoff", interval = "PT6H")
    public void kickoff() {
        String id = chainService.start();
        BackgroundJob.enqueue(() -> chainService.follow(id));
    }
}
