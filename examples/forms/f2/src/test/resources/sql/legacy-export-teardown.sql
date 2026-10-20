DELETE FROM legacy_export WHERE batch_key = ${BATCH_KEY};
DELETE FROM legacy_source WHERE batch_key = ${BATCH_KEY};
