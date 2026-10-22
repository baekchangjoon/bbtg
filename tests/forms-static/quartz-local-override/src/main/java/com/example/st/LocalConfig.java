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
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.support.PropertySourcesPlaceholderConfigurer;
import org.springframework.core.io.ClassPathResource;

@Configuration
@PropertySource("classpath:job.properties")
public class LocalConfig {
    @Value("${job.cron}")
    private String jobCron;

    @Bean
    public static PropertySourcesPlaceholderConfigurer propertyConfigurer() {
        PropertySourcesPlaceholderConfigurer configurer = new PropertySourcesPlaceholderConfigurer();
        configurer.setLocation(new ClassPathResource("job.properties"));
        configurer.setLocalOverride(true);
        return configurer;
    }

    @Bean
    public JobDetailFactoryBean localJobDetail() {
        JobDetailFactoryBean factory = new JobDetailFactoryBean();
        factory.setJobClass(LocalJob.class);
        factory.setName("localJob");
        factory.setGroup("local");
        factory.setDurability(true);
        return factory;
    }

    @Bean
    public CronTriggerFactoryBean localTrigger(JobDetail localJobDetail) {
        CronTriggerFactoryBean factory = new CronTriggerFactoryBean();
        factory.setJobDetail(localJobDetail);
        factory.setCronExpression(jobCron);
        return factory;
    }

    @Bean
    public SchedulerFactoryBean localScheduler(CronTrigger localTrigger) {
        SchedulerFactoryBean factory = new SchedulerFactoryBean();
        factory.setTriggers(localTrigger);
        return factory;
    }
}
