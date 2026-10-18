package com.example.dbjob.service;

import com.example.dbjob.mapper.SettlementMapper;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

@Service
public class SettlementService {

    private final SettlementMapper settlementMapper;

    public SettlementService(SettlementMapper settlementMapper) {
        this.settlementMapper = settlementMapper;
    }

    /** SETTLE_REQ status='PENDING' 행마다 SETTLEMENT 를 넣고 요청을 DONE 으로 바꾼다. */
    @Transactional
    public void settlePending() {
        for (String reqId : settlementMapper.selectPendingIds()) {
            settlementMapper.insertSettlement("S-" + reqId, reqId);
            settlementMapper.markDone(reqId);
        }
    }
}
