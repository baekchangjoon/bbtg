-- Cron4jMain#execute@0 실패 시나리오: 오류 표식 행 (ArchiveTask 가 archive_attempt 기록 뒤 이 행을 보고 예외를 던진다)
INSERT INTO archive_marker (created_at) VALUES (NOW());
