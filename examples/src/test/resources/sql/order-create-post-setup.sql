-- POST /order/create 테스트 데이터 (자기 완결적 — 인증 데이터 + 제휴사 + 대조군 주문)
-- 모든 키는 ${PLACEHOLDER} 로 메서드별 고유값이 치환된다 (DDL: docker/init-db/00-init-schema.sql)
-- PARTNER.CP_ID varchar(20) UNIQUE, ENC_KEY varchar(32) (AES-256 키 32바이트), STATUS char(1) {P,S,D}
INSERT INTO PARTNER (PARTNER_SEQ, PARTNER_NAME, CP_ID, ENC_KEY, STATUS)
VALUES (${PARTNER_SEQ}, 'BBTG Partner ${ID}', '${CP_ID}', '${ENC_KEY}', '${PARTNER_STATUS}');

-- AuthInterceptor → AuthService.getApiAuth: API_ID+ACCESS_KEY+SERVICE_ID 로 조회, USE_YN='Y', KEY_TYPE!='T', PARTNER.STATUS='P' 여야 통과
INSERT INTO API_CREDENTIAL (API_ID, ACCESS_KEY, SERVICE_ID, CP_ID, KEY_TYPE, USE_YN)
VALUES ('${API_ID}', '${ACCESS_KEY}', '${SERVICE_ID}', '${CP_ID}', '${KEY_TYPE}', '${USE_YN}');

-- 대조군 주문 (errorPath_code3011 의 중복 GIFT_NO 전제이자, 실패 경로에서 "기존 행 불변" 검증용)
INSERT INTO ORDERS (ORDER_ID, PHONE, GIFT_NO, AMOUNT, STATUS, PARTNER_SEQ)
VALUES (${SEED_ORDER_ID}, '${SEED_PHONE}', '${SEED_GIFT_NO}', 777, 'COMPLETED', ${PARTNER_SEQ});
