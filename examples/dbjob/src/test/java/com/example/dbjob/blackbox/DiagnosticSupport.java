package com.example.dbjob.blackbox;

import java.sql.Connection;
import java.time.Duration;
import java.util.List;

/**
 * 진단 테스트(blackbox/diagnostic/, 패키지 …blackbox.diagnostic) 전용 공개 다리.
 * 지원 클래스(DbJobEnv·TestSchema·BatchLauncher)는 package-private 이라 하위 패키지에서 직접 쓸 수 없으므로 필요한 것만 공개로 넘긴다.
 * E2E-D3·D9②·D12·D13 진단용 수작성 클래스다 — 생성 지시서(D4)의 산출물이 아니며 DB1~DB7 검증 대상도 아니다.
 */
public final class DiagnosticSupport {

    private DiagnosticSupport() {}

    public static String nextTid() { return BatchLauncher.nextTid(); }

    /** 테스트별 스키마(TestSchema.create). close() 가 DROP 한다. */
    public static AutoCloseable createSchema(String tid) throws Exception { return TestSchema.create(tid); }

    public static String schemaName(AutoCloseable schema) { return ((TestSchema) schema).name(); }

    public static Connection connect(AutoCloseable schema) throws Exception { return ((TestSchema) schema).db().connect(); }

    /** DbJobEnv.startInstance(동거 가드 → compose run -d → 준비 → 주차). close() 가 stop·rm·run record. */
    public static AutoCloseable startInstance(String tid, String stem, AutoCloseable schema, Duration allowance) throws Exception {
        return DbJobEnv.startInstance(tid, stem, (TestSchema) schema, List.of(), allowance);
    }

    /** 주차 없이 SUT 를 띄울 원래 명령(DbJobEnv.startCommand) — heartbeat 첫 실행 실측용. 정리는 호출자가 dockerStopRemove 로 한다. */
    public static List<String> rawStartCommand(String tid, String stem, AutoCloseable schema) {
        return DbJobEnv.startCommand(tid, DbJobEnv.context(stem), ((TestSchema) schema).containerJdbcUrl(), List.of());
    }

    public static String containerName(String tid) { return BatchLauncher.containerName(tid); }

    public static String dockerBinary() { return BatchLauncher.dockerBinary(); }

    /** docker stop -t 10 → docker rm. rm 실패 메시지(성공이면 null)를 돌려준다. */
    public static String dockerStopRemove(String name) {
        try {
            DbJobEnv.REAL.ops().stop(name);
        } catch (Exception ignored) {
            // 이미 멈춘 컨테이너 — rm 으로 넘어간다
        }
        return DbJobEnv.REAL.ops().rm(name);
    }
}
