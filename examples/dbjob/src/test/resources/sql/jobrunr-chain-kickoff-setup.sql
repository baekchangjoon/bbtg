-- jobrunr:chain-kickoff 대조군: 잡과 무관한 기존 행 1건 — 잡은 새 START·FOLLOW 행만 쓰고 이 행을 건드리지 않아야 한다
INSERT INTO CHAIN_LOG (id, step) VALUES (CONCAT(${TID}, '-ctl'), 'MANUAL');
