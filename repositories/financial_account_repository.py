"""Financial Accounts V1 (025): the canonical money ledgers as one operational read model, plus the
persistence of manual financial operations (deposit / withdrawal / internal transfer).

Balances are always SUM(amount_delta) of cash_movements / bank_movements; nothing is cached. The
statement resolves each movement's source in ONE bounded query (window running balance before the
filters and paging, one-to-one joins, never a query per row). Every write runs on the caller's
transaction; nothing here commits, and no original row is ever updated or deleted.
"""
import json
from decimal import Decimal

from mysql.connector import ProgrammingError

from repositories.base_repository import BaseRepository

SOURCE = "FINANCIAL_OPERATION"
LEDGERS = {"CASH": ("cash_movements", "cash_account_id", "cash_movement_types", "cash_accounts"),
           "BANK": ("bank_movements", "bank_account_id", "bank_movement_types", "bank_accounts")}
# Source classification of a ledger row (the statement filter values).
SOURCE_TYPES = ("INVOICE", "EXCHANGE", "RETURN", "CUSTOMER_ACCOUNT_SETTLEMENT", "CUSTOMER_DEPOSIT", "FULL_REVERSAL",
                "SETTLEMENT_CORRECTION", "MANUAL_DEPOSIT", "MANUAL_WITHDRAWAL", "ACCOUNT_TRANSFER",
                "OPENING_BALANCE", "SUPPLIER_MAKING_PAYMENT", "MARKET_TRIP_ENTRY", "UNKNOWN")


def operation_code(operation_type, operation_id):
    """TR + 6 digits for an internal transfer, FO + 6 digits for a manual deposit / withdrawal."""
    return f"{'TR' if operation_type == 'ACCOUNT_TRANSFER' else 'FO'}{int(operation_id):06d}"


def account_key(ledger, account_id):
    return f"{ledger}:{int(account_id)}"


def parse_account_key(key):
    """'CASH:1' / 'BANK:3' → (ledger, int id); None when malformed."""
    ledger, _, number = str(key or "").partition(":")
    if ledger not in LEDGERS or not number.isdigit() or not 0 < int(number) < 65536:
        return None
    return ledger, int(number)


class FinancialAccountRepository(BaseRepository):

    def _execute(self, query, params=()):
        cursor = self.connection.cursor()
        try:
            cursor.execute(query, params)
            return cursor.lastrowid, cursor.rowcount
        finally:
            cursor.close()

    # ------------------------------------------------------------ accounts

    def accounts(self, ledgers=("CASH", "BANK")):
        """The cash and / or bank / wallet accounts the caller may see, with their authoritative balance.

        Only the permitted ledgers are queried at all (active accounts first)."""
        parts = {
            "CASH": """
            SELECT 'CASH' AS ledger, ca.id AS account_id, ca.name, 'CASH' AS account_type, NULL AS bank_name,
                   ca.is_active, COALESCE(SUM(cm.amount_delta), 0) AS balance, COUNT(cm.id) AS movement_count,
                   MAX(cm.occurred_at) AS last_movement_at
            FROM cash_accounts ca LEFT JOIN cash_movements cm ON cm.cash_account_id = ca.id
            GROUP BY ca.id, ca.name, ca.is_active""",
            "BANK": """
            SELECT 'BANK' AS ledger, ba.id AS account_id, ba.name, ba.account_type, ba.bank_name, ba.is_active,
                   COALESCE(SUM(bm.amount_delta), 0) AS balance, COUNT(bm.id) AS movement_count,
                   MAX(bm.occurred_at) AS last_movement_at
            FROM bank_accounts ba LEFT JOIN bank_movements bm ON bm.bank_account_id = ba.id
            GROUP BY ba.id, ba.name, ba.account_type, ba.bank_name, ba.is_active"""}
        selected = [parts[ledger] for ledger in ("CASH", "BANK") if ledger in ledgers]
        if not selected:
            return []
        return self._fetch_all(" UNION ALL ".join(selected)
                               + " ORDER BY is_active DESC, ledger DESC, account_type, name, account_id")

    def account(self, ledger, account_id, lock=False):
        """One account row (locked when writing: serializes every operation on this account)."""
        table = LEDGERS[ledger][3]
        extra = "account_type" if ledger == "BANK" else "'CASH' AS account_type"
        return self._fetch_one(f"SELECT id, name, {extra}, is_active FROM {table} WHERE id = %s"
                               + (" FOR UPDATE" if lock else ""), (int(account_id),))

    def balance(self, ledger, account_id):
        table, column = LEDGERS[ledger][:2]
        return self._fetch_one(f"SELECT COALESCE(SUM(amount_delta), 0) AS balance FROM {table} WHERE {column} = %s",
                               (int(account_id),))["balance"]

    # ------------------------------------------------------------ statement

    def _resolved(self, ledger):
        """WITH-clause of the read model: every movement of one account, its balance after the movement and
        its resolved source. `label_key` is the ONE business classification of a row (the service maps it
        to its Arabic label); it is derived from the posted direction and the stored source, never guessed."""
        table, column, types, _ = LEDGERS[ledger]
        return f"""
            WITH ordered AS (
              SELECT m.id, m.amount_delta, m.occurred_at, m.reference_type, m.reference_id, m.reference_code,
                     m.description, m.notes, m.created_by_user_id, t.code AS movement_code,
                     SUM(m.amount_delta) OVER (ORDER BY m.occurred_at, m.id ROWS UNBOUNDED PRECEDING) AS balance_after
              FROM {table} m JOIN {types} t ON t.id = m.movement_type_id
              WHERE m.{column} = %s
            ), resolved AS (
              SELECT o.*, u.display_name AS actor_name,
                CASE WHEN i.id IS NOT NULL THEN 'INVOICE'
                     WHEN x.id IS NOT NULL THEN 'EXCHANGE'
                     WHEN r.id IS NOT NULL THEN 'RETURN'
                     WHEN cs.id IS NOT NULL THEN 'CUSTOMER_ACCOUNT_SETTLEMENT'
                     WHEN cd.id IS NOT NULL THEN 'CUSTOMER_DEPOSIT'
                     WHEN smp.id IS NOT NULL THEN 'SUPPLIER_MAKING_PAYMENT'
                     WHEN met.id IS NOT NULL THEN 'MARKET_TRIP_ENTRY'
                     WHEN c.id IS NOT NULL THEN c.correction_type
                     WHEN fo.id IS NOT NULL THEN fo.operation_type
                     WHEN o.movement_code = 'OPENING_BALANCE' THEN 'OPENING_BALANCE'
                     ELSE 'UNKNOWN' END AS source_type,
                CASE WHEN i.id IS NOT NULL THEN IF(o.amount_delta > 0,
                         IF(EXISTS (SELECT 1 FROM invoice_lines bl WHERE bl.invoice_id = i.id AND bl.line_type = 'BUY_OLD_GOLD')
                            AND EXISTS (SELECT 1 FROM invoice_lines sl WHERE sl.invoice_id = i.id
                                        AND sl.line_type IN ('SELL_INVENTORY', 'SELL_UNIDENTIFIED', 'SELL_OLD_GOLD', 'SELL_RAFAYEA')),
                            'MIXED', 'SALE'), 'OLD_GOLD_PURCHASE')
                     WHEN x.id IS NOT NULL THEN 'EXCHANGE'
                     WHEN r.id IS NOT NULL THEN 'RETURN'
                     WHEN cs.id IS NOT NULL THEN IF(o.amount_delta > 0, 'CUSTOMER_PAYMENT', 'CUSTOMER_PAYOUT')
                     WHEN cd.id IS NOT NULL THEN IF(o.amount_delta > 0, 'DEPOSIT', 'DEPOSIT_REFUND')
                     WHEN smp.id IS NOT NULL THEN 'SUPPLIER_PAYMENT'
                     WHEN met.id IS NOT NULL THEN IF(o.amount_delta < 0, 'TRIP_CASH_ISSUE', 'TRIP_CASH_RETURN')
                     WHEN c.id IS NOT NULL THEN IF(c.correction_type = 'FULL_REVERSAL', 'REVERSAL', 'CORRECTION')
                     WHEN fo.operation_type = 'ACCOUNT_TRANSFER' THEN IF(o.amount_delta > 0, 'TRANSFER_IN', 'TRANSFER_OUT')
                     WHEN fo.id IS NOT NULL THEN COALESCE(fo.category, fo.operation_type)
                     WHEN o.movement_code = 'OPENING_BALANCE' THEN 'OPENING_BALANCE'
                     ELSE 'OTHER' END AS label_key,
                COALESCE(i.id, x.source_invoice_id, r.source_invoice_id, c.invoice_id) AS invoice_id,
                COALESCE(i.invoice_number, origin.invoice_number) AS invoice_number,
                COALESCE(i.invoice_number,
                  CASE WHEN x.id IS NOT NULL THEN CONCAT('EX', LPAD(x.id, GREATEST(6, CHAR_LENGTH(x.id)), '0'))
                       WHEN r.id IS NOT NULL THEN CONCAT('RT', LPAD(r.id, GREATEST(6, CHAR_LENGTH(r.id)), '0'))
                       WHEN cs.id IS NOT NULL THEN CONCAT('CS', LPAD(cs.id, GREATEST(6, CHAR_LENGTH(cs.id)), '0'))
                       WHEN cd.id IS NOT NULL THEN CONCAT(IF(cd.direction = 'IN', 'DP', 'DR'),
                                                          LPAD(cd.id, GREATEST(6, CHAR_LENGTH(cd.id)), '0'))
                       WHEN smp.id IS NOT NULL THEN CONCAT('SM', LPAD(smp.id, GREATEST(6, CHAR_LENGTH(smp.id)), '0'))
                       WHEN met.id IS NOT NULL THEN CONCAT('MT', LPAD(met.trip_id, GREATEST(6, CHAR_LENGTH(met.trip_id)), '0'), '-', met.entry_no)
                       WHEN c.id IS NOT NULL THEN CONCAT(IF(c.correction_type = 'FULL_REVERSAL', 'RV', 'FC'),
                                                         LPAD(c.id, GREATEST(6, CHAR_LENGTH(c.id)), '0'))
                       WHEN fo.id IS NOT NULL THEN CONCAT(IF(fo.operation_type = 'ACCOUNT_TRANSFER', 'TR', 'FO'),
                                                          LPAD(fo.id, GREATEST(6, CHAR_LENGTH(fo.id)), '0')) END,
                  o.reference_code) AS source_reference,
                c.source_type AS corrected_source_type, c.source_id AS corrected_source_id,
                c.source_reference AS corrected_reference,
                fo.id AS operation_id, fo.reason AS operation_reason, fo.category AS operation_category,
                COALESCE(csc.name, csettle.name, cdc.name, cfo.name, isnap.customer_name_snapshot) AS customer_name,
                COALESCE(csc.id, csettle.id, cdc.id, cfo.id, isnap.customer_id) AS customer_id
              FROM ordered o
              LEFT JOIN users u ON u.id = o.created_by_user_id
              LEFT JOIN invoices i ON o.reference_type = 'INVOICE' AND i.id = o.reference_id
              LEFT JOIN invoice_lifecycle_transactions x ON o.reference_type = 'INVOICE_LIFECYCLE' AND x.id = o.reference_id
              LEFT JOIN invoice_returns r ON o.reference_type = 'INVOICE_RETURN' AND r.id = o.reference_id
              LEFT JOIN customer_account_settlements cs
                ON o.reference_type = 'CUSTOMER_ACCOUNT_SETTLEMENT' AND cs.id = o.reference_id
              LEFT JOIN customer_deposits cd ON o.reference_type = 'CUSTOMER_DEPOSIT' AND cd.id = o.reference_id
              LEFT JOIN customers cdc ON cdc.id = cd.customer_id
              LEFT JOIN supplier_making_payments smp
                ON o.reference_type = 'SUPPLIER_MAKING_PAYMENT' AND smp.id = o.reference_id
              LEFT JOIN market_trip_entries met ON o.reference_type = 'MARKET_TRIP_ENTRY' AND met.id = o.reference_id
              LEFT JOIN transaction_corrections c ON o.reference_type = 'TRANSACTION_CORRECTION' AND c.id = o.reference_id
              LEFT JOIN financial_operations fo ON o.reference_type = '{SOURCE}' AND fo.id = o.reference_id
              LEFT JOIN invoices origin ON origin.id = COALESCE(x.source_invoice_id, r.source_invoice_id, c.invoice_id)
              LEFT JOIN customers csc ON csc.id = cs.customer_id
              LEFT JOIN customer_account_settlements ccs
                ON c.source_type = 'CUSTOMER_ACCOUNT_SETTLEMENT' AND ccs.id = c.source_id
              LEFT JOIN customers csettle ON csettle.id = ccs.customer_id
              LEFT JOIN customers cfo ON cfo.id = (
                SELECT ct.customer_id FROM customer_transactions ct
                WHERE ct.reference_type = '{SOURCE}'
                  AND ct.reference_id = COALESCE(fo.id, CASE WHEN c.source_type = '{SOURCE}' THEN c.source_id END)
                ORDER BY ct.id LIMIT 1)
              LEFT JOIN invoice_customer_snapshots isnap
                ON isnap.invoice_id = COALESCE(i.id, x.source_invoice_id, r.source_invoice_id, c.invoice_id)
            )"""

    def statement(self, ledger, account_id, start=None, end=None, direction="", source="", search="", offset=0):
        """50 + 1 rows, newest first, each with its balance after the movement and its resolved source."""
        return self._fetch_all(
            self._resolved(ledger) + """
            SELECT * FROM resolved
            WHERE (%s IS NULL OR occurred_at >= %s) AND (%s IS NULL OR occurred_at < %s)
              AND (%s = '' OR (%s = 'IN' AND amount_delta > 0) OR (%s = 'OUT' AND amount_delta < 0))
              AND (%s = '' OR source_type = %s)
              AND (%s = '' OR LOCATE(%s, COALESCE(source_reference, '')) > 0
                   OR LOCATE(%s, COALESCE(invoice_number, '')) > 0 OR LOCATE(%s, COALESCE(description, '')) > 0
                   OR LOCATE(%s, COALESCE(operation_reason, '')) > 0)
            ORDER BY occurred_at DESC, id DESC LIMIT 51 OFFSET %s
            """,
            (int(account_id), start, start, end, end, direction, direction, direction, source, source,
             search, search, search, search, search, int(offset)))

    def cash_flow(self, ledger, account_id, start, end, label="", limit=200):
        """The cash screen: IN and OUT movements of the period (newest first, bounded) and the exact period
        totals. One read-model query; totals come from the same rows before the display limit."""
        rows = self._fetch_all(
            self._resolved(ledger) + """
            , period AS (
              SELECT r.*, ROW_NUMBER() OVER (PARTITION BY SIGN(r.amount_delta) ORDER BY r.occurred_at DESC, r.id DESC) AS n,
                     SUM(r.amount_delta) OVER (PARTITION BY SIGN(r.amount_delta)) AS side_total,
                     COUNT(*) OVER (PARTITION BY SIGN(r.amount_delta)) AS side_count
              FROM resolved r
              WHERE r.occurred_at >= %s AND r.occurred_at < %s AND (%s = '' OR r.label_key = %s)
                -- Owner 2026-12-18: a fully reversed (cancelled) invoice is not shown here at all: neither its own movements nor
                -- the reversal's (they net to zero, so the safe's real movement is unchanged). Display only; the ledger keeps both.
                AND NOT EXISTS (SELECT 1 FROM transaction_corrections rv WHERE rv.correction_type = 'FULL_REVERSAL'
                                  AND rv.source_type = 'INVOICE' AND rv.source_id = r.invoice_id)
            )
            SELECT * FROM period WHERE n <= %s ORDER BY occurred_at DESC, id DESC
            """,
            (int(account_id), start, end, label, label, int(limit)))
        return rows

    def invoice_account_debits(self, keys):
        """Display only. INVOICE -> the amount left ON the customer; INVOICE_LIFECYCLE (exchange) -> (value of the returned pieces as sold, the exchange's
        signed customer-account part)."""
        out = {}
        ids = sorted({int(i) for t, i in keys if t == "INVOICE"})
        if ids:
            marks = ",".join(["%s"] * len(ids))
            for r in self._fetch_all(
                    "SELECT reference_id, SUM(amount_delta) AS debt FROM customer_transactions "
                    f"WHERE reference_type = 'INVOICE' AND amount_delta > 0 AND reference_id IN ({marks}) GROUP BY reference_id", tuple(ids)):
                out[("INVOICE", str(r["reference_id"]))] = Decimal(str(r["debt"]))
        ids = sorted({int(i) for t, i in keys if t == "INVOICE_LIFECYCLE"})
        if ids:
            marks = ",".join(["%s"] * len(ids))
            for r in self._fetch_all(
                    "SELECT t.id, t.account_signed, COALESCE((SELECT SUM(il.line_total) FROM invoice_lifecycle_lines l "
                    "JOIN invoice_lines il ON il.invoice_id = t.source_invoice_id AND il.inventory_item_id = l.inventory_item_id "
                    "AND il.line_type = 'SELL_INVENTORY' WHERE l.lifecycle_transaction_id = t.id AND l.line_role = 'RETURNED'), 0) AS old_value "
                    f"FROM invoice_lifecycle_transactions t WHERE t.id IN ({marks})", tuple(ids)):
                out[("INVOICE_LIFECYCLE", str(r["id"]))] = (Decimal(str(r["old_value"])), Decimal(str(r["account_signed"])))
        return out

    def invoices_without_money(self, start, end):
        """Display only (owner 2026-11-05): effective native sale / mixed invoices of the period that left a debt ON the customer and posted NO cash / bank movement (sold wholly on
        account): the debt is the document's value."""
        return self._fetch_all(
            """
            SELECT i.id AS invoice_id, i.invoice_number, i.invoice_date AS occurred_at, isnap.customer_name_snapshot AS customer_name, i.customer_id,
                   (SELECT COALESCE(SUM(ct.amount_delta), 0) FROM customer_transactions ct WHERE ct.reference_type = 'INVOICE' AND ct.reference_id = i.id AND ct.amount_delta > 0) AS debt,
                   EXISTS (SELECT 1 FROM invoice_lines il WHERE il.invoice_id = i.id AND il.line_type = 'BUY_OLD_GOLD') AS has_buy
            FROM invoices i
            LEFT JOIN invoice_customer_snapshots isnap ON isnap.invoice_id = i.id
            WHERE i.invoice_status = 'FINALIZED' AND i.record_origin <> 'LEGACY' AND i.invoice_date >= %s AND i.invoice_date < %s
              AND EXISTS (SELECT 1 FROM invoice_lines il WHERE il.invoice_id = i.id AND il.line_type IN ('SELL_INVENTORY', 'SELL_OLD_GOLD', 'SELL_UNIDENTIFIED', 'SELL_RAFAYEA'))
              AND NOT EXISTS (SELECT 1 FROM cash_movements m WHERE m.reference_type = 'INVOICE' AND m.reference_id = i.id)
              AND NOT EXISTS (SELECT 1 FROM bank_movements m WHERE m.reference_type = 'INVOICE' AND m.reference_id = i.id)
              AND NOT EXISTS (SELECT 1 FROM transaction_corrections c WHERE c.source_type = 'INVOICE' AND c.source_id = i.id AND c.correction_type = 'FULL_REVERSAL')
              AND EXISTS (SELECT 1 FROM customer_transactions ct WHERE ct.reference_type = 'INVOICE' AND ct.reference_id = i.id AND ct.amount_delta > 0)
            ORDER BY i.invoice_date DESC, i.id DESC
            """, (start, end))

    def exchanges_without_money(self, start, end):
        """Display only: effective exchanges of the period in which the customer owes (signed_amount > 0) that posted NO cash / bank movement (the owner
        settled them separately through customer settlements): the old pieces' value as sold and the customer-account part."""
        return self._fetch_all(
            """
            SELECT t.id, t.source_invoice_id AS invoice_id, i.invoice_number, t.occurred_at, t.account_signed, t.signed_amount,
                   COALESCE(c.name, isnap.customer_name_snapshot) AS customer_name, COALESCE(c.id, isnap.customer_id) AS customer_id,
                   COALESCE((SELECT SUM(il.line_total) FROM invoice_lifecycle_lines l
                             JOIN invoice_lines il ON il.invoice_id = t.source_invoice_id AND il.inventory_item_id = l.inventory_item_id
                              AND il.line_type = 'SELL_INVENTORY'
                             WHERE l.lifecycle_transaction_id = t.id AND l.line_role = 'RETURNED'), 0) AS old_value
            FROM invoice_lifecycle_transactions t
            JOIN invoices i ON i.id = t.source_invoice_id
            LEFT JOIN customers c ON c.id = t.customer_id
            LEFT JOIN invoice_customer_snapshots isnap ON isnap.invoice_id = t.source_invoice_id
            WHERE t.transaction_type = 'EXCHANGE' AND t.signed_amount > 0 AND t.occurred_at >= %s AND t.occurred_at < %s
              AND NOT EXISTS (SELECT 1 FROM cash_movements m WHERE m.reference_type = 'INVOICE_LIFECYCLE' AND m.reference_id = t.id)
              AND NOT EXISTS (SELECT 1 FROM bank_movements m WHERE m.reference_type = 'INVOICE_LIFECYCLE' AND m.reference_id = t.id)
              AND NOT EXISTS (SELECT 1 FROM invoice_events e WHERE e.invoice_id = t.source_invoice_id AND e.event_type = 'REVERSED'
                              AND JSON_UNQUOTE(JSON_EXTRACT(e.details_json, '$.source_type')) = 'EXCHANGE'
                              AND JSON_UNQUOTE(JSON_EXTRACT(e.details_json, '$.source_id')) = CAST(t.id AS CHAR))
            ORDER BY t.occurred_at DESC, t.id DESC
            """, (start, end))

    def payment_invoice_links(self, keys):
        """Display only: {(reference_type, reference_id): [invoice numbers]} for customer payments (settlements / customer cash in). A payment is not
        stored against an invoice, so the customer's ledger is read OLDEST FIRST: each credit consumes the oldest open debit (an invoice, the original
        invoice of an exchange, or an older balance that has no invoice)."""
        keys = [(t, int(i)) for t, i in keys]
        if not keys:
            return {}
        marks = ",".join(["(%s, %s)"] * len(keys))
        flat = [v for k in keys for v in k]
        customers = {int(r["customer_id"]) for r in self._fetch_all(
            f"SELECT DISTINCT customer_id FROM customer_transactions WHERE (reference_type, reference_id) IN ({marks})", tuple(flat))}
        out = {}
        for customer in customers:
            ledger = self._fetch_all(
                """
                SELECT ct.id, ct.amount_delta, ct.reference_type, ct.reference_id,
                       CASE WHEN ct.reference_type = 'INVOICE' THEN i.invoice_number
                            WHEN ct.reference_type = 'INVOICE_LIFECYCLE' THEN xi.invoice_number END AS invoice_number
                FROM customer_transactions ct
                LEFT JOIN invoices i ON ct.reference_type = 'INVOICE' AND i.id = ct.reference_id
                LEFT JOIN invoice_lifecycle_transactions x ON ct.reference_type = 'INVOICE_LIFECYCLE' AND x.id = ct.reference_id
                LEFT JOIN invoices xi ON xi.id = x.source_invoice_id
                WHERE ct.customer_id = %s ORDER BY ct.id
                """, (customer,))
            queue = []                                             # [number or None, remaining]
            for row in ledger:
                delta = Decimal(str(row["amount_delta"]))
                if delta > 0:
                    queue.append([row["invoice_number"], delta])
                    continue
                left, used = -delta, []
                while left > 0 and queue:
                    take = min(left, queue[0][1])
                    if queue[0][0] and queue[0][0] not in used:
                        used.append(queue[0][0])
                    queue[0][1] -= take
                    left -= take
                    if queue[0][1] <= 0:
                        queue.pop(0)
                if row["reference_id"] is not None:
                    out[(row["reference_type"], int(row["reference_id"]))] = used
        return out

    def correction_account_debits(self, correction_ids):
        """Display only: {correction id: amount a settlement correction put ON the customer} (positive customer-ledger entries)."""
        ids = sorted({int(i) for i in correction_ids})
        if not ids:
            return {}
        marks = ",".join(["%s"] * len(ids))
        return {int(r["reference_id"]): Decimal(str(r["debt"])) for r in self._fetch_all(
            "SELECT reference_id, SUM(amount_delta) AS debt FROM customer_transactions "
            f"WHERE reference_type = 'TRANSACTION_CORRECTION' AND amount_delta > 0 AND reference_id IN ({marks}) GROUP BY reference_id", tuple(ids))}

    def correction_account_cleared(self, correction_ids):
        """Display only: {correction id: amount a settlement correction took OFF the customer} (negative customer-ledger entries, as a positive figure)."""
        ids = sorted({int(i) for i in correction_ids})
        if not ids:
            return {}
        marks = ",".join(["%s"] * len(ids))
        return {int(r["reference_id"]): Decimal(str(r["credit"])) for r in self._fetch_all(
            "SELECT reference_id, -SUM(amount_delta) AS credit FROM customer_transactions "
            f"WHERE reference_type = 'TRANSACTION_CORRECTION' AND amount_delta < 0 AND reference_id IN ({marks}) GROUP BY reference_id", tuple(ids))}

    def operation_accounts(self):
        """Active bank / wallet accounts by name only (no balance): the إيداع / سحب بنك selector."""
        return self._fetch_all("SELECT id, name, account_type FROM bank_accounts WHERE is_active = TRUE "
                               "ORDER BY account_type, name, id")

    # ------------------------------------------------------------ manual operations

    def by_request(self, key):
        return self._fetch_one("SELECT * FROM financial_operations WHERE request_key = %s FOR UPDATE", (key,))

    def operation(self, operation_id, lock=False):
        row = self._fetch_one(
            """
            SELECT fo.*, u.display_name AS actor_name,
                   COALESCE(fc.name, fb.name) AS from_name, COALESCE(tc.name, tb.name) AS to_name
            FROM financial_operations fo
            LEFT JOIN users u ON u.id = fo.performed_by_user_id
            LEFT JOIN cash_accounts fc ON fc.id = fo.from_cash_account_id
            LEFT JOIN bank_accounts fb ON fb.id = fo.from_bank_account_id
            LEFT JOIN cash_accounts tc ON tc.id = fo.to_cash_account_id
            LEFT JOIN bank_accounts tb ON tb.id = fo.to_bank_account_id
            WHERE fo.id = %s
            """ + (" FOR UPDATE" if lock else ""), (int(operation_id),))
        if row is None:
            return None
        row["legs"] = self._fetch_all(
            "SELECT leg_role, amount, cash_movement_id, bank_movement_id FROM financial_operation_legs "
            "WHERE operation_id = %s ORDER BY id", (int(operation_id),))
        row["reversal"] = self._fetch_one(
            "SELECT id AS correction_id, reason, occurred_at FROM transaction_corrections "
            "WHERE source_type = %s AND source_id = %s AND correction_type = 'FULL_REVERSAL'",
            (SOURCE, int(operation_id)))
        return row

    def insert_operation(self, *, operation_type, key, digest, amount, source, destination, reason, actor, now,
                         category=None):
        """source / destination: (ledger, account id) or None."""
        def columns(side):
            return (side[1] if side and side[0] == "CASH" else None, side[1] if side and side[0] == "BANK" else None)
        operation_id, _ = self._execute(
            """
            INSERT INTO financial_operations (operation_type, category, request_key, request_hash, amount,
                from_cash_account_id, from_bank_account_id, to_cash_account_id, to_bank_account_id, reason,
                performed_by_user_id, performed_by_employee_id, occurred_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (operation_type, category, key, digest, amount, *columns(source), *columns(destination), reason,
             actor.user_id, actor.employee_id, now))
        return str(operation_id)

    def post_leg(self, *, operation_id, code, leg_role, ledger, account_id, amount, type_code, description, notes,
                 group, actor, now):
        """One signed movement on the real ledger and its leg row (a negative balance is allowed)."""
        table, column, types, _ = LEDGERS[ledger]
        delta = amount if leg_role == "IN" else -amount
        movement_id, count = self._execute(
            f"""
            INSERT INTO {table} ({column}, movement_type_id, amount_delta, transfer_group_id, reference_type,
                reference_id, reference_code, description, notes, occurred_at, created_by_user_id)
            SELECT %s, t.id, %s, %s, %s, %s, %s, %s, %s, %s, %s FROM {types} t WHERE t.code = %s AND t.is_active = TRUE
            """,
            (int(account_id), delta, group, SOURCE, int(operation_id), code, description, notes, now,
             actor.user_id, type_code))
        if count != 1:
            raise RuntimeError(f"{types} {type_code} is missing (migration 025)")
        self._execute(
            "INSERT INTO financial_operation_legs (operation_id, leg_role, amount, cash_movement_id, bank_movement_id) "
            "VALUES (%s, %s, %s, %s, %s)",
            (int(operation_id), leg_role, delta, movement_id if ledger == "CASH" else None,
             movement_id if ledger == "BANK" else None))
        return str(movement_id)

    # ------------------------------------------------------------ temporary advances (074)
    def _advance_guard(self, query, params=()):
        """Runs an advance read; a database below 074 has no table: None (the advances simply do not exist)."""
        try:
            return self._fetch_all(query, params)
        except ProgrammingError as exc:
            if getattr(exc, "errno", None) == 1146:
                return None
            raise

    def insert_advance(self, *, kind, employee_id, customer_id, amount, operation_id, note, actor, now, direction="LEND", lender_name=None):
        if direction == "LEND" and lender_name is None:                       # the shape every advance had before 076 (a database below 076 has no such columns)
            advance_id, _ = self._execute(
                "INSERT INTO cash_advances (kind, employee_id, customer_id, amount, operation_id, note, created_by_user_id, created_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                (kind, employee_id, customer_id, amount, int(operation_id), note, actor.user_id, now))
        else:
            advance_id, _ = self._execute(
                "INSERT INTO cash_advances (kind, direction, employee_id, customer_id, lender_name, amount, operation_id, note, created_by_user_id, created_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (kind, direction, employee_id, customer_id, lender_name, amount, int(operation_id), note, actor.user_id, now))
        return str(advance_id)

    # ------------------------------------------------------------ private account (090)
    def insert_private_entry(self, *, direction, amount, operation_id, note, actor, now):
        entry_id, _ = self._execute(
            "INSERT INTO private_account_entries (direction, amount, operation_id, note, created_by_user_id, created_at) VALUES (%s, %s, %s, %s, %s, %s)",
            (direction, amount, int(operation_id), note, actor.user_id, now))
        return str(entry_id)

    def private_operation_ids(self):
        """Display only: the financial operations that are private-account transfers (empty below 090). The cash screen never shows them (owner 2026-11-10)."""
        try:
            return {int(r["operation_id"]) for r in self._fetch_all("SELECT operation_id FROM private_account_entries WHERE operation_id IS NOT NULL")}
        except Exception:
            return set()

    def private_entries(self):
        """Every private-account entry, oldest first, with the bank / wallet account and whether its operation was reversed (None below 090). From migration 105 an entry may come from
        a market-custody cash transfer instead (`trip_entry_id`, no bank operation): it is voided when its custody entry has a full reversal, and it carries the custody entry's code parts."""
        if self._private_has_trip_source():
            return self._advance_guard(
                """
                SELECT e.id, e.direction, e.amount, e.operation_id, e.trip_entry_id, t.trip_id, t.entry_no, e.note, e.created_at, b.name AS account_name,
                       (SELECT COUNT(*) FROM transaction_corrections k WHERE k.correction_type = 'FULL_REVERSAL'
                          AND ((e.operation_id IS NOT NULL AND k.source_type = 'FINANCIAL_OPERATION' AND k.source_id = e.operation_id)
                            OR (e.trip_entry_id IS NOT NULL AND k.source_type = 'MARKET_TRIP_ENTRY' AND k.source_id = e.trip_entry_id))) AS voided
                FROM private_account_entries e
                LEFT JOIN financial_operations o ON o.id = e.operation_id
                LEFT JOIN market_trip_entries t ON t.id = e.trip_entry_id
                LEFT JOIN bank_accounts b ON b.id = COALESCE(o.from_bank_account_id, o.to_bank_account_id)
                ORDER BY e.id
                """)
        return self._advance_guard(
            """
            SELECT e.id, e.direction, e.amount, e.operation_id, e.note, e.created_at, b.name AS account_name,
                   (SELECT COUNT(*) FROM transaction_corrections k WHERE k.source_type = 'FINANCIAL_OPERATION'
                      AND k.source_id = e.operation_id AND k.correction_type = 'FULL_REVERSAL') AS voided
            FROM private_account_entries e
            JOIN financial_operations o ON o.id = e.operation_id
            LEFT JOIN bank_accounts b ON b.id = COALESCE(o.from_bank_account_id, o.to_bank_account_id)
            ORDER BY e.id
            """)

    def _private_has_trip_source(self):
        """True when migration 105 is present (the private-account entries may come from a custody entry). Asked once per repository object."""
        if not hasattr(self, "_private_trip"):
            try:
                row = self._fetch_one("SELECT COUNT(*) AS n FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'private_account_entries' AND COLUMN_NAME = 'trip_entry_id'")
                self._private_trip = bool(row and int(row["n"]))
            except Exception:
                self._private_trip = False
        return self._private_trip

    def insert_repayment(self, *, advance_id, amount, operation_id, actor, now):
        self._execute("INSERT INTO cash_advance_repayments (advance_id, amount, operation_id, created_by_user_id, created_at) VALUES (%s, %s, %s, %s, %s)",
                      (int(advance_id), amount, int(operation_id), actor.user_id, now))

    def advance(self, advance_id, lock=False):
        """One advance with its effective state: a reversed withdrawal voids it, a reversed repayment stops counting."""
        if lock:
            self._advance_guard("SELECT id FROM cash_advances WHERE id = %s FOR UPDATE", (int(advance_id),))
        rows = self._advance_guard(self._ADVANCE_SELECT + " WHERE a.id = %s", (int(advance_id),))
        return rows[0] if rows else None

    _ADVANCE_SELECT = """
        SELECT a.id, a.kind, a.direction, a.employee_id, a.customer_id, a.amount, a.operation_id, a.note, a.created_at,
               COALESCE(e.name, c.name, a.lender_name) AS party_name,
               (SELECT COUNT(*) FROM transaction_corrections k WHERE k.source_type = 'FINANCIAL_OPERATION'
                  AND k.source_id = a.operation_id AND k.correction_type = 'FULL_REVERSAL') AS voided,
               COALESCE((SELECT SUM(r.amount) FROM cash_advance_repayments r WHERE r.advance_id = a.id
                  AND NOT EXISTS (SELECT 1 FROM transaction_corrections k WHERE k.source_type = 'FINANCIAL_OPERATION'
                     AND k.source_id = r.operation_id AND k.correction_type = 'FULL_REVERSAL')), 0) AS repaid
        FROM cash_advances a
        LEFT JOIN employees e ON a.kind = 'EMPLOYEE' AND e.id = a.employee_id
        LEFT JOIN customers c ON a.kind = 'CUSTOMER' AND c.id = a.customer_id"""

    def advances(self):
        """Every advance, newest first (None below 074)."""
        return self._advance_guard(self._ADVANCE_SELECT + " ORDER BY a.id DESC")

    def customer_open_advances(self, customer_id):
        """The customer's temporary custody still owed (not reversed, not fully repaid), oldest first; [] below 074."""
        rows = self._advance_guard(self._ADVANCE_SELECT + " WHERE a.kind = 'CUSTOMER' AND a.customer_id = %s ORDER BY a.id", (int(customer_id),)) or []
        return [r for r in rows if not r["voided"] and Decimal(str(r["amount"])) - Decimal(str(r["repaid"])) > 0]

    def advance_by_operation(self, operation_id):
        rows = self._advance_guard(self._ADVANCE_SELECT + " WHERE a.operation_id = %s", (int(operation_id),))
        return rows[0] if rows else None

    def advance_reversal_blockers(self, operation_id):
        """Reasons a manual operation cannot be reversed because of an advance: an advance with an effective repayment (reverse the repayments first)."""
        advance = self.advance_by_operation(operation_id)
        if advance and Decimal(str(advance["repaid"])) > 0 and not advance["voided"]:
            return ["على هذه السلفة سداد فعّال: اعكس السداد أولاً ثم اعكس السلفة."]
        return []

    def active_employees(self):
        return self._fetch_all("SELECT id, name FROM employees WHERE is_active = TRUE ORDER BY name, id")

    def employee(self, employee_id):
        return self._fetch_one("SELECT id, name, is_active FROM employees WHERE id = %s", (int(employee_id),))

    def customer(self, customer_id):
        return self._fetch_one("SELECT id, name, is_active FROM customers WHERE id = %s", (int(customer_id),))

    def lock_customer(self, customer_id):
        """The customer row, locked: a customer cash movement serialises with every other balance change of that customer."""
        return self._fetch_one("SELECT id, name, is_active FROM customers WHERE id = %s FOR UPDATE", (int(customer_id),))

    def add_customer_transaction(self, *, customer_id, type_code, amount_delta, actor, operation_id, code, description, notes):
        """The ONE customer-statement row of a customer cash movement, referencing its financial operation (so the ordinary reversal finds and negates it)."""
        from repositories.customer_repository import CustomerRepository
        return CustomerRepository(self.connection).add_transaction(
            customer_id=int(customer_id), type_code=type_code, amount_delta=amount_delta, created_by_user_id=actor.user_id,
            reference_type=SOURCE, reference_id=int(operation_id), reference_code=code, description=description, notes=notes)

    def customer_balance(self, customer_id):
        row = self._fetch_one("SELECT COALESCE(SUM(amount_delta), 0) AS balance FROM customer_transactions WHERE customer_id = %s",
                              (int(customer_id),))
        return Decimal(str(row["balance"]))

    def customer_balances(self, search, limit):
        """Customers by balance (name / phone / code search): ([they owe us], [we owe them], [settled]), one statement, each list capped at `limit`. Without a search only customers with a
        non-zero balance are listed; WHEN SEARCHING a customer whose balance is zero is listed too (owner 2026-11-01: cash in / out is entered for him, so he must be found)."""
        from utils.search_normalization import mysql_search_expression, normalize_mobile_search, normalize_search_text
        raw = (search or "").strip()          # newest movement first (owner 2026-10-28), never by name
        escape = lambda value: "%" + "".join("!" + c if c in "%_!" else c for c in value) + "%"
        text, mobile = normalize_search_text(raw), normalize_mobile_search(raw)        # the Customers screen's Arabic folding: هبة = هبه, أحمد = احمد, marks ignored
        name_sql, name_params = mysql_search_expression("b.name")
        mobile_sql, mobile_params = mysql_search_expression("b.mobile", mobile=True)
        rows = self._fetch_all(
            f"""
            SELECT b.customer_id, b.customer_code, b.name, b.mobile, b.balance,
                   (SELECT MAX(t.occurred_at) FROM customer_transactions t WHERE t.customer_id = b.customer_id) AS last_at,
                   (SELECT MAX(t.id) FROM customer_transactions t WHERE t.customer_id = b.customer_id) AS last_id
            FROM vw_customer_balances b JOIN customers c ON c.id = b.customer_id
            WHERE (b.balance <> 0 OR %s) AND c.merged_into_customer_id IS NULL
              AND (%s OR {name_sql} LIKE %s ESCAPE '!' OR (%s AND {mobile_sql} LIKE %s ESCAPE '!') OR b.customer_code LIKE %s ESCAPE '!')
            ORDER BY last_at DESC, last_id DESC, b.customer_id DESC
            """, (bool(raw), not raw, *name_params, escape(text), bool(mobile), *mobile_params, escape(mobile), escape(raw)))
        owes = [r for r in rows if Decimal(str(r["balance"])) > 0][:limit]
        owed = [r for r in rows if Decimal(str(r["balance"])) < 0][:limit]
        settled = [r for r in rows if Decimal(str(r["balance"])) == 0][:limit]
        return owes, owed, settled

    def operation_category(self, operation_id):
        return self._fetch_one("SELECT id, operation_type, category FROM financial_operations WHERE id = %s", (int(operation_id),))

    def cash_categories(self):
        """The manageable income / expense categories (migration 069) in display order, or None while the table does not exist (a database below 069 keeps the fixed list)."""
        try:
            return self._fetch_all("SELECT code, name, direction, is_active FROM cash_categories ORDER BY sort_order, name, id")
        except ProgrammingError as exc:
            if getattr(exc, "errno", None) == 1146:
                return None
            raise

    def audit(self, *, actor, event_type, operation_id, code, description, metadata, now):
        self._execute(
            "INSERT INTO audit_log (user_id, event_type, entity_type, entity_id, entity_reference, description, "
            "metadata_json, occurred_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (actor.user_id, event_type, SOURCE, int(operation_id), code, description,
             json.dumps(metadata, ensure_ascii=False, default=str), now))

    def db_now(self):
        return self._fetch_one("SELECT NOW() AS now")["now"].replace(microsecond=0)
