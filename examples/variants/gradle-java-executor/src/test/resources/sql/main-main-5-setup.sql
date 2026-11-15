-- Main#main@5 실패 시나리오: 오류 표식 행 (runFailTask 가 fail_attempt 기록 뒤 이 행을 보고 예외를 던진다)
INSERT INTO fail_marker (created_at) VALUES (NOW(3));
