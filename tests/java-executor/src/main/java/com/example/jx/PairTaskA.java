package com.example.jx;

import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.TimerTask;

/** 536c 작업 A: 시도 기록 후 pair_marker 행이 있으면 예외 — 같은 Timer 의 스레드가 죽어 B 도 멈춘다. */
class PairTaskA extends TimerTask {
    @Override
    public void run() {
        boolean marked;
        try (Connection connection = Main.connect()) {
            try (PreparedStatement attempt = connection.prepareStatement("INSERT INTO pair_attempt (created_at) VALUES (NOW(3))")) {
                attempt.executeUpdate();
            }
            try (PreparedStatement marker = connection.prepareStatement("SELECT 1 FROM pair_marker LIMIT 1");
                 ResultSet rows = marker.executeQuery()) {
                marked = rows.next();
            }
        } catch (SQLException e) {
            throw new IllegalStateException(e);
        }
        if (marked) {
            throw new IllegalStateException("pair_marker present");
        }
    }
}
