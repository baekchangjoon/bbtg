-- Teardown SQL for POST /order/create
DELETE FROM ORDERS WHERE ORDER_ID = '${ORDER_ID}';
