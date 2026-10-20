-- dbscheduler:rebuild-cache teardown (serialized — 공유 SUT 의 run 스키마). 집계 행은 tid 범위가 없어 지우지 않는다(기준선 차분).
-- noTarget 이 지운 집계 행이 남아 있지 않으면 되살린다(테스트 finally 가 원래 값으로 먼저 되살린다)
INSERT INTO CACHE_STATS (id, rebuilds) SELECT 1, 0 FROM DUAL WHERE NOT EXISTS (SELECT 1 FROM CACHE_STATS WHERE id = 1);
