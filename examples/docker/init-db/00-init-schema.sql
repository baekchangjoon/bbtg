-- encoding: UTF-8
-- BBTG 예제용 합성 스키마
-- 예제 API(POST /user/phone/check)의 인증·조회 경로에 필요한 최소 테이블만 정의한다.

-- 제휴사
CREATE TABLE `PARTNER` (
  `PARTNER_SEQ` bigint(20) NOT NULL AUTO_INCREMENT COMMENT '제휴사 일련번호',
  `PARTNER_NAME` varchar(100) NOT NULL COMMENT '제휴사명',
  `CP_ID` varchar(20) NOT NULL COMMENT '제휴사 ID',
  `PARTNER_DESC` varchar(200) DEFAULT NULL COMMENT '제휴사 설명',
  `ENC_KEY` varchar(32) DEFAULT NULL COMMENT '파라미터 암호화 키 (AES256, 32바이트)',
  `STATUS` char(1) NOT NULL DEFAULT 'P' COMMENT '상태 {P-정상, S-정지, D-해지}',
  `REG_DATE` datetime DEFAULT CURRENT_TIMESTAMP COMMENT '등록일시',
  PRIMARY KEY (`PARTNER_SEQ`),
  UNIQUE KEY `UK_PARTNER_CP_ID` (`CP_ID`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci COMMENT='제휴사';

-- 관리자 계정
CREATE TABLE `ADMIN_ACCOUNT` (
  `ADMIN_ID` varchar(20) NOT NULL COMMENT '관리자 ID',
  `GROUP_SEQ` bigint(20) NOT NULL COMMENT '그룹 일련번호',
  `NAME` varchar(20) NOT NULL COMMENT '이름',
  `PASSWORD` varchar(200) NOT NULL COMMENT '비밀번호',
  `PARTNER_SEQ` bigint(20) DEFAULT NULL COMMENT '제휴사 일련번호',
  `EMAIL` varchar(100) DEFAULT NULL COMMENT '이메일',
  `PHONE` varchar(12) DEFAULT NULL COMMENT '휴대폰 번호',
  `COMPANY_NAME` varchar(100) DEFAULT NULL COMMENT '회사명',
  `IP_ALLOW_TYPE` char(1) DEFAULT 'A' COMMENT 'IP 허용 유형 {A-전체, L-목록}',
  `STATUS` char(1) NOT NULL DEFAULT 'S' COMMENT '상태 {S-사용, D-삭제}',
  PRIMARY KEY (`ADMIN_ID`),
  KEY `IDX_ADMIN_PARTNER` (`PARTNER_SEQ`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci COMMENT='관리자 계정';

-- OPEN API 인증키
CREATE TABLE `API_CREDENTIAL` (
  `API_ID` varchar(20) NOT NULL COMMENT 'API ID',
  `ACCESS_KEY` varchar(64) NOT NULL COMMENT '접근 키',
  `SERVICE_ID` varchar(20) NOT NULL COMMENT '서비스 ID',
  `CP_ID` varchar(20) NOT NULL COMMENT '제휴사 ID',
  `KEY_TYPE` char(1) NOT NULL DEFAULT 'S' COMMENT '키 유형 {S-운영, T-테스트}',
  `USE_YN` char(1) NOT NULL DEFAULT 'Y' COMMENT '사용 여부',
  `SERVICE_LIFE` varchar(10) DEFAULT NULL COMMENT '키 유효기간 (YYYYMMDDHH)',
  PRIMARY KEY (`API_ID`),
  KEY `IDX_CRED_CP_ID` (`CP_ID`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci COMMENT='OPEN API 인증키';

-- 이용 가능 요금제
CREATE TABLE `ALLOWED_PLAN` (
  `PLAN_CODE` varchar(10) NOT NULL COMMENT '요금제 코드',
  `PLAN_KUB` varchar(10) NOT NULL COMMENT '요금제 구분 {LTE, 5G}',
  `PLAN_NAME` varchar(100) NOT NULL COMMENT '요금제명',
  `PLAN_TYPE` char(1) NOT NULL DEFAULT 'N' COMMENT '요금제 유형',
  `USE_YN` char(1) NOT NULL DEFAULT 'Y' COMMENT '사용 여부',
  PRIMARY KEY (`PLAN_CODE`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci COMMENT='이용 가능 요금제';
