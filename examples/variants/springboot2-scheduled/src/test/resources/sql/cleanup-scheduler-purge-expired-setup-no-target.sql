-- purgeExpired noTarget 시드: 대상(EXPIRED) 0행 — PENDING·DONE 은 그대로 남아야 한다.
INSERT INTO ORDERS (order_id, partner_id, amount_usd, status) VALUES (CONCAT(${TID}, '-1'), CONCAT('P', ${TID}), 10.00, 'PENDING');
INSERT INTO ORDERS (order_id, partner_id, amount_usd, status) VALUES (CONCAT(${TID}, '-2'), CONCAT('P', ${TID}), 20.00, 'DONE');
