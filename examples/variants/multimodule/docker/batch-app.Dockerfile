FROM eclipse-temurin:11-jre
COPY batch-app/target/batch-app-1.0.0-SNAPSHOT.jar /app/app.jar
COPY batch-app/target/bbtg-lib /app/lib
