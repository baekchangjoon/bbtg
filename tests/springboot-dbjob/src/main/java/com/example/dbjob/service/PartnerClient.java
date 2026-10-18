package com.example.dbjob.service;

import com.example.dbjob.mapper.PartnerSyncMapper;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

@Component
public class PartnerClient {

    private final RestClient client;

    public PartnerClient(RestClient.Builder builder, @Value("${app.partner.base-url}") String baseUrl) {
        this.client = builder.baseUrl(baseUrl).build();
    }

    /** POST {base}{pathTemplate} — tid 는 id 의 첫 '-' 앞부분. 응답 본문을 돌려준다. */
    public String post(String pathTemplate, String id) {
        int dash = id.indexOf('-');
        String tid = dash < 0 ? id : id.substring(0, dash);
        return client.post().uri(pathTemplate, tid).body(id).retrieve().body(String.class);
    }

    /** PARTNER_SYNC 대기 행(partner_ref 없음)마다 POST {base}/t/{tid}/sync — tid 는 행 id 의 첫 '-' 앞부분. 응답을 partner_ref 로 저장한다. */
    public void sync(PartnerSyncMapper partnerSyncMapper) {
        for (String id : partnerSyncMapper.selectPendingIds()) {
            String partnerRef = post("/t/{tid}/sync", id);
            partnerSyncMapper.updatePartnerRef(id, partnerRef);
        }
    }
}
