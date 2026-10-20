-- dbscheduler:rebuild-cache 대상 행 보장: 집계 행 (1, 0)은 init-db DDL 이 넣는다. 없을 때만 다시 넣는다(멱등) — 테스트는 기준선 차분으로 단언한다
INSERT INTO CACHE_STATS (id, rebuilds) SELECT 1, 0 FROM DUAL WHERE NOT EXISTS (SELECT 1 FROM CACHE_STATS WHERE id = 1);
