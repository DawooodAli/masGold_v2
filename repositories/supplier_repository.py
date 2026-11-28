"""Supplier master and supplier ledger reads (034). Balances are always SUM(delta) of the immutable ledgers —
never a stored or floored column. Sign: delta > 0 = the shop owes the supplier (see services/supplier_rules.py)."""
import json

from repositories.base_repository import BaseRepository


def _id(value):
    return int(value)


class SupplierRepository(BaseRepository):

    def _execute(self, query, params=()):
        cursor = self.connection.cursor()
        try:
            cursor.execute(query, params)
            return cursor.lastrowid, cursor.rowcount
        finally:
            cursor.close()

    # ------------------------------------------------------------------ master
    def list_suppliers(self, search=None, active=None, limit=500, role=None):
        where, params = [], []
        if role == "SUPPLIER":
            where.append("s.is_supplier = 1")
        elif role == "INTERMEDIARY":
            where.append("s.is_intermediary = 1")
        if search and search.strip():
            from utils.search_normalization import mysql_search_expression, normalize_mobile_search, normalize_search_text
            escape = lambda value: "%" + value.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"
            name_sql, name_params = mysql_search_expression("s.name")                    # Arabic folding (هبة = هبه, أحمد = احمد), as in Customers
            phone_sql, phone_params = mysql_search_expression("s.phone", mobile=True)
            where.append(f"({name_sql} LIKE %s ESCAPE '!' OR s.phone LIKE %s ESCAPE '!' OR {phone_sql} LIKE %s ESCAPE '!')")
            params += [*name_params, escape(normalize_search_text(search)), escape(search.strip()), *phone_params, escape(normalize_mobile_search(search))]
        if active is not None:
            where.append("s.is_active = %s")
            params.append(1 if active else 0)
        params.append(int(limit))
        return self._fetch_all(
            f"""
            SELECT s.id, s.name, s.phone, s.notes, s.is_active, s.is_supplier, s.is_intermediary, s.created_at, s.karat_id, kk.karat_value,
                   COALESCE(g.grams, 0) AS gold_grams_balance, COALESCE(g.foreign_rows, 0) AS gold_foreign_rows,
                   COALESCE(m.amount, 0) AS making_balance, COALESCE(i.posted_count, 0) AS posted_invoice_count
            FROM suppliers s
            LEFT JOIN karats kk ON kk.id = s.karat_id
            LEFT JOIN (SELECT gm.supplier_id,
                              SUM(CASE WHEN gm.karat_id = s2.karat_id THEN gm.weight_delta_grams ELSE 0 END) AS grams,
                              SUM(CASE WHEN s2.karat_id IS NULL OR gm.karat_id <> s2.karat_id THEN 1 ELSE 0 END) AS foreign_rows
                       FROM supplier_gold_movements gm JOIN suppliers s2 ON s2.id = gm.supplier_id
                       GROUP BY gm.supplier_id) g ON g.supplier_id = s.id
            LEFT JOIN (SELECT supplier_id, SUM(amount_delta) AS amount
                       FROM supplier_making_movements GROUP BY supplier_id) m ON m.supplier_id = s.id
            LEFT JOIN (SELECT supplier_id, COUNT(*) AS posted_count
                       FROM supplier_purchase_invoices WHERE status = 'POSTED' GROUP BY supplier_id) i
                   ON i.supplier_id = s.id
            {'WHERE ' + ' AND '.join(where) if where else ''}
            ORDER BY s.is_active DESC, s.name, s.id
            LIMIT %s
            """, tuple(params))

    def get_supplier(self, supplier_id, lock=False):
        """The supplier with its dedicated karat (value). OF s: only the supplier row is locked, never the karat master."""
        return self._fetch_one(
            "SELECT s.*, k.karat_value FROM suppliers s LEFT JOIN karats k ON k.id = s.karat_id WHERE s.id = %s"
            + (" FOR UPDATE OF s" if lock else ""), (_id(supplier_id),))

    def create_supplier(self, *, name, phone, notes, karat_id, user_id, is_supplier=True, is_intermediary=False):
        new_id, _ = self._execute(
            "INSERT INTO suppliers (name, karat_id, phone, notes, is_supplier, is_intermediary, created_by_user_id, updated_by_user_id) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (name, None if karat_id is None else int(karat_id), phone, notes, 1 if is_supplier else 0, 1 if is_intermediary else 0,
             user_id, user_id))
        return int(new_id)

    def set_roles(self, *, supplier_id, is_supplier, is_intermediary, user_id):
        self._execute("UPDATE suppliers SET is_supplier = %s, is_intermediary = %s, updated_by_user_id = %s WHERE id = %s",
                      (1 if is_supplier else 0, 1 if is_intermediary else 0, user_id, _id(supplier_id)))

    def clear_karat(self, *, supplier_id, user_id):
        """An intermediary-only party has no supplier-account karat (the 044 check); only reachable when the party has no history."""
        self._execute("UPDATE suppliers SET karat_id = NULL, updated_by_user_id = %s WHERE id = %s", (user_id, _id(supplier_id)))

    def role_history_count(self, supplier_id):
        """Every row that proves the party acted as a SUPPLIER: invoices of any status (cancelled and reversed included), gold and making
        ledger rows and making payments (custody payments included). Locking CURRENT reads (FOR SHARE): call it while holding the
        supplier row lock, so a concurrent invoice or payment is never missed by an older snapshot."""
        total = 0
        for table in ("supplier_purchase_invoices", "supplier_gold_movements", "supplier_making_movements", "supplier_making_payments"):
            row = self._fetch_one(f"SELECT COUNT(*) AS n FROM {table} WHERE supplier_id = %s FOR SHARE", (_id(supplier_id),))
            total += int(row["n"])
        return total

    def set_karat(self, *, supplier_id, karat_id, user_id):
        self._execute("UPDATE suppliers SET karat_id = %s, updated_by_user_id = %s WHERE id = %s",
                      (int(karat_id), user_id, _id(supplier_id)))

    def history_karats(self, supplier_id, lock=False):
        """The distinct karats of ALL the supplier's invoices (drafts and cancelled included) and gold movements. With
        lock=True a locking CURRENT read (FOR SHARE): under REPEATABLE READ a plain read could miss an invoice that
        committed after this transaction's snapshot. Call it while holding the supplier row lock."""
        found = {}
        for table, alias in (("supplier_purchase_invoices", "i"), ("supplier_gold_movements", "m")):
            rows = self._fetch_all(
                f"SELECT DISTINCT {alias}.karat_id, k.karat_value FROM {table} {alias} JOIN karats k ON k.id = {alias}.karat_id "
                f"WHERE {alias}.supplier_id = %s" + (f" FOR SHARE OF {alias}" if lock else ""), (_id(supplier_id),))
            for row in rows:
                found[int(row["karat_id"])] = {"karat_id": int(row["karat_id"]), "karat_value": int(row["karat_value"])}
        return sorted(found.values(), key=lambda h: h["karat_value"])

    def history_is_neutral(self, supplier_id, lock=False):
        """True when nothing of the supplier's history is still in force: no draft invoice, every posted invoice reversed (as many
        PURCHASE_INVOICE_REVERSAL as PURCHASE_INVOICE gold movements) and the gold (per karat) and making ledgers net to zero.
        Only then may the dedicated karat be corrected (owner 2026-10-29); the stored movements keep their own karat."""
        share = " FOR SHARE" if lock else ""
        sid = _id(supplier_id)
        draft = self._fetch_one("SELECT COUNT(*) AS n FROM supplier_purchase_invoices WHERE supplier_id = %s AND status = 'DRAFT'" + share, (sid,))
        if int(draft["n"]):
            return False
        gold = self._fetch_all("SELECT SUM(weight_delta_grams) AS s FROM supplier_gold_movements WHERE supplier_id = %s GROUP BY karat_id" + share, (sid,))
        making = self._fetch_one("SELECT COALESCE(SUM(amount_delta), 0) AS s FROM supplier_making_movements WHERE supplier_id = %s" + share, (sid,))
        if any(r["s"] != 0 for r in gold) or making["s"] != 0:
            return False
        counts = self._fetch_one(
            "SELECT COALESCE(SUM(t.code = 'PURCHASE_INVOICE'), 0) AS posted, COALESCE(SUM(t.code = 'PURCHASE_INVOICE_REVERSAL'), 0) AS reversed "
            "FROM supplier_gold_movements m JOIN supplier_gold_movement_types t ON t.id = m.movement_type_id WHERE m.supplier_id = %s" + share, (sid,))
        return int(counts["posted"]) == int(counts["reversed"])

    def update_supplier(self, *, supplier_id, name, phone, notes, user_id):
        self._execute("UPDATE suppliers SET name = %s, phone = %s, notes = %s, updated_by_user_id = %s "
                      "WHERE id = %s", (name, phone, notes, user_id, _id(supplier_id)))

    def set_active(self, *, supplier_id, active, user_id):
        self._execute("UPDATE suppliers SET is_active = %s, updated_by_user_id = %s WHERE id = %s",
                      (1 if active else 0, user_id, _id(supplier_id)))

    def get_karat(self, karat_id):
        return self._fetch_one("SELECT id, karat_value, name, is_active FROM karats WHERE id = %s", (int(karat_id),))

    def reference_count(self, supplier_id):
        """Rows that reference the supplier (invoices and both ledgers). A referenced supplier is never deleted."""
        row = self._fetch_one(
            """
            SELECT (SELECT COUNT(*) FROM supplier_purchase_invoices WHERE supplier_id = %s)
                 + (SELECT COUNT(*) FROM supplier_gold_movements WHERE supplier_id = %s)
                 + (SELECT COUNT(*) FROM supplier_making_movements WHERE supplier_id = %s)
                 + (SELECT COUNT(*) FROM intermediary_holding_pools WHERE party_id = %s)
                 + (SELECT COUNT(*) FROM intermediary_holding_documents WHERE party_id = %s)
                 + (SELECT COUNT(*) FROM logo_holding_pools WHERE party_id = %s)
                 + (SELECT COUNT(*) FROM logo_holding_documents WHERE party_id = %s) AS references_count
            """, (_id(supplier_id),) * 7)
        return int(row["references_count"])

    def delete_supplier(self, supplier_id):
        self._execute("DELETE FROM suppliers WHERE id = %s", (_id(supplier_id),))

    # ------------------------------------------------------------------ balances
    def gold_balances(self, supplier_id):
        """Per karat: contractual PHYSICAL grams (SUM of the immutable gold ledger). No Eq21 conversion."""
        return self._fetch_all(
            """
            SELECT m.karat_id, k.karat_value, SUM(m.weight_delta_grams) AS weight_balance
            FROM supplier_gold_movements m JOIN karats k ON k.id = m.karat_id
            WHERE m.supplier_id = %s GROUP BY m.karat_id, k.karat_value ORDER BY k.karat_value
            """, (_id(supplier_id),))

    def making_balance(self, supplier_id):
        row = self._fetch_one("SELECT COALESCE(SUM(amount_delta), 0) AS balance FROM supplier_making_movements "
                              "WHERE supplier_id = %s", (_id(supplier_id),))
        return row["balance"]

    # ------------------------------------------------------------------ ledgers (running balance over the whole ledger)
    def gold_ledger(self, supplier_id, limit=200):
        return self._fetch_all(
            """
            SELECT x.* FROM (
                SELECT m.id, m.occurred_at, t.code AS movement_code, t.name AS movement_name, m.karat_id,
                       k.karat_value, m.weight_delta_grams, m.source_type, m.source_id,
                       m.source_reference, m.description, u.display_name AS actor_name,
                       SUM(m.weight_delta_grams) OVER (PARTITION BY m.karat_id ORDER BY m.occurred_at, m.id) AS weight_balance_after,
                       gs.id AS settlement_id, gs.delivered_weight_grams, gs.delivered_karat_value, gs.target_karat_value,
                       gs.source_kind AS settlement_source_kind, lk.designation AS custody_designation,
                       gs.holding_party_id, hs.name AS holding_party_name, gs.physical_declaration, gs.delivered_lot_weight_grams,
                       gs.delivered_lot_id, gs.delivered_fineness_permille, ml.lot_kind, ml.lot_no, oe.trip_id AS origin_trip_id, oe.entry_no AS origin_entry_no,
                       le.trip_id AS custody_trip_id, le.entry_no AS custody_entry_no,
                       COALESCE(gc.id, gcc.id) AS settlement_reversal_id,
                       IF(grc.source_type = 'SUPPLIER_GOLD_SETTLEMENT', grc.source_id, COALESCE(rlk.settlement_id, rll.settlement_id)) AS reversed_settlement_id,
                       rle.trip_id AS reversed_custody_trip_id, rle.entry_no AS reversed_custody_entry_no,
                       ivc.id AS invoice_reversal_id, IF(irc.source_type = 'SUPPLIER_PURCHASE_INVOICE', irc.source_id, NULL) AS reversed_invoice_id
                FROM supplier_gold_movements m
                JOIN supplier_gold_movement_types t ON t.id = m.movement_type_id
                JOIN karats k ON k.id = m.karat_id
                LEFT JOIN users u ON u.id = m.created_by_user_id
                LEFT JOIN supplier_gold_settlements gs ON t.code = 'SETTLEMENT' AND m.source_type = 'SUPPLIER_GOLD_SETTLEMENT' AND gs.id = m.source_id
                LEFT JOIN suppliers hs ON hs.id = gs.holding_party_id
                LEFT JOIN market_trip_gold_settlements lk ON lk.settlement_id = gs.id
                LEFT JOIN market_trip_lot_settlements ll ON ll.settlement_id = gs.id
                LEFT JOIN market_trip_lots ml ON ml.id = gs.delivered_lot_id
                LEFT JOIN market_trip_entries oe ON oe.id = gs.origin_melt_entry_id
                LEFT JOIN market_trip_entries le ON le.id = COALESCE(lk.entry_id, ll.entry_id)
                LEFT JOIN transaction_corrections gc ON gc.source_type = 'SUPPLIER_GOLD_SETTLEMENT' AND gc.source_id = gs.id
                     AND gc.correction_type = 'FULL_REVERSAL'
                LEFT JOIN transaction_corrections gcc ON gcc.source_type = 'MARKET_TRIP_ENTRY' AND gcc.source_id = COALESCE(lk.entry_id, ll.entry_id)
                     AND gcc.correction_type = 'FULL_REVERSAL'
                LEFT JOIN transaction_corrections grc ON t.code = 'SETTLEMENT_REVERSAL' AND m.source_type = 'TRANSACTION_CORRECTION'
                     AND grc.id = m.source_id
                LEFT JOIN market_trip_gold_settlements rlk ON grc.source_type = 'MARKET_TRIP_ENTRY' AND rlk.entry_id = grc.source_id
                LEFT JOIN market_trip_lot_settlements rll ON grc.source_type = 'MARKET_TRIP_ENTRY' AND rll.entry_id = grc.source_id
                LEFT JOIN market_trip_entries rle ON rle.id = COALESCE(rlk.entry_id, rll.entry_id)
                LEFT JOIN transaction_corrections ivc ON t.code = 'PURCHASE_INVOICE' AND m.source_type = 'SUPPLIER_PURCHASE_INVOICE'
                     AND ivc.source_type = 'SUPPLIER_PURCHASE_INVOICE' AND ivc.source_id = m.source_id AND ivc.correction_type = 'FULL_REVERSAL'
                LEFT JOIN transaction_corrections irc ON t.code = 'PURCHASE_INVOICE_REVERSAL' AND m.source_type = 'TRANSACTION_CORRECTION'
                     AND irc.id = m.source_id
                WHERE m.supplier_id = %s
            ) x ORDER BY x.occurred_at DESC, x.id DESC LIMIT %s
            """, (_id(supplier_id), int(limit)))

    def making_ledger(self, supplier_id, limit=200):
        """The making ledger with its running balance over the WHOLE ledger. A payment row also carries its method,
        account and reversal (036; a payment made from market custody names its custody entry and is reversed by the reversal of
        that entry, 043); a reversal row carries the payment reference it restores."""
        return self._fetch_all(
            """
            SELECT x.* FROM (
                SELECT m.id, m.occurred_at, t.code AS movement_code, t.name AS movement_name, m.amount_delta,
                       m.source_type, m.source_id, m.source_reference, m.description, u.display_name AS actor_name,
                       SUM(m.amount_delta) OVER (ORDER BY m.occurred_at, m.id) AS balance_after,
                       p.id AS payment_id, p.payment_method, p.self_payment_confirmed, ca.name AS cash_account_name, ba.name AS bank_account_name,
                       mp.name AS marketer_name,
                       c.id AS reversal_id, te.trip_id AS custody_trip_id, te.entry_no AS custody_entry_no,
                       IF(rc.source_type = 'SUPPLIER_MAKING_PAYMENT', rc.source_id, rl.payment_id) AS reversed_payment_id,
                       IF(rc.source_type = 'SUPPLIER_MAKING_PAYMENT', rc.source_reference, NULL) AS reversed_reference,
                       re.trip_id AS reversed_custody_trip_id, re.entry_no AS reversed_custody_entry_no,
                       ivc.id AS invoice_reversal_id, IF(irc.source_type = 'SUPPLIER_PURCHASE_INVOICE', irc.source_id, NULL) AS reversed_invoice_id
                FROM supplier_making_movements m
                JOIN supplier_making_movement_types t ON t.id = m.movement_type_id
                LEFT JOIN users u ON u.id = m.created_by_user_id
                LEFT JOIN supplier_making_payments p ON t.code IN ('PAYMENT', 'RECEIPT') AND m.source_type = 'SUPPLIER_MAKING_PAYMENT'
                     AND p.id = m.source_id
                LEFT JOIN cash_accounts ca ON ca.id = p.cash_account_id
                LEFT JOIN bank_accounts ba ON ba.id = p.bank_account_id
                LEFT JOIN suppliers mp ON mp.id = p.marketer_party_id
                LEFT JOIN market_trip_supplier_payments tl ON tl.payment_id = p.id
                LEFT JOIN market_trip_entries te ON te.id = tl.entry_id
                LEFT JOIN transaction_corrections c ON c.correction_type = 'FULL_REVERSAL'
                     AND ((c.source_type = 'SUPPLIER_MAKING_PAYMENT' AND c.source_id = p.id)
                          OR (tl.entry_id IS NOT NULL AND c.source_type = 'MARKET_TRIP_ENTRY' AND c.source_id = tl.entry_id))
                LEFT JOIN transaction_corrections rc ON t.code IN ('PAYMENT_REVERSAL', 'RECEIPT_REVERSAL') AND m.source_type = 'TRANSACTION_CORRECTION'
                     AND rc.id = m.source_id
                LEFT JOIN market_trip_supplier_payments rl ON rc.source_type = 'MARKET_TRIP_ENTRY' AND rl.entry_id = rc.source_id
                LEFT JOIN market_trip_entries re ON re.id = rl.entry_id
                LEFT JOIN transaction_corrections ivc ON t.code = 'PURCHASE_INVOICE' AND m.source_type = 'SUPPLIER_PURCHASE_INVOICE'
                     AND ivc.source_type = 'SUPPLIER_PURCHASE_INVOICE' AND ivc.source_id = m.source_id AND ivc.correction_type = 'FULL_REVERSAL'
                LEFT JOIN transaction_corrections irc ON t.code = 'PURCHASE_INVOICE_REVERSAL' AND m.source_type = 'TRANSACTION_CORRECTION'
                     AND irc.id = m.source_id
                WHERE m.supplier_id = %s
            ) x ORDER BY x.occurred_at DESC, x.id DESC LIMIT %s
            """, (_id(supplier_id), int(limit)))

    def cash_gold_trades(self, supplier_id, limit=200):
        """Read only (owner 2026-11-28): the cash gold trades made through market custody with this party, newest first - its purchases (054, the party is the
        VENDOR) and its sales (053, the party is the BUYER). Nothing here is a supplier account movement; the supplier's gold and making positions are untouched."""
        sid, size = _id(supplier_id), int(limit)
        buys = self._fetch_all(
            """
            SELECT b.entry_id, e.trip_id, e.entry_no, b.buy_date AS trade_date, b.created_at, b.total_price, b.reference
            FROM market_trip_gold_buys b JOIN market_trip_entries e ON e.id = b.entry_id
            WHERE b.vendor_party_id = %s ORDER BY b.buy_date DESC, b.entry_id DESC LIMIT %s
            """, (sid, size))
        lines = []
        if buys:
            marks = ", ".join(["%s"] * len(buys))
            lines = self._fetch_all(
                f"""
                SELECT l.entry_id, l.line_no, k.karat_value, l.weight_grams, l.line_price
                FROM market_trip_gold_buy_lines l JOIN karats k ON k.id = l.karat_id
                WHERE l.entry_id IN ({marks}) ORDER BY l.entry_id, l.line_no
                """, tuple(str(r["entry_id"]) for r in buys))
        sales = self._fetch_all(
            """
            SELECT s.entry_id, e.trip_id, e.entry_no, s.sale_date AS trade_date, s.created_at, s.source_kind, k.karat_value, s.fineness_permille,
                   s.weight_grams, s.total_price, s.reference
            FROM market_trip_gold_sales s JOIN market_trip_entries e ON e.id = s.entry_id LEFT JOIN karats k ON k.id = s.karat_id
            WHERE s.buyer_party_id = %s ORDER BY s.sale_date DESC, s.entry_id DESC LIMIT %s
            """, (sid, size))
        return {"buys": buys, "lines": lines, "sales": sales}

    def reversed_market_entries(self, entry_ids):
        """The subset of custody entry ids that carry a FULL_REVERSAL correction (one plain read; empty input reads nothing)."""
        ids = sorted({int(i) for i in entry_ids})
        if not ids:
            return set()
        marks = ", ".join(["%s"] * len(ids))
        rows = self._fetch_all(f"SELECT source_id FROM transaction_corrections WHERE source_type = 'MARKET_TRIP_ENTRY' AND correction_type = 'FULL_REVERSAL' AND source_id IN ({marks})",
                               tuple(str(i) for i in ids))
        return {int(r["source_id"]) for r in rows}

    _adjustment_reversal_schema = None

    def has_adjustment_reversal_schema(self):
        """True once migration 102 added supplier_account_adjustments.reverses_id (probed once per repository)."""
        if self._adjustment_reversal_schema is None:
            row = self._fetch_one("SELECT COUNT(*) AS n FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE() "
                                  "AND TABLE_NAME = 'supplier_account_adjustments' AND COLUMN_NAME = 'reverses_id'")
            self._adjustment_reversal_schema = bool(row and int(row["n"]))
        return self._adjustment_reversal_schema

    def adjustment_states(self, supplier_id):
        """{adjustment id: {"reversed_by": id or None, "reverses": id or None}} for the supplier's account adjustments; empty below 102 (a plain read, one statement)."""
        if not self.has_adjustment_reversal_schema():
            return {}
        rows = self._fetch_all("SELECT a.id, a.reverses_id, r.id AS reversed_by FROM supplier_account_adjustments a "
                               "LEFT JOIN supplier_account_adjustments r ON r.reverses_id = a.id WHERE a.supplier_id = %s", (_id(supplier_id),))
        return {int(r["id"]): {"reversed_by": None if r["reversed_by"] is None else int(r["reversed_by"]),
                               "reverses": None if r["reverses_id"] is None else int(r["reverses_id"])} for r in rows}

    _transfers_schema = None

    def transfer_states(self, supplier_id):
        """{transfer id: {"reversed_by": id or None, "reverses": id or None}} for the supplier-to-supplier gold transfers (108) the supplier takes part in; empty below 108 (one statement)."""
        if self._transfers_schema is None:
            row = self._fetch_one("SELECT COUNT(*) AS n FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'supplier_gold_transfers'")
            self._transfers_schema = bool(row and int(row["n"]))
        if not self._transfers_schema:
            return {}
        rows = self._fetch_all("SELECT t.id, t.reverses_id, x.id AS reversed_by FROM supplier_gold_transfers t "
                               "LEFT JOIN supplier_gold_transfers x ON x.reverses_id = t.id WHERE t.from_supplier_id = %s OR t.to_supplier_id = %s",
                               (_id(supplier_id), _id(supplier_id)))
        return {int(r["id"]): {"reversed_by": None if r["reversed_by"] is None else int(r["reversed_by"]),
                               "reverses": None if r["reverses_id"] is None else int(r["reverses_id"])} for r in rows}

    def audit(self, *, actor, event_type, entity_id, reference, description, metadata, now, entity_type="SUPPLIER"):
        self._execute(
            "INSERT INTO audit_log (user_id, event_type, entity_type, entity_id, entity_reference, description, "
            "metadata_json, occurred_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (actor.user_id, event_type, entity_type, int(entity_id), reference, description,
             json.dumps(metadata, ensure_ascii=False, default=str), now))

    def db_now(self):
        return self._fetch_one("SELECT NOW() AS now")["now"].replace(microsecond=0)
