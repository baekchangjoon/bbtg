-- Main#main@6 실패 시나리오: 오류 표식 행 (PairTaskA 가 pair_attempt 기록 뒤 이 행을 보고 예외를 던져 같은 Timer 스레드가 죽는다)
INSERT INTO pair_marker (created_at) VALUES (NOW(3));
