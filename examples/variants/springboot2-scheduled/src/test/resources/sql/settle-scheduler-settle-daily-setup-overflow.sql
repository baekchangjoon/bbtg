-- settleDaily 롤백 시드: PENDING 2건 — '-1' 은 정상(10.00 USD), '-2' 는 × 1350 이 SETTLEMENT.amount_krw DECIMAL(15,2) 범위를 넘는다.
-- findPending 은 ORDER BY 가 없어 PK(order_id) 순으로 읽으므로 '-1' 을 처리한 뒤 '-2' INSERT 가 실패한다(MySQL strict mode, 1264) → @Transactional 이면 '-1' 처리도 롤백.
INSERT INTO ORDERS (order_id, partner_id, amount_usd, status) VALUES (CONCAT(${TID}, '-1'), CONCAT('P', ${TID}), 10.00, 'PENDING');
INSERT INTO ORDERS (order_id, partner_id, amount_usd, status) VALUES (CONCAT(${TID}, '-2'), CONCAT('P', ${TID}), 9999999999999.99, 'PENDING');
