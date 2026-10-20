-- dbscheduler:send-mail 참조 데이터 (테스트별 스키마, tid 범위). 비대상 recurring purge-expired 가 지울 만료 행 1건 —
-- 주입 SUT 에서 러너가 비대상 recurring 을 주차하면 남아 있어야 한다(REQ-341f)
INSERT INTO EXPIRING_ITEM (id, expires_at) VALUES (CONCAT(${TID}, '-e1'), '2000-01-01 00:00:00.000');
