package io.bbtg.agent.impl;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.time.Instant;

/**
 * 시계 이동 OFFSET parity probe(REQ-537a, spec §7.3): {@code common_lib/clock_parity_cases.txt}의 각 행을 {@link ClockInstaller#shift}로
 * 계산해 {@code ROW <n> <offset_ms>|<fire_real_ms>|<target_iso>}를 찍는다(agent 없이 같은 JVM — Python {@code clock_offset_ms}와 대조).
 * 인자: 표 파일 경로.
 */
public final class ClockParityProbe {
    private ClockParityProbe() {
    }

    public static void main(String[] args) throws Exception {
        int n = 0;
        for (String line : Files.readAllLines(Paths.get(args[0]), StandardCharsets.UTF_8)) {
            if (line.isBlank() || line.startsWith("#")) {
                continue;
            }
            String[] f = line.split("\\|");
            ClockInstaller.Shift shift = ClockInstaller.shift(f[0], f[1], Long.parseLong(f[2]), Instant.parse(f[3]).toEpochMilli());
            System.out.println("ROW " + n++ + " " + shift.offsetMs + "|" + shift.fireRealMs + "|" + shift.targetIso);
        }
    }
}
