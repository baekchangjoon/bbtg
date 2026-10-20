-- dbscheduler:purge-expired noTarget: 만료 0건 (미만료 1건만)
INSERT INTO EXPIRING_ITEM (id, expires_at) VALUES (CONCAT(${TID}, '-f1'), '2099-12-31 00:00:00.000');
