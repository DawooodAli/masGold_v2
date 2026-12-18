-- Returned Exchange / Return weight is available Scrap at once (owner 2026-12-18): the manager's decision on the returned piece (return it to stock, which takes the weight out again, or keep it in Scrap)
-- no longer reserves the weight. vw_old_gold_available keeps its columns, but held_grams is 0 and available_grams = physical_grams. The old_gold_holds rows stay as the record of the manager's decision.
-- Prepared; NOT applied to any database by the task that wrote it. Re-run safe. No row is changed.
SET @masgold_sql = IF(EXISTS(SELECT 1 FROM schema_migrations WHERE version=115),
 'DO 0', 'SELECT * FROM MIGRATION_116_REFUSED_missing_115');
PREPARE masgold_stmt FROM @masgold_sql; EXECUTE masgold_stmt; DEALLOCATE PREPARE masgold_stmt;

CREATE OR REPLACE VIEW vw_old_gold_available AS
SELECT b.karat_id, b.karat_value, b.karat_name, b.balance_grams AS physical_grams,
       CAST(0 AS DECIMAL(14,3)) AS held_grams,
       CAST(b.balance_grams AS DECIMAL(14,3)) AS available_grams
FROM vw_old_gold_balances b;

INSERT INTO schema_migrations(version,name) VALUES (116,'Scrap: returned Exchange / Return weight is available at once (vw_old_gold_available reserves nothing)')
 ON DUPLICATE KEY UPDATE name=VALUES(name);
