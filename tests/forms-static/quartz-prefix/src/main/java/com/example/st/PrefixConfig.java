package com.example.st;

import javax.sql.DataSource;
import org.quartz.CronTrigger;
import org.quartz.JobDetail;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.PropertySource;
import org.springframework.scheduling.quartz.CronTriggerFactoryBean;
import org.springframework.scheduling.quartz.JobDetailFactoryBean;
import org.springframework.scheduling.quartz.SchedulerFactoryBean;

@Configuration
public class PrefixConfig {
    @Bean
    public JobDetailFactoryBean prefixJobDetail() {
        JobDetailFactoryBean factory = new JobDetailFactoryBean();
        factory.setJobClass(PrefixJob.class);
        factory.setName("prefixJob");
        factory.setGroup("prefix");
        factory.setDurability(true);
        return factory;
    }

    @Bean
    public CronTriggerFactoryBean prefixTrigger(JobDetail prefixJobDetail) {
        CronTriggerFactoryBean factory = new CronTriggerFactoryBean();
        factory.setJobDetail(prefixJobDetail);
        factory.setCronExpression("0 0 3 * * ?");
        return factory;
    }

    @Bean
    public SchedulerFactoryBean prefixScheduler(DataSource dataSource, CronTrigger prefixTrigger) {
        SchedulerFactoryBean factory = new SchedulerFactoryBean();
        factory.setConfigLocation(new org.springframework.core.io.ClassPathResource("quartz-prefix.properties"));
        factory.setDataSource(dataSource);
        factory.setTriggers(prefixTrigger);
        return factory;
    }
}
