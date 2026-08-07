package com.example.product.service;

import com.example.product.entity.Product;
import com.example.product.repository.ProductRepository;
import org.springframework.stereotype.Service;

@Service
public class ProductService {

    private final ProductRepository productRepository;

    public ProductService(ProductRepository productRepository) {
        this.productRepository = productRepository;
    }

    public Product register(Product product) {
        if (product.getProductCode() == null || product.getProductCode().isEmpty()) {
            throw new IllegalArgumentException("4010");
        }

        var existing = productRepository.findByProductCode(product.getProductCode());
        if (existing != null) {
            throw new RuntimeException("4011");
        }

        return productRepository.save(product);
    }

    public Product findById(Long id) {
        if (id == null) {
            throw new IllegalArgumentException("4020");
        }
        return productRepository.findById(id).orElse(null);
    }
}
