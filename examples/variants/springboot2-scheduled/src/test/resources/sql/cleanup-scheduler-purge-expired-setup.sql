-- purgeExpired 시드: EXPIRED 2건(삭제 대상) + PENDING 1건(보존) → 실행 후 1행 남음.
INSERT INTO ORDERS (order_id, partner_id, amount_usd, status) VALUES (CONCAT(${TID}, '-1'), CONCAT('P', ${TID}), 10.00, 'EXPIRED');
INSERT INTO ORDERS (order_id, partner_id, amount_usd, status) VALUES (CONCAT(${TID}, '-2'), CONCAT('P', ${TID}), 20.00, 'EXPIRED');
INSERT INTO ORDERS (order_id, partner_id, amount_usd, status) VALUES (CONCAT(${TID}, '-3'), CONCAT('P', ${TID}), 30.00, 'PENDING');
