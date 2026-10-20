-- dbscheduler:partner-sync 참조 데이터 (테스트별 스키마, tid 범위). partner_ref 가 NULL 인 동기화 대기 2건
INSERT INTO PARTNER_SYNC (id, partner_ref) VALUES (CONCAT(${TID}, '-p1'), NULL);
INSERT INTO PARTNER_SYNC (id, partner_ref) VALUES (CONCAT(${TID}, '-p2'), NULL);
