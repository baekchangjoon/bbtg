-- jobrunr:settle-daily 참조 데이터 (테스트별 스키마, tid 범위). PENDING 3건은 정산 대상, DONE 1건은 대상 아님
INSERT INTO SETTLE_REQ (id, amount, status) VALUES (CONCAT(${TID}, '-r1'), 1000.00, 'PENDING');
INSERT INTO SETTLE_REQ (id, amount, status) VALUES (CONCAT(${TID}, '-r2'), 2500.50, 'PENDING');
INSERT INTO SETTLE_REQ (id, amount, status) VALUES (CONCAT(${TID}, '-r3'), 10.00, 'PENDING');
INSERT INTO SETTLE_REQ (id, amount, status) VALUES (CONCAT(${TID}, '-r9'), 99.00, 'DONE');
