package com.example.order.blackbox;

import com.example.order.service.OrderService;
import io.restassured.RestAssured;
import org.junit.jupiter.api.*;
import org.mockito.Mock;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;

@SpringBootTest
class BadBlackBoxTest {

    @Autowired
    private OrderService orderService;

    @Mock
    private Object mockObj;

    @Test
    void happyPath_bad_test() {
        RestAssured.given()
            .baseUri("http://localhost:8080")
        .when()
            .get("/order/detail")
        .then()
            .statusCode(200);
    }
}
