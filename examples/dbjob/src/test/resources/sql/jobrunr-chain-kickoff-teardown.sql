-- jobrunr:chain-kickoff teardown — isolated_instance 는 테스트별 스키마째 폐기되므로 테스트가 부르지 않는다.
-- 대조군 행만 tid 범위로 지운다(START·FOLLOW 행 id 는 SUT 가 만든 UUID 라 tid 로 한정할 수 없다 — 공유 스키마에서 이 진입점을 돌리지 않는다)
DELETE FROM CHAIN_LOG WHERE id = CONCAT(${TID}, '-ctl');
