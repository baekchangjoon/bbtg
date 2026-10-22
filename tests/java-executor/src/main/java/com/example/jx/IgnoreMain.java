package com.example.jx;

import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.SQLException;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

/** 음성 fixture: 시작 시 주기 재정의 키를 덮어써 -D 재정의가 무효가 된다(진단 테스트 "override not effective"). */
public class IgnoreMain {
    public static void main(String[] args) throws Exception {
        System.setProperty("tick.period.ms", "3600000");
        ScheduledExecutorService exec = Executors.newScheduledThreadPool(1);
        long tickInitialMs = Long.parseLong(System.getProperty("tick.initial.ms", "600000"));
        long tickPeriodMs = Long.parseLong(System.getProperty("tick.period.ms", "600000"));
        exec.scheduleAtFixedRate(IgnoreMain::tick, tickInitialMs, tickPeriodMs, TimeUnit.MILLISECONDS);
        System.out.println("executor app started");
        Thread.currentThread().join();
    }

    static void tick() {
        try (Connection connection = Main.connect();
             PreparedStatement statement = connection.prepareStatement("INSERT INTO tick_log (created_at) VALUES (NOW(3))")) {
            statement.executeUpdate();
        } catch (SQLException e) {
            e.printStackTrace();
        }
    }
}
