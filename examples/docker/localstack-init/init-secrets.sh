#!/bin/bash
# LocalStack: AWS Secrets Manager 초기화
awslocal secretsmanager create-secret \
  --name /secrets/sample_app \
  --secret-string '{
    "spring.datasource.demo.username": "demo",
    "spring.datasource.demo.password": "test1234"
  }' \
  --region ap-northeast-2
