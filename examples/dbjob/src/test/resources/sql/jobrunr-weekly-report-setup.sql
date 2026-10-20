-- jobrunr:weekly-report 참조 데이터 (테스트별 스키마, tid 범위). partner_ref 가 NULL 인 보고 대기 1건
INSERT INTO REPORT_LOG (id, week, partner_ref) VALUES (CONCAT(${TID}, '-w1'), '2026-W43', NULL);
