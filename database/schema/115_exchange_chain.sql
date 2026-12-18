-- Exchange chaining (owner 2026-12-18): a replacement piece taken in an Exchange can itself be exchanged again, at most 3 exchanges per original piece (original -> EX1 -> EX2 -> EX3).
-- Prepared; NOT applied to any database by the task that wrote it.
--   invoice_lifecycle_lines.source_lifecycle_line_id        a RETURNED line that surrenders an earlier exchange's REPLACEMENT piece points at that REPLACEMENT line (instead of an invoice line).
--   invoice_lifecycle_lines.exchange_depth                  RETURNED: depth of the surrendered piece (0 = an invoice line, 1..2 = a chain piece); REPLACEMENT: 1 + the deepest surrendered piece (1..3).
--   invoice_lifecycle_lines.active_source_lifecycle_line_id one-use key over ACTIVE (not reversed) chain sources, like uq_lifecycle_active_source_line of 023.
--   chk_lifecycle_line_source / chk_lifecycle_line_depth    a RETURNED line has exactly one source (invoice line or earlier replacement line); a REPLACEMENT line has none; depth never exceeds 3.
-- Existing REPLACEMENT rows are first-generation pieces (depth 1); existing RETURNED rows keep depth 0. No other row, ledger, stock or price is touched. Re-run safe.
SET @masgold_sql = IF(EXISTS(SELECT 1 FROM schema_migrations WHERE version=114),
 'DO 0', 'SELECT * FROM MIGRATION_115_REFUSED_missing_114');
PREPARE masgold_stmt FROM @masgold_sql; EXECUTE masgold_stmt; DEALLOCATE PREPARE masgold_stmt;

SET @masgold_sql := IF(
    NOT EXISTS (SELECT 1 FROM information_schema.COLUMNS
                 WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'invoice_lifecycle_lines'
                   AND COLUMN_NAME = 'source_lifecycle_line_id'),
    "ALTER TABLE invoice_lifecycle_lines ADD COLUMN source_lifecycle_line_id BIGINT UNSIGNED NULL AFTER source_invoice_line_id",
    'DO 0');
PREPARE masgold_stmt FROM @masgold_sql; EXECUTE masgold_stmt; DEALLOCATE PREPARE masgold_stmt;

SET @masgold_sql := IF(
    NOT EXISTS (SELECT 1 FROM information_schema.COLUMNS
                 WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'invoice_lifecycle_lines'
                   AND COLUMN_NAME = 'exchange_depth'),
    "ALTER TABLE invoice_lifecycle_lines ADD COLUMN exchange_depth TINYINT UNSIGNED NOT NULL DEFAULT 0 AFTER source_lifecycle_line_id",
    'DO 0');
PREPARE masgold_stmt FROM @masgold_sql; EXECUTE masgold_stmt; DEALLOCATE PREPARE masgold_stmt;

-- Every replacement recorded before chaining existed is a first-generation piece.
UPDATE invoice_lifecycle_lines SET exchange_depth = 1 WHERE line_role = 'REPLACEMENT' AND exchange_depth = 0;

SET @masgold_sql := IF(
    NOT EXISTS (SELECT 1 FROM information_schema.TABLE_CONSTRAINTS
                 WHERE CONSTRAINT_SCHEMA = DATABASE() AND TABLE_NAME = 'invoice_lifecycle_lines'
                   AND CONSTRAINT_NAME = 'fk_lifecycle_line_source_lifecycle'),
    "ALTER TABLE invoice_lifecycle_lines ADD CONSTRAINT fk_lifecycle_line_source_lifecycle
        FOREIGN KEY (source_lifecycle_line_id) REFERENCES invoice_lifecycle_lines(id)",
    'DO 0');
PREPARE masgold_stmt FROM @masgold_sql; EXECUTE masgold_stmt; DEALLOCATE PREPARE masgold_stmt;

SET @masgold_sql := IF(
    NOT EXISTS (SELECT 1 FROM information_schema.COLUMNS
                 WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'invoice_lifecycle_lines'
                   AND COLUMN_NAME = 'active_source_lifecycle_line_id'),
    "ALTER TABLE invoice_lifecycle_lines ADD COLUMN active_source_lifecycle_line_id BIGINT UNSIGNED
        GENERATED ALWAYS AS (CASE WHEN reversed_by_correction_id IS NULL THEN source_lifecycle_line_id ELSE NULL END) STORED",
    'DO 0');
PREPARE masgold_stmt FROM @masgold_sql; EXECUTE masgold_stmt; DEALLOCATE PREPARE masgold_stmt;

SET @masgold_sql := IF(
    NOT EXISTS (SELECT 1 FROM information_schema.STATISTICS
                 WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'invoice_lifecycle_lines'
                   AND INDEX_NAME = 'uq_lifecycle_active_source_lifecycle_line'),
    "ALTER TABLE invoice_lifecycle_lines ADD UNIQUE KEY uq_lifecycle_active_source_lifecycle_line (active_source_lifecycle_line_id)",
    'DO 0');
PREPARE masgold_stmt FROM @masgold_sql; EXECUTE masgold_stmt; DEALLOCATE PREPARE masgold_stmt;

-- The 019 source rule ("RETURNED <=> an invoice line") is replaced: a RETURNED line has exactly one source.
SET @masgold_sql := IF(
    EXISTS (SELECT 1 FROM information_schema.TABLE_CONSTRAINTS tc
              JOIN information_schema.CHECK_CONSTRAINTS cc
                ON cc.CONSTRAINT_SCHEMA = tc.CONSTRAINT_SCHEMA AND cc.CONSTRAINT_NAME = tc.CONSTRAINT_NAME
             WHERE tc.CONSTRAINT_SCHEMA = DATABASE() AND tc.TABLE_NAME = 'invoice_lifecycle_lines'
               AND tc.CONSTRAINT_NAME = 'chk_lifecycle_line_source'
               AND cc.CHECK_CLAUSE NOT LIKE '%source_lifecycle_line_id%'),
    "ALTER TABLE invoice_lifecycle_lines DROP CHECK chk_lifecycle_line_source",
    'DO 0');
PREPARE masgold_stmt FROM @masgold_sql; EXECUTE masgold_stmt; DEALLOCATE PREPARE masgold_stmt;

SET @masgold_sql := IF(
    NOT EXISTS (SELECT 1 FROM information_schema.TABLE_CONSTRAINTS
                 WHERE CONSTRAINT_SCHEMA = DATABASE() AND TABLE_NAME = 'invoice_lifecycle_lines'
                   AND CONSTRAINT_NAME = 'chk_lifecycle_line_source'),
    "ALTER TABLE invoice_lifecycle_lines ADD CONSTRAINT chk_lifecycle_line_source CHECK (
        (line_role = 'RETURNED'
         AND (source_invoice_line_id IS NULL) <> (source_lifecycle_line_id IS NULL))
        OR (line_role = 'REPLACEMENT'
            AND source_invoice_line_id IS NULL AND source_lifecycle_line_id IS NULL)
    )",
    'DO 0');
PREPARE masgold_stmt FROM @masgold_sql; EXECUTE masgold_stmt; DEALLOCATE PREPARE masgold_stmt;

SET @masgold_sql := IF(
    NOT EXISTS (SELECT 1 FROM information_schema.TABLE_CONSTRAINTS
                 WHERE CONSTRAINT_SCHEMA = DATABASE() AND TABLE_NAME = 'invoice_lifecycle_lines'
                   AND CONSTRAINT_NAME = 'chk_lifecycle_line_depth'),
    "ALTER TABLE invoice_lifecycle_lines ADD CONSTRAINT chk_lifecycle_line_depth CHECK (
        (line_role = 'RETURNED'
         AND exchange_depth <= 2
         AND ((source_lifecycle_line_id IS NULL) = (exchange_depth = 0)))
        OR (line_role = 'REPLACEMENT' AND exchange_depth BETWEEN 1 AND 3)
    )",
    'DO 0');
PREPARE masgold_stmt FROM @masgold_sql; EXECUTE masgold_stmt; DEALLOCATE PREPARE masgold_stmt;

INSERT INTO schema_migrations(version,name) VALUES (115,'Exchange chaining: a replacement piece can be exchanged again, at most 3 exchanges per original piece (source_lifecycle_line_id, exchange_depth)')
 ON DUPLICATE KEY UPDATE name=VALUES(name);
