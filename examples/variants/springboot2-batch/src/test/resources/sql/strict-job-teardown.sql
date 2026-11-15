-- strictJob 정리: 이 테스트의 고유 기준일(${AS_OF}) 원장만 지운다. 메타테이블은 지우지 않는다.
DELETE FROM LEDGER WHERE AS_OF = ${AS_OF};
