package com.example.dbjob.service;

import com.example.dbjob.mapper.ReportMapper;
import org.springframework.stereotype.Service;

@Service
public class ReportService {

    private final ReportMapper reportMapper;
    private final PartnerClient partnerClient;

    public ReportService(ReportMapper reportMapper, PartnerClient partnerClient) {
        this.reportMapper = reportMapper;
        this.partnerClient = partnerClient;
    }

    /** REPORT_LOG 대기 행(partner_ref 없음)마다 파트너에 보고하고 응답을 partner_ref 로 저장한다. 파트너 실패는 예외로 전파(JobRunr 재시도). */
    public void publish() {
        for (String id : reportMapper.selectPendingIds()) {
            String partnerRef = partnerClient.post("/t/{tid}/report", id);
            reportMapper.updatePartnerRef(id, partnerRef);
        }
    }
}
