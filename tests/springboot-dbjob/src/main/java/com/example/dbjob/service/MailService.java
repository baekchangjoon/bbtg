package com.example.dbjob.service;

import com.example.dbjob.mail.MailRequest;
import com.example.dbjob.mapper.MailLogMapper;
import org.springframework.stereotype.Service;

@Service
public class MailService {

    private final PartnerClient partnerClient;
    private final MailLogMapper mailLogMapper;

    public MailService(PartnerClient partnerClient, MailLogMapper mailLogMapper) {
        this.partnerClient = partnerClient;
        this.mailLogMapper = mailLogMapper;
    }

    public void send(MailRequest request) {
        partnerClient.post("/t/{tid}/mail", request.mailId());
        mailLogMapper.insert(request.mailId(), "SENT");
    }
}
