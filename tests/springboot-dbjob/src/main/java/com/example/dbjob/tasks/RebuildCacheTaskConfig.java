package com.example.dbjob.tasks;

import com.example.dbjob.mapper.CacheStatsMapper;
import com.github.kagkarlsson.scheduler.task.helper.OneTimeTask;
import com.github.kagkarlsson.scheduler.task.helper.Tasks;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
public class RebuildCacheTaskConfig {

    @Bean
    OneTimeTask<Void> rebuildCache(CacheStatsMapper cacheStatsMapper) {
        return Tasks.oneTime("rebuild-cache")
                .execute((inst, ctx) -> cacheStatsMapper.increment());
    }
}
