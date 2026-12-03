-- Rollback of 114 (shop price entry). Refuses when a later migration exists or when any PRICE_CHANGE review exists (a review is history, never deleted silently). Otherwise it restores the review type
-- list of 113 and removes the GOLD_PRICE_SET permission with its role grants.
SET @masgold_sql = IF(EXISTS(SELECT 1 FROM schema_migrations WHERE version > 114),
 'SELECT * FROM ROLLBACK_114_REFUSED_later_migration_exists', 'DO 0');
PREPARE masgold_stmt FROM @masgold_sql; EXECUTE masgold_stmt; DEALLOCATE PREPARE masgold_stmt;
SET @masgold_sql = IF((SELECT COUNT(*) FROM management_reviews WHERE review_type = 'PRICE_CHANGE') > 0,
 'SELECT * FROM ROLLBACK_114_REFUSED_price_change_reviews_exist', 'DO 0');
PREPARE masgold_stmt FROM @masgold_sql; EXECUTE masgold_stmt; DEALLOCATE PREPARE masgold_stmt;

SET @masgold_sql := IF(
    EXISTS (SELECT 1 FROM information_schema.TABLE_CONSTRAINTS tc
              JOIN information_schema.CHECK_CONSTRAINTS cc
                ON cc.CONSTRAINT_SCHEMA = tc.CONSTRAINT_SCHEMA AND cc.CONSTRAINT_NAME = tc.CONSTRAINT_NAME
             WHERE tc.CONSTRAINT_SCHEMA = DATABASE() AND tc.TABLE_NAME = 'management_reviews'
               AND tc.CONSTRAINT_NAME = 'chk_management_review_type'
               AND cc.CHECK_CLAUSE LIKE '%PRICE_CHANGE%'),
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

DELETE FROM role_permissions WHERE permission_id IN (SELECT id FROM permissions WHERE code = 'GOLD_PRICE_SET');
DELETE FROM permissions WHERE code = 'GOLD_PRICE_SET';

DELETE FROM schema_migrations WHERE version = 114;
