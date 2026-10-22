package com.example.st;

import javax.sql.DataSource;
import org.quartz.CronTrigger;
import org.quartz.JobDetail;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.PropertySource;
import org.springframework.scheduling.quartz.CronTriggerFactoryBean;
import org.springframework.scheduling.quartz.JobDetailFactoryBean;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.scheduling.quartz.SchedulerFactoryBean;

@Configuration
@PropertySource("classpath:db.properties")
public class ClusterConfig {
    @Value("${db.url}")
    private String dbUrl;

    @Bean
    public DataSource dataSource() {
        return new DriverManagerDataSource(dbUrl);
    }

    @Bean
    public JobDetailFactoryBean syncJobDetail() {
        JobDetailFactoryBean factory = new JobDetailFactoryBean();
        factory.setJobClass(SyncJob.class);
        factory.setName("syncJob");
        factory.setGroup("sync");
        factory.setDurability(true);
        return factory;
    }

    @Bean
    public CronTriggerFactoryBean syncTrigger(JobDetail syncJobDetail) {
        CronTriggerFactoryBean factory = new CronTriggerFactoryBean();
        factory.setJobDetail(syncJobDetail);
        factory.setCronExpression("0 0 3 * * ?");
        return factory;
    }

    @Bean
    public SchedulerFactoryBean clusterScheduler(DataSource dataSource, CronTrigger syncTrigger) {
        SchedulerFactoryBean factory = new SchedulerFactoryBean();
        factory.setConfigLocation(new org.springframework.core.io.ClassPathResource("quartz-cluster.properties"));
        factory.setDataSource(dataSource);
        factory.setTriggers(syncTrigger);
        return factory;
    }
}
