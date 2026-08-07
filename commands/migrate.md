---
description: 기존 Black-Box 테스트를 다른 브랜치 변경사항에 맞게 마이그레이션
argument-hint: <대상 브랜치 또는 마이그레이션 설명>
---

`test-migration` 스킬(bbtg 플러그인)을 사용하여 기존 블랙박스 테스트를 마이그레이션하라.

대상: $ARGUMENTS

Git diff 기반으로 변경점을 5개 카테고리(컨트롤러, 외부 연동, 설정, 서비스/매퍼, 빌드/인프라)로 분류하여 체계적으로 처리하라.
