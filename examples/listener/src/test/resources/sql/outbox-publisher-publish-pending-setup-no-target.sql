INSERT INTO OUTBOX (id, payload, status) VALUES (CONCAT(${TID}, '-9'), CONCAT('{"orderId":"', ${TID}, '-9","amount":1.00}'), 'SENT');
