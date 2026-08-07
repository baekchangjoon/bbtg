-- Setup SQL for POST /order/create
-- 병렬 안전: 모든 식별자는 ${PLACEHOLDER}를 사용하여 메서드별 고유값으로 치환됩니다
INSERT INTO ORDERS (ORDER_ID, PHONE, GIFT_NO, AMOUNT, STATUS) VALUES ('${ORDER_ID}', '${PHONE}', 'G001', 1000, 'PENDING');
