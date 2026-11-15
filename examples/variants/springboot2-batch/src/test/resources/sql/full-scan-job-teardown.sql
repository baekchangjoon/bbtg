-- fullScanJob 정리: 이 테스트가 만든 주문(${PARTNER_ID})만 지운다. 메타테이블은 지우지 않는다.
DELETE FROM ORDERS WHERE PARTNER_ID = ${PARTNER_ID};
