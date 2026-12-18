-- Rollback of 116 (returned weight available at once). Refuses when a later migration exists. Restores the 032 view (available = physical - HELD holds). No row is changed.
SET @masgold_sql = IF(EXISTS(SELECT 1 FROM schema_migrations WHERE version > 116),
 'SELECT * FROM ROLLBACK_116_REFUSED_later_migration_exists', 'DO 0');
PREPARE masgold_stmt FROM @masgold_sql; EXECUTE masgold_stmt; DEALLOCATE PREPARE masgold_stmt;

CREATE OR REPLACE VIEW vw_old_gold_available AS
SELECT b.karat_id, b.karat_value, b.karat_name, b.balance_grams AS physical_grams,
       CAST(COALESCE(h.held_grams, 0) AS DECIMAL(14,3)) AS held_grams,
       CAST(b.balance_grams - COALESCE(h.held_grams, 0) AS DECIMAL(14,3)) AS available_grams
FROM vw_old_gold_balances b
LEFT JOIN (SELECT karat_id, SUM(weight_grams) AS held_grams FROM old_gold_holds
           WHERE hold_status = 'HELD' GROUP BY karat_id) h ON h.karat_id = b.karat_id;

DELETE FROM schema_migrations WHERE version = 116;
