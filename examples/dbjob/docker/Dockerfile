# bbtg generate-dbjob-tests Pre-Step - DB 저장 잡 SUT 이미지 (1·2·3a차와 같은 fat jar 전제).
# jar 는 run-dbjob-tests 가 compose build 직전에 `mvn -q -DskipTests package` 로 만든다 (spring-boot-maven-plugin repackage → fat jar).
FROM eclipse-temurin:17-jre
COPY target/dbjob-app-1.0.0-SNAPSHOT.jar /app/app.jar
ENTRYPOINT ["java", "-jar", "/app/app.jar"]
