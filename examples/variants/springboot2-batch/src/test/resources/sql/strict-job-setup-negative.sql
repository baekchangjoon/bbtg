-- strictJob Error Path 시드: 기준일 ${AS_OF} 의 미마감 원장 중 1건이 음수 잔액 → negativeBalanceGuard 가 IllegalStateException.
INSERT INTO LEDGER (AS_OF, ACCOUNT, BALANCE, CLOSED) VALUES (${AS_OF}, CONCAT(${TID}, '-A'), 1500.00, 'N');
INSERT INTO LEDGER (AS_OF, ACCOUNT, BALANCE, CLOSED) VALUES (${AS_OF}, CONCAT(${TID}, '-N'), -10.00, 'N');
