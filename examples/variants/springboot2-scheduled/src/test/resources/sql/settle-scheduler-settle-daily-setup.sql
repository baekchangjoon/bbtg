-- settleDaily 시드: PENDING 3건(대상) + DONE 1건(비대상, OrderMapper.findPending 의 WHERE status = 'PENDING' 에 걸리지 않음).
-- 금액(USD) × 1350 = 13500.00 / 27675.00 / 1660.50 KRW. 키는 ${TID} 접두 — lock 모드(공유 스키마)에서도 다른 테스트 행과 섞이지 않는다.
INSERT INTO ORDERS (order_id, partner_id, amount_usd, status) VALUES (CONCAT(${TID}, '-1'), CONCAT('P', ${TID}), 10.00, 'PENDING');
INSERT INTO ORDERS (order_id, partner_id, amount_usd, status) VALUES (CONCAT(${TID}, '-2'), CONCAT('P', ${TID}), 20.50, 'PENDING');
INSERT INTO ORDERS (order_id, partner_id, amount_usd, status) VALUES (CONCAT(${TID}, '-3'), CONCAT('P', ${TID}), 1.23, 'PENDING');
INSERT INTO ORDERS (order_id, partner_id, amount_usd, status) VALUES (CONCAT(${TID}, '-9'), CONCAT('P', ${TID}), 99.00, 'DONE');
