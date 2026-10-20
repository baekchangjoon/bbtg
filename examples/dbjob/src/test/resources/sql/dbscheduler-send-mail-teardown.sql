-- dbscheduler:send-mail teardown — isolated_instance(주입)는 테스트별 스키마째 폐기되므로 테스트가 부르지 않는다. tid 범위 DELETE
DELETE FROM MAIL_LOG WHERE mail_id LIKE CONCAT(${TID}, '-%');
DELETE FROM EXPIRING_ITEM WHERE id LIKE CONCAT(${TID}, '-%');
