-- dbscheduler:purge-expired 참조 데이터 (테스트별 스키마, tid 범위). 만료 2건(삭제 대상) + 미만료 1건
INSERT INTO EXPIRING_ITEM (id, expires_at) VALUES (CONCAT(${TID}, '-e1'), '2000-01-01 00:00:00.000');
INSERT INTO EXPIRING_ITEM (id, expires_at) VALUES (CONCAT(${TID}, '-e2'), '2020-06-30 12:00:00.000');
INSERT INTO EXPIRING_ITEM (id, expires_at) VALUES (CONCAT(${TID}, '-f1'), '2099-12-31 00:00:00.000');
