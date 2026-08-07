FROM eclipse-temurin:21-jre

WORKDIR /app

COPY build/libs/demoopenapi-1.0.0-SNAPSHOT.jar app.jar

# JaCoCo agent mount point
RUN mkdir -p /jacoco /jacoco-output

EXPOSE 8080

ENTRYPOINT ["java", "-jar", "app.jar"]
