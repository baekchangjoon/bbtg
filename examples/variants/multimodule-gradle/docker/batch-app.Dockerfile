FROM eclipse-temurin:11-jre
COPY batch-app/build/libs/batch-app-1.0.0-SNAPSHOT.jar /app/app.jar
COPY batch-app/build/bbtg-lib /app/lib
