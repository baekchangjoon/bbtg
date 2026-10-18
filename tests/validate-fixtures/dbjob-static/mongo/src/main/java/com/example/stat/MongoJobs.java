package com.example.stat;

import com.mongodb.client.MongoClient;
import org.jobrunr.jobs.annotations.Recurring;
import org.jobrunr.storage.StorageProvider;
import org.jobrunr.storage.nosql.mongo.MongoDBStorageProvider;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.stereotype.Component;

@Configuration
class MongoStorageConfig {
    @Bean
    StorageProvider storageProvider(MongoClient client) {
        return new MongoDBStorageProvider(client);
    }
}

@Component
class MongoJobs {
    @Recurring(id = "m1", cron = "0 1 * * *")
    public void run() { }
}
