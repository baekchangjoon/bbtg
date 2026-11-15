FROM eclipse-temurin:8-jre
# bbtg generate-batch-tests Pre-Step — 배치 실행 이미지 (Boot 2.7 / Java 8: project.runtime_image = eclipse-temurin:8-jre).
# jar 는 run-batch-job 이 compose build 직전에 `mvn -q -DskipTests package` 로 만든다 (spring-boot-maven-plugin repackage → fat jar).
COPY target/settle-batch-boot2-1.0.0-SNAPSHOT.jar /app/app.jar
ENTRYPOINT ["java", "-jar", "/app/app.jar"]
