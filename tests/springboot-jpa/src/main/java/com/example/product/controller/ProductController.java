package com.example.product.controller;

import com.example.product.entity.Product;
import com.example.product.external.InventoryClient;
import com.example.product.service.ProductService;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.util.HashMap;
import java.util.Map;

@RestController
@RequestMapping("/product")
public class ProductController {

    private final ProductService productService;
    private final InventoryClient inventoryClient;

    public ProductController(ProductService productService, InventoryClient inventoryClient) {
        this.productService = productService;
        this.inventoryClient = inventoryClient;
    }

    @PostMapping("/register")
    public ResponseEntity<Map<String, Object>> registerProduct(@RequestBody Product product) {
        Map<String, Object> result = new HashMap<>();

        var saved = productService.register(product);

        var stock = inventoryClient.checkStock(saved.getProductCode());
        if (stock == null || stock.getQuantity() <= 0) {
            result.put("Result", "fail");
            result.put("ResultCode", "4001");
            return ResponseEntity.ok(result);
        }

        result.put("Result", "success");
        result.put("ResultCode", "0000");
        result.put("ProductId", saved.getId());
        return ResponseEntity.ok(result);
    }

    @GetMapping("/{id}")
    public ResponseEntity<Map<String, Object>> getProduct(@PathVariable Long id) {
        Map<String, Object> result = new HashMap<>();

        var product = productService.findById(id);
        if (product == null) {
            result.put("Result", "fail");
            result.put("ResultCode", "4002");
            return ResponseEntity.ok(result);
        }

        result.put("Result", "success");
        result.put("ProductCode", product.getProductCode());
        result.put("ProductName", product.getProductName());
        result.put("Price", product.getPrice());
        return ResponseEntity.ok(result);
    }
}
