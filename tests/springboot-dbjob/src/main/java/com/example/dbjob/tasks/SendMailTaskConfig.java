package com.example.dbjob.tasks;

import com.example.dbjob.mail.MailRequest;
import com.example.dbjob.service.MailService;
import com.github.kagkarlsson.scheduler.task.helper.OneTimeTask;
import com.github.kagkarlsson.scheduler.task.helper.Tasks;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
public class SendMailTaskConfig {

    @Bean
    OneTimeTask<MailRequest> sendMail(MailService mailService) {
        return Tasks.oneTime("send-mail", MailRequest.class)
                .execute((inst, ctx) -> mailService.send(inst.getData()));
    }
}
