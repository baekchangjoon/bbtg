-- lock 모드(공유 기본 스키마) 전용 teardown: 이 테스트의 ${TID} 접두 행만 지운다 (db_per_test 는 스키마 DROP 이 대신한다).
DELETE FROM SETTLEMENT WHERE order_id LIKE CONCAT(${TID}, '-%');
DELETE FROM ORDERS WHERE order_id LIKE CONCAT(${TID}, '-%');
