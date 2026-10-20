INSERT INTO outbox (payload, status) VALUES (CONCAT('{"id":"', ${TID}, '-1"}'), 'PENDING'), (CONCAT('{"id":"', ${TID}, '-2"}'), 'PENDING');
