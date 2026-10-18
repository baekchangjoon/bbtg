INSERT INTO OUTBOX (id, payload, status) VALUES (CONCAT(${TID}, '-1'), CONCAT('{"orderId":"', ${TID}, '-1","amount":100.00}'), 'NEW');
INSERT INTO OUTBOX (id, payload, status) VALUES (CONCAT(${TID}, '-2'), CONCAT('{"orderId":"', ${TID}, '-2","amount":250.50}'), 'NEW');
INSERT INTO OUTBOX (id, payload, status) VALUES (CONCAT(${TID}, '-9'), CONCAT('{"orderId":"', ${TID}, '-9","amount":1.00}'), 'SENT');
