-- dbscheduler:purge-expired teardown — isolated_instance 는 테스트별 스키마째 폐기되므로 테스트가 부르지 않는다. tid 범위 DELETE
DELETE FROM EXPIRING_ITEM WHERE id LIKE CONCAT(${TID}, '-%');
