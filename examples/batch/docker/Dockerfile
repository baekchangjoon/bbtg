# bbtg generate-batch-tests Pre-Step — 배치 실행 이미지.
# jar 는 run-batch-job 이 compose build 직전에 `mvn -q -DskipTests package` 로 만든다 (spring-boot-maven-plugin repackage → fat jar).
FROM eclipse-temurin:17-jre
COPY target/settle-batch-1.0.0-SNAPSHOT.jar /app/app.jar
ENTRYPOINT ["java", "-jar", "/app/app.jar"]
