# Dev Stack: order-api
> Generated: 2026-08-28T10:02:06Z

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
- Async: []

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
- Server URL: http://localhost:8080/OrderApi
- Context Path: /OrderApi
- Docker Compose: docker/docker-compose.yml
- Docker Services: mysql, wiremock, app
- DB URL: jdbc:mysql://localhost:3306/orderdb
- DB Username: order_user
- DB Password: order_pass
- DB Driver Class: com.mysql.cj.jdbc.Driver
- WireMock Ports: N/A
