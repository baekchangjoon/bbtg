FROM eclipse-temurin:8-jre
# bbtg generate-scheduled-tests Pre-Step — 스케줄 실행 이미지 (Boot 2.7 / Java 8: project.runtime_image = eclipse-temurin:8-jre, 1차와 같은 fat jar 전제).
# jar 는 run-scheduled-job 이 compose build 직전에 `mvn -q -DskipTests package` 로 만든다 (spring-boot-maven-plugin repackage → fat jar).
COPY target/settle-scheduled-boot2-1.0.0-SNAPSHOT.jar /app/app.jar
ENTRYPOINT ["java", "-jar", "/app/app.jar"]
