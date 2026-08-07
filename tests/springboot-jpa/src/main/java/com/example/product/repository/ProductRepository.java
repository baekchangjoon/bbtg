package com.example.product.repository;

import com.example.product.entity.Product;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

public interface ProductRepository extends JpaRepository<Product, Long> {

    Product findByProductCode(String productCode);

    @Query("SELECT p FROM Product p WHERE p.status = :status AND p.price >= :minPrice")
    java.util.List<Product> findActiveByMinPrice(@Param("status") String status,
                                                  @Param("minPrice") int minPrice);
}
