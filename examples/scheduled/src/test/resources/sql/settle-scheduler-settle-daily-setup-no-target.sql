-- settleDaily noTarget 시드: 대상(PENDING) 0행 — 비대상 DONE·EXPIRED 만 있어 정산이 아무것도 쓰지 않아야 한다.
INSERT INTO ORDERS (order_id, partner_id, amount_usd, status) VALUES (CONCAT(${TID}, '-8'), CONCAT('P', ${TID}), 5.00, 'EXPIRED');
INSERT INTO ORDERS (order_id, partner_id, amount_usd, status) VALUES (CONCAT(${TID}, '-9'), CONCAT('P', ${TID}), 99.00, 'DONE');
