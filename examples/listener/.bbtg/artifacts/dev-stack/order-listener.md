# Dev Stack: order-listener
> Generated: 2026-10-18T03:56:49Z

## Project Info
- Build System: maven
- Java Version: 17

## Framework
- Core: spring-boot
- Boot Version: 3.2.5
- Cloud Version: unknown
- WebFlux: False

## Database
- ORM: [{"name": "mybatis"}]
- RDBMS: mysql-connector-j v8.0.33 (driver: com.mysql.cj.jdbc.Driver, source: pom.xml)

## Communication
- Sync: []
- Async: [{"tool": "spring-kafka", "topics_detected": []}, {"tool": "rabbitmq"}]

## Security
- Framework: None
- Auth Type: unknown

## Test Environment Compatibility
- JUnit: 5.10.2
- RestAssured: 5.4.0
- WireMock: wiremock-standalone 3.5.4
- Surefire: 3.2.5

## Test Environment
- Server Type: spring-boot
- Start Command: mvn spring-boot:run
- Server URL: http://localhost:8080
- Context Path: N/A
- Docker Compose: docker/docker-compose.yml
- Docker Services: db, wiremock, kafka, rabbitmq, listener, listener-isolated, scheduled, scheduled-inject
- DB URL: jdbc:mysql://localhost:13307/orderdb?connectionTimeZone=UTC
- DB Username: order_user
- DB Password: order_pass
- DB Driver Class: N/A
- WireMock Ports: N/A
