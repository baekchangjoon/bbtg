package com.example.dbjob.jobs;

import com.example.dbjob.service.ReportService;
import org.jobrunr.jobs.annotations.Job;
import org.jobrunr.jobs.annotations.Recurring;
import org.springframework.stereotype.Component;

@Component
public class ReportJobs {

    private final ReportService reportService;

    public ReportJobs(ReportService reportService) {
        this.reportService = reportService;
    }

    @Recurring(id = "weekly-report", cron = "0 3 * * MON")
    @Job(name = "weekly-report", retries = 2)
    public void weeklyReport() {
        reportService.publish();
    }
}
