package com.example.order.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/**
 * 브로커 자원 누수 진단 (E2E-L13, REQ-236c — 수작성 진단, SKILL 생성 대상 아님. --include-tags diagnostic 일 때만 실행).
 * StatsListener 폴백 인스턴스를 띄운 뒤 ListenerLauncher.close() 를 의도적으로 우회한다: 컨테이너만 stop·rm 하고
 * 토픽 page-views.<tid>·group stats-svc.<tid> 는 남긴다 → run-listener-tests 가 exit 4 로 잔존 이름을 출력하고 삭제하지 않아야 한다.
 * (테스트 스키마는 정상 정리한다 — 누수는 브로커 자원만.)
 */
@Tag("diagnostic")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class LeakTopicDiagnosticTest {

    private static final String STEM = "stats-listener-on-page-view";

    @Test
    void topicLeft_whenCloseBypassed() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            ListenerLauncher app = ListenerLauncher.startIsolated(tid, STEM,               // 의도적 누수: try-with-resources·close() 없음
                    List.of("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofSeconds(20));
            try (KafkaProbe kafka = KafkaProbe.open(tid)) {
                KafkaProbe.Sent sent = kafka.send(app.destination(), tid, """
                    {"day":"2026-10-18"}""", Map.of());
                kafka.awaitProcessed(sent, app.group(), Duration.ofSeconds(30));
                assertEquals(1, s.db().count("SELECT view_count FROM PAGE_STATS WHERE day = '2026-10-18'"));
            }
            // 컨테이너만 정상 종료·제거한다 (브로커 자원은 그대로). docker stop 으로 내려야 컨슈머가 group 을 떠나
            // 스크립트가 남은 group 을 바로 지울 수 있다 (rm -f 만 하면 session.timeout 45초 동안 멤버가 남는다)
            Process stop = new ProcessBuilder(BatchLauncher.dockerBinary(), "stop", "-t", "10", app.containerName()).redirectErrorStream(true).start();
            assertTrue(stop.waitFor(40, TimeUnit.SECONDS), "docker stop 40초 초과");
            assertEquals(null, BatchLauncher.dockerRemove(app.containerName()));
            System.out.println("LEAK_DIAGNOSTIC left topic " + app.destination() + " group " + app.group());
        }
    }
}
