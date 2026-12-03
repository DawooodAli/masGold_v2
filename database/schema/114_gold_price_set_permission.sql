-- Shop price entry (owner 2026-12-03): the employee types the 21K shop buy and sell price in the sidebar card; every change goes to the manager as a review.
-- Prepared; NOT applied to any database by the task that wrote it.
--   permissions / role_permissions     GOLD_PRICE_SET, granted by role CODE to OWNER, MANAGER, CASHIER and SALESPERSON (the service rechecks it inside the transaction; SETTINGS_MANAGE keeps the manager's dialog).
--   management_reviews.review_type     the CHECK list gains 'PRICE_CHANGE' (the review of every price change; closed with the same "reviewed" action as the other simple reviews).
-- Re-run safe. No price, quote, activation or review row is touched.
SET @masgold_sql = IF(EXISTS(SELECT 1 FROM schema_migrations WHERE version=113),
 'DO 0', 'SELECT * FROM MIGRATION_114_REFUSED_missing_113');
PREPARE masgold_stmt FROM @masgold_sql; EXECUTE masgold_stmt; DEALLOCATE PREPARE masgold_stmt;

INSERT INTO permissions (
    code,
    name,
    description
)
VALUES
    (
        'GOLD_PRICE_SET',
        'Set Shop Gold Price',
        'Enter the 21K shop buy and sell price from the sidebar (every change is reviewed by the manager)'
    )
ON DUPLICATE KEY UPDATE
    name = VALUES(name),
    description = VALUES(description);

INSERT INTO role_permissions (
    role_id,
    permission_id
)
SELECT
    r.id,
    p.id
FROM roles r
JOIN permissions p
    ON p.code IN ('GOLD_PRICE_SET')
WHERE NOT EXISTS (SELECT 1 FROM role_permissions rp
                   WHERE rp.role_id = r.id AND rp.permission_id = p.id)
  AND r.code IN ('OWNER', 'MANAGER', 'CASHIER', 'SALESPERSON');

SET @masgold_sql := IF(
    EXISTS (SELECT 1 FROM information_schema.TABLE_CONSTRAINTS tc
              JOIN information_schema.CHECK_CONSTRAINTS cc
                ON cc.CONSTRAINT_SCHEMA = tc.CONSTRAINT_SCHEMA AND cc.CONSTRAINT_NAME = tc.CONSTRAINT_NAME
             WHERE tc.CONSTRAINT_SCHEMA = DATABASE() AND tc.TABLE_NAME = 'management_reviews'
               AND tc.CONSTRAINT_NAME = 'chk_management_review_type'
               AND cc.CHECK_CLAUSE NOT LIKE '%PRICE_CHANGE%'),
    "ALTER TABLE management_reviews DROP CHECK chk_management_review_type",
    'DO 0');
PREPARE masgold_stmt FROM @masgold_sql; EXECUTE masgold_stmt; DEALLOCATE PREPARE masgold_stmt;

SET @masgold_sql := IF(
    NOT EXISTS (SELECT 1 FROM information_schema.TABLE_CONSTRAINTS
                 WHERE CONSTRAINT_SCHEMA = DATABASE() AND TABLE_NAME = 'management_reviews'
                   AND CONSTRAINT_NAME = 'chk_management_review_type'),
    "ALTER TABLE management_reviews ADD CONSTRAINT chk_management_review_type CHECK (
        review_type IN ('MAKING_PRICE', 'CASH_SETTLEMENT', 'OLD_GOLD_DISCOUNT', 'RETURNED_ITEM_INSPECTION',
                        'RETURN_APPROVAL', 'MANUAL_PRICE', 'PRICE_CHANGE')
    )",
    'DO 0');
PREPARE masgold_stmt FROM @masgold_sql; EXECUTE masgold_stmt; DEALLOCATE PREPARE masgold_stmt;

INSERT INTO schema_migrations(version,name) VALUES (114,'Shop price entry: GOLD_PRICE_SET permission for the four operational roles and the PRICE_CHANGE management review')
 ON DUPLICATE KEY UPDATE name=VALUES(name);
