package com.example.jx;

import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.SQLException;
import java.util.TimerTask;

/** 536c 작업 B: timer_b_log INSERT. */
class PairTaskB extends TimerTask {
    @Override
    public void run() {
        try (Connection connection = Main.connect();
             PreparedStatement statement = connection.prepareStatement("INSERT INTO timer_b_log (created_at) VALUES (NOW(3))")) {
            statement.executeUpdate();
        } catch (SQLException e) {
            e.printStackTrace();
        }
    }
}
