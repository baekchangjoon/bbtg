-- ReportMain#settle@2 실패 시나리오: 오류 표식 행 (settle() 이 settle_attempt 기록 뒤 이 행을 보고 예외를 던진다)
INSERT INTO settle_marker (created_at) VALUES (NOW());
