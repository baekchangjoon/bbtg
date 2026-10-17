-- settlementJob 변형 케이스용 시드: 제휴사 1건만 (주문은 테스트가 케이스별 금액·상태로 직접 INSERT 한다)
INSERT INTO PARTNER (PARTNER_ID, PARTNER_NAME, FEE_RATE) VALUES (${PARTNER_ID}, 'bbtg settlement partner', 0.0333);
