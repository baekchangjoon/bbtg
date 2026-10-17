-- settlementJob 정리: 이 테스트의 파티션 키(${PARTNER_ID}) 행만 지운다. 메타테이블(BATCH_*)은 지우지 않는다 (실행 이력이 관측 대상).
-- utf8mb4_0900_ai_ci 는 대소문자를 구분하지 않으므로 소문자 변형 PARTNER_ID 행(필터 케이스)도 함께 정리된다.
DELETE FROM SETTLEMENT WHERE PARTNER_ID = ${PARTNER_ID};
DELETE FROM ORDERS WHERE PARTNER_ID = ${PARTNER_ID};
DELETE FROM PARTNER WHERE PARTNER_ID = ${PARTNER_ID};
