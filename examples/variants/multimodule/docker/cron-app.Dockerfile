FROM eclipse-temurin:11-jre
COPY cron-app/target/cron-app-1.0.0-SNAPSHOT.jar /app/app.jar
COPY cron-app/target/bbtg-lib /app/lib
