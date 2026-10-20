-- jobrunr:settle-daily noTarget: PENDING 요청 0건 (이미 DONE 인 요청 1건만)
INSERT INTO SETTLE_REQ (id, amount, status) VALUES (CONCAT(${TID}, '-r9'), 99.00, 'DONE');
