-- Teardown SQL for settlementJob
DELETE FROM SETTLEMENT WHERE partner_id = '${PARTNER_ID}';
DELETE FROM ORDERS WHERE partner_id = '${PARTNER_ID}';
