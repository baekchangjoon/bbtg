-- dbscheduler:notify-user teardown (shared_correlated — 공유 SUT 의 run 스키마). tid 범위 DELETE 만
DELETE FROM NOTIFICATION WHERE user_id LIKE CONCAT(${TID}, '-%');
DELETE FROM NOTIFICATION WHERE user_id LIKE CONCAT('FAIL-', ${TID}, '-%');
