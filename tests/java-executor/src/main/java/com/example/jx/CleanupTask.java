package com.example.jx;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.SQLException;
import java.util.TimerTask;

/** @4: 하드코딩 외부 호출 http://legacy-partner:8080/cleanup (spec §6.3 lock 경로). */
class CleanupTask extends TimerTask {
    @Override
    public void run() {
        try (Connection connection = Main.connect();
             PreparedStatement statement = connection.prepareStatement("INSERT INTO cleanup_log (created_at) VALUES (NOW(3))")) {
            statement.executeUpdate();
        } catch (SQLException e) {
            e.printStackTrace();
        }
        try {
            HttpClient.newHttpClient().send(HttpRequest.newBuilder(URI.create("http://legacy-partner:8080/cleanup"))
                    .POST(HttpRequest.BodyPublishers.ofString("{}")).build(), HttpResponse.BodyHandlers.discarding());
        } catch (IOException e) {
            e.printStackTrace();
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }
}
