-- strictJob 시드: 기준일 ${AS_OF} 의 미마감 원장 2건(잔액 양수) + 이미 마감된 원장 1건. ${AS_OF} 는 테스트별 고유 날짜(identity_param=asOfDate).
INSERT INTO LEDGER (AS_OF, ACCOUNT, BALANCE, CLOSED) VALUES (${AS_OF}, CONCAT(${TID}, '-A'), 1500.00, 'N');
INSERT INTO LEDGER (AS_OF, ACCOUNT, BALANCE, CLOSED) VALUES (${AS_OF}, CONCAT(${TID}, '-B'), 0.00, 'N');
INSERT INTO LEDGER (AS_OF, ACCOUNT, BALANCE, CLOSED) VALUES (${AS_OF}, CONCAT(${TID}, '-C'), 700.00, 'Y');
