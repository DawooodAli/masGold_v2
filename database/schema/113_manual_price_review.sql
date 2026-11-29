-- Manual gold price review (owner 2026-11-29): an invoice finalized with a MANUALLY entered gold price sends the manager a review that shows the difference from the AUTOMATIC price.
-- Prepared; NOT applied to any database by the task that wrote it.
--   gold_price_reference_quotes        the automatic provider's quotes (GoldTimo) recorded as a REFERENCE while the engine is in MANUAL mode (the refresh worker keeps fetching but never activates them).
--                                      Never active, never an invoice price, never edited except `last_seen_at` (the last time the worker fetched exactly this quote). A new row is written only when the
--                                      provider returned a newer timestamp; the manager review compares the manual price with the newest row of the same karat that was seen recently.
--   management_reviews.review_type     the CHECK list gains 'MANUAL_PRICE' (the review the manager sees, closed with the same "reviewed" action as the other simple reviews).
-- Re-run safe. No existing row is touched.
SET @masgold_sql = IF(EXISTS(SELECT 1 FROM schema_migrations WHERE version=112),
 'DO 0', 'SELECT * FROM MIGRATION_113_REFUSED_missing_112');
PREPARE masgold_stmt FROM @masgold_sql; EXECUTE masgold_stmt; DEALLOCATE PREPARE masgold_stmt;

CREATE TABLE IF NOT EXISTS gold_price_reference_quotes (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    source_id SMALLINT UNSIGNED NOT NULL,
    karat_id TINYINT UNSIGNED NOT NULL,
    shop_buy_price_per_gram DECIMAL(14,4) DEFAULT NULL,
    shop_sell_price_per_gram DECIMAL(14,4) DEFAULT NULL,
    provider_timestamp DATETIME NOT NULL,
    fetched_at DATETIME NOT NULL,
    last_seen_at DATETIME NOT NULL,
    PRIMARY KEY (id),
    UNIQUE KEY uq_gold_reference_quote (source_id, karat_id, provider_timestamp),
    KEY idx_gold_reference_recent (karat_id, last_seen_at),
    CONSTRAINT fk_gold_reference_source FOREIGN KEY (source_id) REFERENCES gold_price_sources(id),
    CONSTRAINT fk_gold_reference_karat FOREIGN KEY (karat_id) REFERENCES karats(id),
    CONSTRAINT chk_gold_reference_prices CHECK (
        (shop_buy_price_per_gram IS NULL OR shop_buy_price_per_gram > 0)
        AND (shop_sell_price_per_gram IS NULL OR shop_sell_price_per_gram > 0)
    )
) ENGINE=InnoDB
  DEFAULT CHARSET=utf8mb4
  COLLATE=utf8mb4_unicode_ci;

SET @masgold_sql := IF(
    EXISTS (SELECT 1 FROM information_schema.TABLE_CONSTRAINTS tc
              JOIN information_schema.CHECK_CONSTRAINTS cc
                ON cc.CONSTRAINT_SCHEMA = tc.CONSTRAINT_SCHEMA AND cc.CONSTRAINT_NAME = tc.CONSTRAINT_NAME
             WHERE tc.CONSTRAINT_SCHEMA = DATABASE() AND tc.TABLE_NAME = 'management_reviews'
               AND tc.CONSTRAINT_NAME = 'chk_management_review_type'
               AND cc.CHECK_CLAUSE NOT LIKE '%MANUAL_PRICE%'),
    "ALTER TABLE management_reviews DROP CHECK chk_management_review_type",
    'DO 0');
PREPARE masgold_stmt FROM @masgold_sql; EXECUTE masgold_stmt; DEALLOCATE PREPARE masgold_stmt;

SET @masgold_sql := IF(
    NOT EXISTS (SELECT 1 FROM information_schema.TABLE_CONSTRAINTS
                 WHERE CONSTRAINT_SCHEMA = DATABASE() AND TABLE_NAME = 'management_reviews'
                   AND CONSTRAINT_NAME = 'chk_management_review_type'),
    "ALTER TABLE management_reviews ADD CONSTRAINT chk_management_review_type CHECK (
        review_type IN ('MAKING_PRICE', 'CASH_SETTLEMENT', 'OLD_GOLD_DISCOUNT', 'RETURNED_ITEM_INSPECTION',
                        'RETURN_APPROVAL', 'MANUAL_PRICE')
    )",
    'DO 0');
PREPARE masgold_stmt FROM @masgold_sql; EXECUTE masgold_stmt; DEALLOCATE PREPARE masgold_stmt;

INSERT INTO schema_migrations(version,name) VALUES (113,'Manual gold price review: reference quotes recorded in MANUAL mode and the MANUAL_PRICE management review')
 ON DUPLICATE KEY UPDATE name=VALUES(name);
