-- dbscheduler:notify-user 대조군(교차 오염 0, REQ-374c): 같은 tid 의 다른 사용자 행 1건 — 잡은 데이터의 사용자 행만 넣고 이 행을 건드리지 않는다
INSERT INTO NOTIFICATION (user_id) VALUES (CONCAT(${TID}, '-ctl'));
