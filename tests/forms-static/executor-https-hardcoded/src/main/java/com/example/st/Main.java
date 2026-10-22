package com.example.st;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.sql.Connection;
import java.sql.DriverManager;
import java.util.Timer;
import java.util.TimerTask;

public class Main {
    public static void main(String[] args) {
        new Timer().schedule(new TimerTask() {
            @Override
            public void run() {
                push();
            }
        }, 1800000L, 1800000L);
        System.out.println("https executor app started");
    }

    static void push() {
        try (Connection connection = DriverManager.getConnection(System.getProperty("db.url"))) {
            connection.createStatement().executeUpdate("INSERT INTO push_log (at) VALUES (NOW(3))");
            HttpClient.newHttpClient().send(HttpRequest.newBuilder(URI.create("https://partner.example.com/push"))
                    .POST(HttpRequest.BodyPublishers.ofString("{}")).build(), HttpResponse.BodyHandlers.discarding());
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }
}
