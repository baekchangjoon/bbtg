INSERT INTO purge_queue (created_at) VALUES (NOW(3) - INTERVAL 2 DAY), (NOW(3) - INTERVAL 3 DAY);
