# bbtg generate-scheduled-tests Pre-Step — 상주 루프(F6a) 실행 이미지 (2차와 같은 fat jar 전제).
# jar 는 run-scheduled-job 이 compose build 직전에 `mvn -q -DskipTests package` 로 만든다 (spring-boot-maven-plugin repackage → fat jar).
FROM eclipse-temurin:17-jre
COPY target/*.jar /app/app.jar
ENTRYPOINT ["java", "-jar", "/app/app.jar"]
