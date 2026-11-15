FROM eclipse-temurin:11-jre
COPY cron-app/build/libs/cron-app-1.0.0-SNAPSHOT.jar /app/app.jar
COPY cron-app/build/bbtg-lib /app/lib
