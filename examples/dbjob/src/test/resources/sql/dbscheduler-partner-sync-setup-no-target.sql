-- dbscheduler:partner-sync noTarget: 동기화 대기 0건 (이미 동기화한 행 1건만)
INSERT INTO PARTNER_SYNC (id, partner_ref) VALUES (CONCAT(${TID}, '-p9'), 'PREV-REF');
