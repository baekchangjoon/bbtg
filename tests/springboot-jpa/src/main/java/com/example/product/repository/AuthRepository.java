package com.example.product.repository;

import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

public interface AuthRepository extends JpaRepository<AuthEntity, Long> {

    @Query(value = "SELECT * FROM API_CLIENT WHERE API_KEY = :apiKey AND USE_YN = 'Y'", nativeQuery = true)
    AuthEntity findByApiKey(@Param("apiKey") String apiKey);
}
