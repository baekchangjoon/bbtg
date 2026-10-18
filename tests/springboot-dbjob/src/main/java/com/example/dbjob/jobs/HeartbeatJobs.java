package com.example.dbjob.jobs;

import com.example.dbjob.mapper.HeartbeatMapper;
import java.util.UUID;
import org.jobrunr.jobs.annotations.Recurring;
import org.springframework.stereotype.Component;

@Component
public class HeartbeatJobs {

    private final HeartbeatMapper heartbeatMapper;

    public HeartbeatJobs(HeartbeatMapper heartbeatMapper) {
        this.heartbeatMapper = heartbeatMapper;
    }

    @Recurring(id = "heartbeat", interval = "PT30S")
    public void ping() {
        heartbeatMapper.insert(UUID.randomUUID().toString());
    }
}
