# order-api 테스트 서버 이미지 (bbtg 예제)
# 전제: 호스트에서 `mvn -DskipTests package` 로 실행 가능한 fat JAR(target/order-api-1.0.0-SNAPSHOT.jar)이 빌드되어 있어야 한다.
#       (pom.xml 에 spring-boot-maven-plugin 이 있으므로 package 만으로 repackage 된다)
FROM eclipse-temurin:17-jre

WORKDIR /app

# 실행 JAR
COPY target/order-api-1.0.0-SNAPSHOT.jar /app/app.jar

# OpenTelemetry Java Agent (병렬 테스트 WireMock stub 격리용 baggage 전파)
COPY target/otel-agent/opentelemetry-javaagent.jar /app/opentelemetry-javaagent.jar

# JaCoCo agent / exec 출력 마운트 지점
RUN mkdir -p /jacoco /jacoco-output

EXPOSE 8080

ENTRYPOINT ["java", "-jar", "/app/app.jar"]
