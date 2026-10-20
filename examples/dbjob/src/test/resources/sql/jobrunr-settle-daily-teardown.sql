-- jobrunr:settle-daily teardown — isolated_instance 는 테스트별 스키마째 폐기되므로 테스트가 부르지 않는다.
-- 공유 스키마에서 손으로 돌릴 때를 위한 tid 범위 DELETE
DELETE FROM SETTLEMENT WHERE req_id LIKE CONCAT(${TID}, '-%');
DELETE FROM SETTLE_REQ WHERE id LIKE CONCAT(${TID}, '-%');
