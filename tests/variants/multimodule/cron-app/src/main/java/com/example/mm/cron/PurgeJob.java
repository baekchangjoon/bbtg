package com.example.mm.cron;

import java.sql.SQLException;

/** 환경변수 PURGE_CRON으로 크론을 정하는 Runnable. */
public class PurgeJob implements Runnable {
    @Override
    public void run() {
        try {
            Cron4jMain.insert("purge_log");
        } catch (SQLException e) {
            e.printStackTrace();
        }
    }
}
