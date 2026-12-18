-- Rollback of 115 (exchange chaining). Refuses when a later migration exists or when any chained exchange was recorded (a RETURNED line that surrenders an earlier replacement piece):
-- that history is never deleted silently. Otherwise it restores the 019 source rule and drops the chain columns.
SET @masgold_sql = IF(EXISTS(SELECT 1 FROM schema_migrations WHERE version > 115),
 'SELECT * FROM ROLLBACK_115_REFUSED_later_migration_exists', 'DO 0');
PREPARE masgold_stmt FROM @masgold_sql; EXECUTE masgold_stmt; DEALLOCATE PREPARE masgold_stmt;
SET @masgold_chained = 0;
SET @masgold_sql = IF(
 EXISTS (SELECT 1 FROM information_schema.COLUMNS
          WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'invoice_lifecycle_lines' AND COLUMN_NAME = 'source_lifecycle_line_id'),
 'SELECT COUNT(*) INTO @masgold_chained FROM invoice_lifecycle_lines WHERE source_lifecycle_line_id IS NOT NULL', 'DO 0');
PREPARE masgold_stmt FROM @masgold_sql; EXECUTE masgold_stmt; DEALLOCATE PREPARE masgold_stmt;
SET @masgold_sql = IF(@masgold_chained > 0,
 'SELECT * FROM ROLLBACK_115_REFUSED_chained_exchanges_exist', 'DO 0');
PREPARE masgold_stmt FROM @masgold_sql; EXECUTE masgold_stmt; DEALLOCATE PREPARE masgold_stmt;

SET @masgold_sql := IF(
    EXISTS (SELECT 1 FROM information_schema.TABLE_CONSTRAINTS
             WHERE CONSTRAINT_SCHEMA = DATABASE() AND TABLE_NAME = 'invoice_lifecycle_lines'
               AND CONSTRAINT_NAME = 'chk_lifecycle_line_depth'),
    "ALTER TABLE invoice_lifecycle_lines DROP CHECK chk_lifecycle_line_depth",
    'DO 0');
PREPARE masgold_stmt FROM @masgold_sql; EXECUTE masgold_stmt; DEALLOCATE PREPARE masgold_stmt;

SET @masgold_sql := IF(
    EXISTS (SELECT 1 FROM information_schema.TABLE_CONSTRAINTS tc
              JOIN information_schema.CHECK_CONSTRAINTS cc
                ON cc.CONSTRAINT_SCHEMA = tc.CONSTRAINT_SCHEMA AND cc.CONSTRAINT_NAME = tc.CONSTRAINT_NAME
             WHERE tc.CONSTRAINT_SCHEMA = DATABASE() AND tc.TABLE_NAME = 'invoice_lifecycle_lines'
               AND tc.CONSTRAINT_NAME = 'chk_lifecycle_line_source'
               AND cc.CHECK_CLAUSE LIKE '%source_lifecycle_line_id%'),
    "ALTER TABLE invoice_lifecycle_lines DROP CHECK chk_lifecycle_line_source",
    'DO 0');
PREPARE masgold_stmt FROM @masgold_sql; EXECUTE masgold_stmt; DEALLOCATE PREPARE masgold_stmt;

SET @masgold_sql := IF(
    NOT EXISTS (SELECT 1 FROM information_schema.TABLE_CONSTRAINTS
                 WHERE CONSTRAINT_SCHEMA = DATABASE() AND TABLE_NAME = 'invoice_lifecycle_lines'
                   AND CONSTRAINT_NAME = 'chk_lifecycle_line_source'),
    "ALTER TABLE invoice_lifecycle_lines ADD CONSTRAINT chk_lifecycle_line_source CHECK (
        (line_role = 'RETURNED') = (source_invoice_line_id IS NOT NULL)
    )",
    'DO 0');
PREPARE masgold_stmt FROM @masgold_sql; EXECUTE masgold_stmt; DEALLOCATE PREPARE masgold_stmt;

SET @masgold_sql := IF(
    EXISTS (SELECT 1 FROM information_schema.STATISTICS
             WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'invoice_lifecycle_lines'
               AND INDEX_NAME = 'uq_lifecycle_active_source_lifecycle_line'),
    "ALTER TABLE invoice_lifecycle_lines DROP INDEX uq_lifecycle_active_source_lifecycle_line",
    'DO 0');
PREPARE masgold_stmt FROM @masgold_sql; EXECUTE masgold_stmt; DEALLOCATE PREPARE masgold_stmt;

SET @masgold_sql := IF(
    EXISTS (SELECT 1 FROM information_schema.COLUMNS
             WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'invoice_lifecycle_lines'
               AND COLUMN_NAME = 'active_source_lifecycle_line_id'),
    "ALTER TABLE invoice_lifecycle_lines DROP COLUMN active_source_lifecycle_line_id",
    'DO 0');
PREPARE masgold_stmt FROM @masgold_sql; EXECUTE masgold_stmt; DEALLOCATE PREPARE masgold_stmt;

SET @masgold_sql := IF(
    EXISTS (SELECT 1 FROM information_schema.TABLE_CONSTRAINTS
             WHERE CONSTRAINT_SCHEMA = DATABASE() AND TABLE_NAME = 'invoice_lifecycle_lines'
               AND CONSTRAINT_NAME = 'fk_lifecycle_line_source_lifecycle'),
    "ALTER TABLE invoice_lifecycle_lines DROP FOREIGN KEY fk_lifecycle_line_source_lifecycle",
    'DO 0');
PREPARE masgold_stmt FROM @masgold_sql; EXECUTE masgold_stmt; DEALLOCATE PREPARE masgold_stmt;

SET @masgold_sql := IF(
    EXISTS (SELECT 1 FROM information_schema.COLUMNS
             WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'invoice_lifecycle_lines'
               AND COLUMN_NAME = 'source_lifecycle_line_id'),
    "ALTER TABLE invoice_lifecycle_lines DROP COLUMN source_lifecycle_line_id",
    'DO 0');
PREPARE masgold_stmt FROM @masgold_sql; EXECUTE masgold_stmt; DEALLOCATE PREPARE masgold_stmt;

SET @masgold_sql := IF(
    EXISTS (SELECT 1 FROM information_schema.COLUMNS
             WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'invoice_lifecycle_lines'
               AND COLUMN_NAME = 'exchange_depth'),
    "ALTER TABLE invoice_lifecycle_lines DROP COLUMN exchange_depth",
    'DO 0');
PREPARE masgold_stmt FROM @masgold_sql; EXECUTE masgold_stmt; DEALLOCATE PREPARE masgold_stmt;

DELETE FROM schema_migrations WHERE version = 115;
