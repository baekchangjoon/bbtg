# bbtg generate-listener-tests Pre-Step — 리스너 SUT 이미지 (1·2차와 같은 fat jar 전제).
# jar 는 run-listener-tests 가 compose build 직전에 `mvn -q -DskipTests package` 로 만든다 (spring-boot-maven-plugin repackage → fat jar).
FROM eclipse-temurin:17-jre
COPY target/order-listener-1.0.0-SNAPSHOT.jar /app/app.jar
ENTRYPOINT ["java", "-jar", "/app/app.jar"]
