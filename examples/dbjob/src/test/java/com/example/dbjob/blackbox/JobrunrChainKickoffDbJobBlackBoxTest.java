package com.example.dbjob.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.parallel.ExecutionMode.CONCURRENT;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/**
 * jobrunr:chain-kickoff — 하드코딩 interval(PT6H) recurring. 본문이 후속 잡 ChainService.follow 를 enqueue 한다(비진입점 잡).
 * batch-map: isolation.mode=isolated_instance, trigger.mode=nudge. 후속 잡은 DbJobEnv.awaitJobsDone 으로 기다린다(spec §6.4).
 */
@Tag("dbjob")
@Execution(CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class JobrunrChainKickoffDbJobBlackBoxTest {

    private static final String STEM = "jobrunr-chain-kickoff";

    @Test
    void success_jobrunrChainKickoff() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/jobrunr-chain-kickoff-setup.sql", Map.of("TID", tid));               // 대조군 행
                try (DbJobEnv.Instance app = DbJobEnv.startInstance(tid, STEM, s, List.of(), Duration.ofSeconds(10))) {
                DbJobEnv.Completion c = app.awaitCompletion(app.trigger(), Duration.ofSeconds(60));
                assertTrue(c.succeeded(), c.toString());
                DbJobEnv.awaitJobsDone(s.db(), STEM, "follow", Duration.ofSeconds(60));               // 후속 잡(enqueue)이 끝날 때까지
                assertEquals(1, s.db().count("SELECT COUNT(*) FROM CHAIN_LOG WHERE step = 'START'"));
                assertEquals(1, s.db().count("SELECT COUNT(*) FROM CHAIN_LOG WHERE step = 'FOLLOW'"));
                String startId = s.db().string("SELECT id FROM CHAIN_LOG WHERE step = 'START'");
                assertEquals(1, s.db().count("SELECT COUNT(*) FROM CHAIN_LOG WHERE id = ? AND step = 'FOLLOW'", startId + "-F"), "후속 행은 시작 행 id + '-F'");
                assertEquals(1, s.db().count("SELECT COUNT(*) FROM CHAIN_LOG WHERE id = ? AND step = 'MANUAL'", tid + "-ctl"), "대조군 행 불변");
                assertEquals(3, s.db().count("SELECT COUNT(*) FROM CHAIN_LOG"));
            assertEquals(0, s.db().count("SELECT COUNT(*) FROM HEARTBEAT"), "비대상 heartbeat 이 주차 뒤 실행됨");
            }
        }
    }
}
