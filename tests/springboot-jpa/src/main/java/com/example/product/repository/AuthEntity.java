package com.example.product.repository;

import jakarta.persistence.*;

@Entity
@Table(name = "API_CLIENT")
public class AuthEntity {

    @Id
    @Column(name = "CLIENT_ID")
    private Long clientId;

    @Column(name = "API_KEY", nullable = false, length = 50)
    private String apiKey;

    @Column(name = "CLIENT_NAME", length = 100)
    private String clientName;

    @Column(name = "STATUS", length = 10)
    private String status;

    @Column(name = "USE_YN", length = 1)
    private String useYn;

    public Long getClientId() { return clientId; }
    public String getApiKey() { return apiKey; }
    public String getClientName() { return clientName; }
    public String getStatus() { return status; }
    public String getUseYn() { return useYn; }
}
