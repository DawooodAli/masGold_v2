"""Read-only report reads (packet26). DISPLAY ONLY: plain SELECTs, never a locking clause, never a write, a fixed number of statements per report (no query per row).

The numbers are not computed here: every method returns the stored rows (with a few per-row aggregates that mirror existing screens, e.g. the invoice payments) and the
service does the Decimal arithmetic, the grouping and the paging over the WHOLE filtered result, so a total never depends on the displayed page. A table that does not exist
at the database's schema level is reported through `has_table` (the service shows «غير متاح» instead of an empty result)."""
from repositories.base_repository import BaseRepository
from repositories.invoice_amount_reads import InvoiceAmountReads
from repositories.invoice_repository import _HISTORY_KIND_SQL
from repositories.price_series_reads import PriceSeriesReads

_REVERSAL = ("LEFT JOIN transaction_corrections c ON c.source_type = %s AND c.source_id = {alias}.id AND c.correction_type = 'FULL_REVERSAL'")


def _marks(values):
    return ", ".join(["%s"] * len(values))


class ReportRepository(InvoiceAmountReads, PriceSeriesReads, BaseRepository):
    def has_table(self, name):
        row = self._fetch_one("SELECT COUNT(*) AS n FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s", (name,))
        return bool(row and int(row["n"]))

    # ------------------------------------------------------------------ market custody after the trip (settlement steps 2a-2f; read only)
    _TRIP_REVERSAL = "LEFT JOIN transaction_corrections c ON c.source_type = 'MARKET_TRIP_ENTRY' AND c.source_id = e.id AND c.correction_type = 'FULL_REVERSAL'"

    def trip_melts(self, start, end_exclusive):
        """The melts (ST_MELT documents) by their own melt date, with the stored analytical figures and the full-reversal correction of the entry, if any."""
        return self._fetch_all(
            f"""
            SELECT e.id AS entry_id, e.trip_id, e.entry_no, m.melt_date AS doc_date, m.workshop, m.input_weight_grams, m.output_weight_grams, m.fineness_permille,
                   m.theoretical_eq21, m.actual_eq21, m.loss_eq21, m.weight_loss_eq21, m.fineness_loss_eq21, c.id AS reversal_id
            FROM market_trip_settle_melts m JOIN market_trip_entries e ON e.id = m.entry_id {self._TRIP_REVERSAL}
            WHERE m.melt_date >= %s AND m.melt_date < %s ORDER BY m.melt_date, e.id
            """, (start, end_exclusive))

    def income_category_names(self):
        """The names of the ACTIVE treasury categories that take money IN (direction IN or BOTH): the income items of «حركة نقدية جديدة». Empty / None below 069."""
        if not self.has_table("cash_categories"):
            return None
        return [r["name"] for r in self._fetch_all("SELECT name FROM cash_categories WHERE is_active = TRUE AND direction IN ('IN', 'BOTH')")]

    def market_expenses(self, start, end_exclusive):
        """The expenses paid from a market custody (ST_EXPENSE documents, migration 064) by their entry date, with the full-reversal correction of the entry (if any). They post NO cash / bank
        movement (the cash stays in custody until it is returned), which is why the cash-flow report reads them from here. Empty below 064."""
        if not self.has_table("market_trip_settle_cash"):
            return []
        return self._fetch_all(
            f"""
            SELECT e.id AS entry_id, e.trip_id, e.entry_no, e.entry_date AS doc_date, s.amount, s.description, s.reference, c.id AS reversal_id
            FROM market_trip_settle_cash s JOIN market_trip_entries e ON e.id = s.entry_id {self._TRIP_REVERSAL}
            WHERE s.entry_kind = 'ST_EXPENSE' AND e.entry_date >= %s AND e.entry_date < %s ORDER BY e.entry_date, e.id
            """, (start, end_exclusive))

    def trip_settle_lines(self, start, end_exclusive):
        """The lines of the market returns and losses (ST_RET_MKT / ST_LOSS) by the entry date."""
        return self._fetch_all(
            f"""
            SELECT e.id AS entry_id, e.trip_id, e.entry_no, e.entry_kind, e.entry_date AS doc_date, l.line_no, l.source, k.karat_value, l.weight_grams, l.classification, c.id AS reversal_id
            FROM market_trip_settle_lines l JOIN market_trip_entries e ON e.id = l.entry_id LEFT JOIN karats k ON k.id = l.karat_id {self._TRIP_REVERSAL}
            WHERE e.entry_date >= %s AND e.entry_date < %s ORDER BY e.entry_date, e.id, l.line_no
            """, (start, end_exclusive))

    # ------------------------------------------------------------------ sales and returns (documents by their own effective date)
    def sales_invoices(self, start, end_exclusive):
        """Finalized / voided invoices by `invoice_date`. money_in / money_out are the stored payments exactly as Invoice History sums them; account_delta is what the invoice
        wrote to the customer ledger (reference INVOICE); the reversal (RV) is the full reversal correction of the invoice, if any."""
        return self._fetch_all(
            f"""
            SELECT i.id AS id, i.invoice_number AS number, i.invoice_status AS status, i.record_origin AS origin, i.invoice_date AS doc_date, i.customer_id,
                   i.sell_total, i.buy_total, i.net_amount, i.net_direction, i.settlement_status, s.customer_name_snapshot AS customer_name,
                   {_HISTORY_KIND_SQL} AS kind,
                   (SELECT COALESCE(SUM(p.amount), 0) FROM invoice_payments p WHERE p.invoice_id = i.id AND p.direction = 'IN') AS money_in,
                   (SELECT COALESCE(SUM(p.amount), 0) FROM invoice_payments p WHERE p.invoice_id = i.id AND p.direction = 'OUT') AS money_out,
                   (SELECT COALESCE(SUM(ct.amount_delta), 0) FROM customer_transactions ct WHERE ct.reference_type = 'INVOICE' AND ct.reference_id = i.id) AS account_delta,
                   (SELECT COUNT(*) FROM invoice_payments p WHERE p.invoice_id = i.id) AS payment_count,
                   (SELECT COUNT(*) FROM customer_transactions ct WHERE ct.reference_type = 'INVOICE' AND ct.reference_id = i.id) AS account_count,
                   c.id AS reversal_id, c.occurred_at AS reversal_at
            FROM invoices i
            LEFT JOIN invoice_customer_snapshots s ON s.invoice_id = i.id
            {_REVERSAL.format(alias='i')}
            WHERE i.invoice_status <> 'DRAFT' AND i.invoice_date >= %s AND i.invoice_date < %s
            ORDER BY i.invoice_date, i.id
            """, ("INVOICE", start, end_exclusive))

    def sales_returns(self, start, end_exclusive):
        return self._fetch_all(
            f"""
            SELECT r.id AS id, r.source_invoice_id, si.invoice_number AS source_number, r.finalized_at AS doc_date, r.customer_id, s.customer_name_snapshot AS customer_name,
                   r.total_amount, r.gold_amount, r.making_refund, r.money_paid, r.account_amount, c.id AS reversal_id, c.occurred_at AS reversal_at
            FROM invoice_returns r
            JOIN invoices si ON si.id = r.source_invoice_id
            LEFT JOIN invoice_customer_snapshots s ON s.invoice_id = si.id
            {_REVERSAL.format(alias='r')}
            WHERE r.return_status = 'FINALIZED' AND r.finalized_at >= %s AND r.finalized_at < %s
            ORDER BY r.finalized_at, r.id
            """, ("RETURN", start, end_exclusive))

    def sales_exchanges(self, start, end_exclusive):
        return self._fetch_all(
            f"""
            SELECT t.id AS id, t.source_invoice_id, si.invoice_number AS source_number, t.occurred_at AS doc_date, t.customer_id, s.customer_name_snapshot AS customer_name,
                   t.signed_amount, t.money_received, t.money_paid, t.account_signed, c.id AS reversal_id, c.occurred_at AS reversal_at
            FROM invoice_lifecycle_transactions t
            JOIN invoices si ON si.id = t.source_invoice_id
            LEFT JOIN invoice_customer_snapshots s ON s.invoice_id = si.id
            {_REVERSAL.format(alias='t')}
            WHERE t.transaction_type = 'EXCHANGE' AND t.transaction_status = 'FINALIZED' AND t.occurred_at >= %s AND t.occurred_at < %s
            ORDER BY t.occurred_at, t.id
            """, ("EXCHANGE", start, end_exclusive))

    def customer_places(self, ids):
        """The `place` (المكان) of the given customers, one SELECT; no ids, no statement. Display only: the report groups on it, it never writes it."""
        ids = sorted({int(i) for i in ids})
        if not ids:
            return []
        return self._fetch_all(f"SELECT id, place FROM customers WHERE id IN ({_marks(ids)})", tuple(ids))

    # ------------------------------------------------------------------ available stock (pieces)
    def stock_items(self, statuses):
        """One row per inventory piece in the given statuses with its ACTIVE barcode and the invoice that last used it (a line of a non-draft invoice)."""
        return self._fetch_all(
            f"""
            SELECT ii.id AS item_id, ii.weight_grams, ii.size, ii.stock_classification, ii.inventory_status, ii.acquisition_source, ii.acquired_at,
                   k.id AS karat_id, k.karat_value, it.name AS item_type, cat.name AS category, f.name AS factory,
                   (SELECT b.barcode_value FROM inventory_barcodes b WHERE b.inventory_item_id = ii.id AND b.barcode_status = 'ACTIVE' ORDER BY b.id DESC LIMIT 1) AS barcode,
                   (SELECT il.invoice_id FROM invoice_lines il JOIN invoices iv ON iv.id = il.invoice_id
                     WHERE il.inventory_item_id = ii.id AND iv.invoice_status <> 'DRAFT' ORDER BY iv.invoice_date DESC, iv.id DESC LIMIT 1) AS invoice_id,
                   (SELECT iv.invoice_number FROM invoice_lines il JOIN invoices iv ON iv.id = il.invoice_id
                     WHERE il.inventory_item_id = ii.id AND iv.invoice_status <> 'DRAFT' ORDER BY iv.invoice_date DESC, iv.id DESC LIMIT 1) AS invoice_number,
                   (SELECT il.line_type FROM invoice_lines il JOIN invoices iv ON iv.id = il.invoice_id
                     WHERE il.inventory_item_id = ii.id AND iv.invoice_status <> 'DRAFT' ORDER BY iv.invoice_date DESC, iv.id DESC LIMIT 1) AS invoice_line_type
            FROM inventory_items ii
            JOIN karats k ON k.id = ii.karat_id
            LEFT JOIN item_types it ON it.id = ii.item_type_id
            LEFT JOIN item_categories cat ON cat.id = ii.category_id
            LEFT JOIN factories f ON f.id = ii.factory_id
            WHERE ii.inventory_status IN ({_marks(statuses)})
            ORDER BY k.karat_value DESC, ii.id
            """, tuple(statuses))

    def position_snapshots(self):
        """Every stocktaking sheet (migration 067), oldest first (ONE statement; the list stays small: one per day)."""
        return self._fetch_all("SELECT * FROM position_snapshots ORDER BY taken_at, id")

    def customer_ledger_since(self, moment, since):
        """The customers' ledger as the receivable rule needs it, ONE read-only statement: per customer the balance just before `since` (kind BASE) and every later row up to `moment` (kind TX).
        The rule itself (`position_snapshot_rules.new_customer_debts`) is pure."""
        return self._fetch_all(
            "SELECT customer_id, 'BASE' AS kind, SUM(amount_delta) AS amount, NULL AS occurred_at, NULL AS id FROM customer_transactions WHERE occurred_at < %s AND occurred_at <= %s GROUP BY customer_id "
            "UNION ALL SELECT customer_id, 'TX', amount_delta, occurred_at, id FROM customer_transactions WHERE occurred_at >= %s AND occurred_at <= %s", (since, moment, since, moment))

    def debts_as_of(self, moment):
        """The money the shop OWED at `moment`, read from the append-only ledgers (the same three parts as `PositionSnapshotRepository.debts`, but only the rows dated up to the moment):
        customers' credit (negative customer balances), the NET supplier making account (a net credit of the suppliers counts as zero) and a marketer's negative cash balance. Used for a stocktaking
        sheet taken before migration 107, which stored no debts (owner 2026-11-29: the ledgers are dated and never rewritten, so this is the real figure, not an estimate). READ ONLY."""
        row = self._fetch_one(
            "SELECT (SELECT COALESCE(-SUM(CASE WHEN b < 0 THEN b END), 0) FROM (SELECT SUM(amount_delta) AS b FROM customer_transactions WHERE occurred_at <= %s GROUP BY customer_id) c) AS customers, "
            "(SELECT GREATEST(COALESCE(SUM(amount_delta), 0), 0) FROM supplier_making_movements WHERE occurred_at <= %s) AS suppliers, "
            "(SELECT COALESCE(-SUM(b), 0) FROM (SELECT SUM(amount_delta) AS b FROM marketer_cash_movements WHERE created_at <= %s GROUP BY party_id HAVING SUM(amount_delta) < 0) m) AS marketer",
            (moment, moment, moment))                                  # ONE statement; the three tables exist wherever the snapshots do (034, 055 < 067)
        return {"customers": row["customers"], "suppliers": row["suppliers"], "marketer": row["marketer"]}

    # ------------------------------------------------------------------ gold price indicators (daily prices: the live quotes and the imported history of the old shop)
    # ------------------------------------------------------------------ the physical gold movement report (sales of pieces by type, customer scrap purchases)
    def gold_sold_pieces(self, start, end_exclusive):
        """One row per SELL_INVENTORY line of a FINALIZED invoice dated in the period, with the piece's type / category / factory / karat / weight and the full-reversal correction of
        the invoice, if any. Plain SELECT: the service filters, groups and totals the whole result."""
        return self._fetch_all(
            """
            SELECT ii.id AS item_id, it.name AS item_type, cat.name AS category, f.id AS factory_id, f.name AS factory, k.karat_value, ii.weight_grams, ii.size,
                   iv.id AS invoice_id, iv.invoice_number, iv.invoice_date AS doc_date, c.id AS reversal_id
            FROM invoice_lines il
            JOIN invoices iv ON iv.id = il.invoice_id
            JOIN inventory_items ii ON ii.id = il.inventory_item_id
            JOIN karats k ON k.id = ii.karat_id
            LEFT JOIN item_types it ON it.id = ii.item_type_id
            LEFT JOIN item_categories cat ON cat.id = ii.category_id
            LEFT JOIN factories f ON f.id = ii.factory_id
            LEFT JOIN transaction_corrections c ON c.source_type = 'INVOICE' AND c.source_id = iv.id AND c.correction_type = 'FULL_REVERSAL'
            WHERE il.line_type = 'SELL_INVENTORY' AND iv.invoice_status = 'FINALIZED' AND iv.invoice_date >= %s AND iv.invoice_date < %s
            ORDER BY iv.invoice_date, iv.id, il.id
            """, (start, end_exclusive))

    def sold_by_karat(self, start, end_exclusive):
        """Grams and lines SOLD (sale, unidentified sale and old-gold sale lines of FINALIZED, not fully reversed invoices dated in [start, end_exclusive)) per karat."""
        return self._fetch_all(
            """
            SELECT k.karat_value, COALESCE(SUM(il.weight_grams), 0) AS grams, COUNT(*) AS pieces
            FROM invoice_lines il
            JOIN invoices iv ON iv.id = il.invoice_id
            JOIN karats k ON k.id = il.karat_id
            WHERE il.line_type IN ('SELL_INVENTORY', 'SELL_UNIDENTIFIED', 'SELL_OLD_GOLD', 'SELL_RAFAYEA') AND iv.invoice_status = 'FINALIZED'
              AND iv.invoice_date >= %s AND iv.invoice_date < %s
              AND NOT EXISTS (SELECT 1 FROM transaction_corrections c WHERE c.source_type = 'INVOICE' AND c.source_id = iv.id AND c.correction_type = 'FULL_REVERSAL')
            GROUP BY k.karat_value
            ORDER BY k.karat_value
            """, (start, end_exclusive))

    def scrap_purchases(self, start, end_exclusive):
        """COUNTED customer scrap purchases (and their reversals) per karat in the period: the number of purchase movements and the signed grams."""
        return self._fetch_all(
            """
            SELECT k.karat_value, m.movement_code, COUNT(*) AS n, COALESCE(SUM(m.weight_delta_grams), 0) AS grams
            FROM old_gold_movements m JOIN karats k ON k.id = m.karat_id
            WHERE m.balance_effect = 'COUNTED' AND m.weight_delta_grams IS NOT NULL AND m.movement_code IN ('CUSTOMER_BUY_IN', 'CUSTOMER_BUY_IN_REVERSAL')
              AND m.occurred_at >= %s AND m.occurred_at < %s
            GROUP BY k.karat_value, m.movement_code
            """, (start, end_exclusive))

    def employee_lines(self, start, end_exclusive):
        """One row per sale / scrap-purchase line of a FINALIZED invoice dated in the period with the invoice's salesperson and its full-reversal correction (if any). Plain SELECT: the
        service groups per employee and karat. making_total is NULL where the making is unknown (never turned into zero)."""
        return self._fetch_all(
            """
            SELECT iv.id AS invoice_id, il.id AS line_id, iv.employee_id, e.name AS employee, il.line_type, k.karat_value, il.weight_grams, il.making_total, il.line_total, c.id AS reversal_id
            FROM invoice_lines il
            JOIN invoices iv ON iv.id = il.invoice_id
            JOIN karats k ON k.id = il.karat_id
            LEFT JOIN employees e ON e.id = iv.employee_id
            LEFT JOIN transaction_corrections c ON c.source_type = 'INVOICE' AND c.source_id = iv.id AND c.correction_type = 'FULL_REVERSAL'
            WHERE il.line_type IN ('SELL_INVENTORY', 'SELL_OLD_GOLD', 'SELL_UNIDENTIFIED', 'SELL_RAFAYEA', 'BUY_OLD_GOLD') AND iv.invoice_status = 'FINALIZED'
              AND iv.invoice_date >= %s AND iv.invoice_date < %s
            ORDER BY iv.invoice_date, iv.id, il.id
            """, (start, end_exclusive))

    def kpi_lines(self, start, end_exclusive):
        """One row per sale / scrap-purchase line of a FINALIZED invoice dated in [start, end): the KPI report reads two equal periods in ONE statement. Adds the old-gold gross / discount, the
        stored cost of the sold piece and the CURRENT cost of its category (migration 070, NULL below it), and the full-reversal correction of the invoice. Plain SELECT, no lock."""
        costs = self.has_table("item_category_costs")
        return self._fetch_all(
            f"""
            SELECT iv.id AS invoice_id, il.id AS line_id, iv.invoice_number, iv.invoice_date, iv.employee_id, e.name AS employee, il.line_type, k.karat_value, il.weight_grams, il.making_total, il.gross_total, il.discount_amount,
                   il.scrap_kind, COALESCE(it.name, il.item_name_snapshot) AS item_type, ii.acquisition_making_per_gram AS piece_cost, CASE WHEN ii.acquisition_source = 'OLD_GOLD_MANUFACTURE' THEN 0 WHEN ii.acquisition_source = 'SUPPLIER_PURCHASE' THEN ii.acquisition_making_per_gram END AS real_cost, {"COALESCE(CASE WHEN (COALESCE(it.name, il.item_name_snapshot) LIKE '%سبيك%' OR COALESCE(it.name, il.item_name_snapshot) LIKE '%جني%') THEN zc.making_cost_per_gram END, icc.making_cost_per_gram, wc.making_cost_per_gram, CASE WHEN il.line_type = 'SELL_OLD_GOLD' THEN zc.making_cost_per_gram END)" if costs else "NULL"} AS category_cost, c.id AS reversal_id
            FROM invoice_lines il
            JOIN invoices iv ON iv.id = il.invoice_id
            JOIN karats k ON k.id = il.karat_id
            LEFT JOIN employees e ON e.id = iv.employee_id
            LEFT JOIN inventory_items ii ON ii.id = il.inventory_item_id
            LEFT JOIN item_types it ON it.id = ii.item_type_id
            {"LEFT JOIN item_category_costs icc ON icc.category_id = ii.category_id" if costs else ""}
            {"LEFT JOIN item_categories wcat ON wcat.code = 'W' AND il.line_type = 'SELL_OLD_GOLD' LEFT JOIN item_category_costs wc ON wc.category_id = wcat.id LEFT JOIN item_categories zcat ON zcat.code = 'Z' LEFT JOIN item_category_costs zc ON zc.category_id = zcat.id" if costs else ""}
            LEFT JOIN transaction_corrections c ON c.source_type = 'INVOICE' AND c.source_id = iv.id AND c.correction_type = 'FULL_REVERSAL'
            WHERE il.line_type IN ('SELL_INVENTORY', 'SELL_OLD_GOLD', 'SELL_UNIDENTIFIED', 'SELL_RAFAYEA', 'BUY_OLD_GOLD') AND iv.invoice_status = 'FINALIZED'
              AND iv.invoice_date >= %s AND iv.invoice_date < %s
            ORDER BY iv.invoice_date, iv.id, il.id
            """, (start, end_exclusive))

    def default_old_gold_discount(self):
        """The default old-gold discount percent from the system settings (081), or None."""
        if not self.has_table("system_settings"):
            return None
        row = self._fetch_one("SELECT setting_value FROM system_settings WHERE setting_key = 'default_old_gold_discount_pct'")
        return row["setting_value"] if row else None

    def cash_categories(self):
        """The current names of the income / expense categories (migration 069), or None below 069."""
        return self._fetch_all("SELECT code, name FROM cash_categories ORDER BY sort_order, id") if self.has_table("cash_categories") else None

    def making_profit_lines(self, start, end_exclusive):
        """One row per SELL_INVENTORY line of a FINALIZED invoice dated in the period with the piece's category and its stored acquisition making per gram, and the full-reversal correction of
        the invoice (if any). making_total is NULL where the sale making is unknown. Plain SELECT: the service groups per karat and category."""
        return self._fetch_all(
            """
            SELECT iv.id AS invoice_id, il.id AS line_id, iv.invoice_date AS doc_date, k.karat_value, il.weight_grams, il.making_total, ii.id AS item_id, il.line_type,
                   CASE WHEN il.line_type = 'SELL_OLD_GOLD' THEN w.id ELSE ii.category_id END AS category_id,
                   CASE WHEN il.line_type = 'SELL_OLD_GOLD' THEN COALESCE(w.code, 'W') ELSE c.code END AS category_code,
                   il.item_name_snapshot AS line_name, z.id AS z_category_id, z.code AS z_code,
                   CASE WHEN ii.acquisition_source = 'OLD_GOLD_MANUFACTURE' THEN 0 WHEN ii.acquisition_source = 'SUPPLIER_PURCHASE' THEN ii.acquisition_making_per_gram END AS real_cost,
                   ii.acquisition_making_per_gram AS piece_cost, rc.id AS reversal_id
            FROM invoice_lines il
            JOIN invoices iv ON iv.id = il.invoice_id
            LEFT JOIN inventory_items ii ON ii.id = il.inventory_item_id
            JOIN karats k ON k.id = il.karat_id
            LEFT JOIN item_categories c ON c.id = ii.category_id
            LEFT JOIN item_categories w ON w.code = 'W'
            LEFT JOIN item_categories z ON z.code = 'Z'
            LEFT JOIN transaction_corrections rc ON rc.source_type = 'INVOICE' AND rc.source_id = iv.id AND rc.correction_type = 'FULL_REVERSAL'
            WHERE ((il.line_type = 'SELL_INVENTORY' AND ii.id IS NOT NULL) OR il.line_type = 'SELL_OLD_GOLD')
              AND iv.invoice_status = 'FINALIZED' AND iv.invoice_date >= %s AND iv.invoice_date < %s
            ORDER BY iv.invoice_date, iv.id, il.id
            """, (start, end_exclusive))

    def category_costs(self):
        """{category_id: current making cost per gram} (migration 070), or None below 070."""
        if not self.has_table("item_category_costs"):
            return None
        return self._fetch_all("SELECT category_id, making_cost_per_gram AS cost FROM item_category_costs")

    def item_categories(self):
        return self._fetch_all("SELECT id, code FROM item_categories ORDER BY sort_order, code")

    def scrap_cost_lines(self, end_exclusive):
        """Every scrap-purchase line (BUY_OLD_GOLD) of a FINALIZED invoice dated before `end_exclusive`, from the first one stored, with the full-reversal correction of its invoice (if any).
        line_total is the value paid for the line (before the invoice's final EGP-5 rounding). Plain SELECT: the service splits the period from the cumulative figures."""
        return self._fetch_all(
            """
            SELECT iv.id AS invoice_id, il.id AS line_id, il.line_type, iv.invoice_date AS doc_date, k.karat_value, il.weight_grams, il.line_total, il.scrap_kind, rc.id AS reversal_id
            FROM invoice_lines il
            JOIN invoices iv ON iv.id = il.invoice_id
            JOIN karats k ON k.id = il.karat_id
            LEFT JOIN transaction_corrections rc ON rc.source_type = 'INVOICE' AND rc.source_id = iv.id AND rc.correction_type = 'FULL_REVERSAL'
            WHERE il.line_type = 'BUY_OLD_GOLD' AND iv.invoice_status = 'FINALIZED' AND iv.invoice_date < %s
            ORDER BY iv.invoice_date, iv.id, il.id
            """, (end_exclusive,))

    def sales_history_legacy(self):
        """The imported daily sales history of the old shop (migration 071), or None below 071."""
        if not self.has_table("sales_history_legacy"):
            return None
        return self._fetch_all("SELECT sale_date AS day, bills, bills_with_weight, grams FROM sales_history_legacy ORDER BY sale_date")

    def sales_new_daily(self, since):
        """The sold grams per day of the new system from `since` on: sale lines (pieces, F7 gold, F5 unidentified) of FINALIZED, not fully reversed invoices. ONE statement."""
        return self._fetch_all(
            """
            SELECT DATE(iv.invoice_date) AS day, COUNT(DISTINCT iv.id) AS bills, COUNT(DISTINCT iv.id) AS bills_with_weight, COALESCE(SUM(il.weight_grams), 0) AS grams
            FROM invoice_lines il JOIN invoices iv ON iv.id = il.invoice_id
            WHERE il.line_type IN ('SELL_INVENTORY', 'SELL_OLD_GOLD', 'SELL_UNIDENTIFIED', 'SELL_RAFAYEA') AND iv.invoice_status = 'FINALIZED' AND iv.invoice_date >= %s
              AND NOT EXISTS (SELECT 1 FROM transaction_corrections c WHERE c.source_type = 'INVOICE' AND c.source_id = iv.id AND c.correction_type = 'FULL_REVERSAL')
            GROUP BY DATE(iv.invoice_date) ORDER BY day
            """, (since,))

    def opening_date(self):
        """The date of the owner's initial balance (the start of the new system), or None while it was not entered or below 067."""
        if not self.has_table("position_snapshots"):
            return None
        row = self._fetch_one("SELECT DATE(taken_at) AS day FROM position_snapshots WHERE snapshot_kind = 'OPENING' ORDER BY id LIMIT 1")
        return None if row is None else row["day"]

    def stock_min_levels(self):
        """The owner's minimum stock rules (migration 072) with the type name and karat, or None below 072."""
        if not self.has_table("stock_min_levels"):
            return None
        return self._fetch_all("SELECT t.name AS item_type, k.karat_value, l.min_pieces, l.min_grams FROM stock_min_levels l JOIN item_types t ON t.id = l.item_type_id "
                               "JOIN karats k ON k.id = l.karat_id WHERE l.is_active = TRUE ORDER BY t.name, k.karat_value DESC")

    def employees(self):
        return self._fetch_all("SELECT id, name FROM employees ORDER BY name, id")

    def factories(self):
        return self._fetch_all("SELECT id, name FROM factories ORDER BY name, id")

    # ------------------------------------------------------------------ gold movements (each source is its own ledger)
    def scrap_opening(self, start):
        """COUNTED Scrap per karat strictly before `start` (reference-only rows are not balance)."""
        return self._fetch_all(
            "SELECT m.karat_id, k.karat_value, COALESCE(SUM(m.weight_delta_grams), 0) AS grams FROM old_gold_movements m JOIN karats k ON k.id = m.karat_id "
            "WHERE m.balance_effect = 'COUNTED' AND m.weight_delta_grams IS NOT NULL AND m.occurred_at < %s GROUP BY m.karat_id, k.karat_value", (start,))

    def scrap_movements(self, start, end_exclusive):
        return self._fetch_all(
            """
            SELECT m.id, m.karat_id, k.karat_value, m.movement_code, m.weight_delta_grams AS grams, m.balance_effect, m.reference_type, m.reference_id, m.reference_code,
                   m.invoice_id, m.customer_id, m.occurred_at
            FROM old_gold_movements m JOIN karats k ON k.id = m.karat_id
            WHERE m.occurred_at >= %s AND m.occurred_at < %s ORDER BY m.occurred_at, m.id
            """, (start, end_exclusive))

    def piece_movements(self, start, end_exclusive):
        return self._fetch_all(
            """
            SELECT im.id, im.inventory_item_id AS item_id, t.code AS type_code, t.name AS type_name, im.from_inventory_status, im.to_inventory_status,
                   im.from_weight_grams, im.to_weight_grams, k.karat_value, im.reference_type, im.reference_id, im.reference_code, im.occurred_at
            FROM inventory_movements im
            JOIN inventory_movement_types t ON t.id = im.movement_type_id
            JOIN inventory_items ii ON ii.id = im.inventory_item_id
            JOIN karats k ON k.id = ii.karat_id
            WHERE im.occurred_at >= %s AND im.occurred_at < %s ORDER BY im.occurred_at, im.id
            """, (start, end_exclusive))

    def trip_gold_legs(self, start, end_exclusive):
        """The physical gold legs of the custody entries that move scrap between the shop and a market custody (ISSUE out, RETURN / ST_RET_MKT back), by entry date, per karat."""
        return self._fetch_all(
            f"""
            SELECT e.id AS entry_id, e.trip_id, e.entry_no, e.entry_kind, e.entry_date AS doc_date, k.karat_value, g.weight_grams, c.id AS reversal_id
            FROM market_trip_entry_gold g JOIN market_trip_entries e ON e.id = g.entry_id JOIN karats k ON k.id = g.karat_id {self._TRIP_REVERSAL}
            WHERE e.entry_kind IN ('ISSUE', 'RETURN', 'ST_RET_MKT') AND e.entry_date >= %s AND e.entry_date < %s ORDER BY e.entry_date, e.id
            """, (start, end_exclusive))

    def trip_gold_sales(self, start, end_exclusive):
        """The sales of custody gold (GOLD_SALE) by sale date: the agreed total price that entered the custody cash."""
        return self._fetch_all(
            f"""
            SELECT e.id AS entry_id, e.trip_id, e.entry_no, s.sale_date AS doc_date, s.total_price, s.weight_grams, c.id AS reversal_id
            FROM market_trip_gold_sales s JOIN market_trip_entries e ON e.id = s.entry_id {self._TRIP_REVERSAL}
            WHERE s.sale_date >= %s AND s.sale_date < %s ORDER BY s.sale_date, e.id
            """, (start, end_exclusive))

    def marketer_gold(self, end_exclusive):
        """Every marketer 21K gold movement created before `end_exclusive` (the entitlement ledger; opening and period are derived in the service)."""
        legs = self._fetch_one("SELECT COUNT(*) AS n FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'marketer_gold_movements' AND COLUMN_NAME = 'trip_entry_id'")
        if legs and int(legs["n"]):                                      # 058 added the BOOK trip legs; before it a leg cannot exist
            return self._fetch_all(
                """
                SELECT m.id, m.party_id, s.name AS party_name, m.movement_type, m.weight_delta, m.doc_kind, m.document_id, m.settlement_id, m.trip_entry_id, m.trip_entry_kind,
                       m.correction_id, m.created_at, te.trip_id AS trip_id, te.entry_no AS trip_entry_no
                FROM marketer_gold_movements m
                JOIN suppliers s ON s.id = m.party_id
                LEFT JOIN market_trip_entries te ON te.id = m.trip_entry_id
                WHERE m.created_at < %s ORDER BY m.created_at, m.id
                """, (end_exclusive,))
        return self._fetch_all(
            """
            SELECT m.id, m.party_id, s.name AS party_name, m.movement_type, m.weight_delta, m.doc_kind, m.document_id, m.settlement_id, NULL AS trip_entry_id, NULL AS trip_entry_kind,
                   m.correction_id, m.created_at, NULL AS trip_id, NULL AS trip_entry_no
            FROM marketer_gold_movements m JOIN suppliers s ON s.id = m.party_id
            WHERE m.created_at < %s ORDER BY m.created_at, m.id
            """, (end_exclusive,))

    # ------------------------------------------------------------------ customers
    def customer_rows(self):
        return self._fetch_all(
            "SELECT c.id, c.customer_code, c.name, c.mobile, c.is_active, "
            "COALESCE((SELECT SUM(t.amount_delta) FROM customer_transactions t WHERE t.customer_id = c.id), 0) AS balance FROM customers c ORDER BY c.name, c.id")

    def customer_open_ledger(self):
        """The ledger rows of every customer whose balance is not zero, with the customer and the invoice number of an invoice row (ONE statement; the service allocates the credits)."""
        return self._fetch_all(
            """
            SELECT t.id, t.customer_id, t.occurred_at, t.amount_delta, t.reference_type, t.reference_id, t.reference_code, iv.invoice_number,
                   c.name, c.customer_code, c.mobile, c.is_active
            FROM customer_transactions t
            JOIN customers c ON c.id = t.customer_id
            LEFT JOIN invoices iv ON t.reference_type = 'INVOICE' AND iv.id = t.reference_id
            WHERE t.customer_id IN (SELECT x.customer_id FROM customer_transactions x GROUP BY x.customer_id HAVING SUM(x.amount_delta) <> 0)
            ORDER BY c.name, c.id, t.occurred_at, t.id
            """)

    def customer_dead_cash(self):
        """Every Dead Cash write-off (a receivable the owner wrote off) with its customer and its reversal state (ONE statement; a reversed write-off stays listed)."""
        return self._fetch_all(
            """
            SELECT w.id, w.customer_id, c.name, c.customer_code, c.mobile, c.is_active, w.amount, w.reason, w.occurred_at, w.is_reversed, w.reversed_at
            FROM dead_cash_writeoffs w JOIN customers c ON c.id = w.customer_id
            ORDER BY w.occurred_at DESC, w.id DESC
            """)

    def customer_before(self, start):
        return self._fetch_all("SELECT customer_id, COALESCE(SUM(amount_delta), 0) AS total FROM customer_transactions WHERE occurred_at < %s GROUP BY customer_id", (start,))

    def customer_period(self, start, end_exclusive):
        """Period movements grouped by customer and by the document kind that wrote them (reference_type): the SAME ledger the statement reads."""
        return self._fetch_all(
            """
            SELECT customer_id, COALESCE(reference_type, 'UNKNOWN') AS reference_type, COUNT(*) AS n,
                   COALESCE(SUM(CASE WHEN amount_delta > 0 THEN amount_delta ELSE 0 END), 0) AS owed_up,
                   COALESCE(SUM(CASE WHEN amount_delta < 0 THEN amount_delta ELSE 0 END), 0) AS owed_down
            FROM customer_transactions WHERE occurred_at >= %s AND occurred_at < %s GROUP BY customer_id, COALESCE(reference_type, 'UNKNOWN')
            """, (start, end_exclusive))

    # ------------------------------------------------------------------ suppliers
    def supplier_rows(self):
        return self._fetch_all(
            "SELECT s.id, s.name, s.phone, s.is_active, s.is_supplier, s.is_intermediary, s.karat_id, k.karat_value FROM suppliers s LEFT JOIN karats k ON k.id = s.karat_id "
            "WHERE s.is_supplier ORDER BY s.name, s.id")

    def supplier_gold_before(self, start):
        return self._fetch_all("SELECT supplier_id, karat_id, COALESCE(SUM(weight_delta_grams), 0) AS grams FROM supplier_gold_movements WHERE occurred_at < %s GROUP BY supplier_id, karat_id", (start,))

    def supplier_gold_movements(self, start, end_exclusive):
        return self._fetch_all(
            """
            SELECT m.id, m.supplier_id, m.karat_id, k.karat_value, t.code AS type_code, t.name AS type_name, m.weight_delta_grams AS grams, m.source_type, m.source_id,
                   m.source_reference, m.description, m.occurred_at
            FROM supplier_gold_movements m JOIN supplier_gold_movement_types t ON t.id = m.movement_type_id JOIN karats k ON k.id = m.karat_id
            WHERE m.occurred_at >= %s AND m.occurred_at < %s ORDER BY m.occurred_at, m.id
            """, (start, end_exclusive))

    def supplier_making_before(self, start):
        return self._fetch_all("SELECT supplier_id, COALESCE(SUM(amount_delta), 0) AS amount FROM supplier_making_movements WHERE occurred_at < %s GROUP BY supplier_id", (start,))

    def supplier_making_movements(self, start, end_exclusive):
        return self._fetch_all(
            """
            SELECT m.id, m.supplier_id, t.code AS type_code, t.name AS type_name, m.amount_delta AS amount, m.source_type, m.source_id, m.source_reference, m.description, m.occurred_at
            FROM supplier_making_movements m JOIN supplier_making_movement_types t ON t.id = m.movement_type_id
            WHERE m.occurred_at >= %s AND m.occurred_at < %s ORDER BY m.occurred_at, m.id
            """, (start, end_exclusive))

    # ------------------------------------------------------------------ treasury (cash and bank accounts)
    def cash_accounts(self):
        return self._fetch_all("SELECT id, code, name, is_active FROM cash_accounts ORDER BY id")

    def bank_accounts(self):
        return self._fetch_all("SELECT id, code, name, bank_name, account_type, is_active FROM bank_accounts ORDER BY id")

    def cash_before(self, start):
        return self._fetch_all("SELECT cash_account_id AS account_id, COALESCE(SUM(amount_delta), 0) AS total FROM cash_movements WHERE occurred_at < %s GROUP BY cash_account_id", (start,))

    def bank_before(self, start):
        return self._fetch_all("SELECT bank_account_id AS account_id, COALESCE(SUM(amount_delta), 0) AS total FROM bank_movements WHERE occurred_at < %s GROUP BY bank_account_id", (start,))

    def cash_movements(self, start, end_exclusive):
        return self._fetch_all(
            """
            SELECT m.id, m.cash_account_id AS account_id, t.code AS type_code, t.name AS type_name, m.amount_delta AS amount, m.transfer_group_id, m.reference_type, m.reference_id,
                   m.reference_code, m.description, m.occurred_at
            FROM cash_movements m JOIN cash_movement_types t ON t.id = m.movement_type_id
            WHERE m.occurred_at >= %s AND m.occurred_at < %s ORDER BY m.occurred_at, m.id
            """, (start, end_exclusive))

    def cashflow_movements(self, start, end_exclusive, ledgers=("CASH", "BANK")):
        """Every cash / bank movement of the period with what the cash-flow report needs to name it: the category of a manual financial operation, and, for a reversal / correction
        movement, the source document type of the correction (and the category of a reversed manual operation). ONE statement per ledger, no row multiplication (each join is on a primary key)."""
        parts, params = [], []
        for ledger, movements, column, types in (("CASH", "cash_movements", "cash_account_id", "cash_movement_types"), ("BANK", "bank_movements", "bank_account_id", "bank_movement_types")):
            if ledger not in ledgers:
                continue
            parts.append(f"""
            SELECT '{ledger}' AS ledger, m.{column} AS account_id, t.code AS type_code, t.name AS type_name, m.amount_delta AS amount, m.occurred_at, m.transfer_group_id, m.reference_type, m.reference_id,
                   fo.category AS category, c.source_type AS correction_source, fo2.category AS corrected_category, fo2.operation_type AS corrected_operation_type
            FROM {movements} m JOIN {types} t ON t.id = m.movement_type_id
            LEFT JOIN financial_operations fo ON m.reference_type = 'FINANCIAL_OPERATION' AND fo.id = m.reference_id
            LEFT JOIN transaction_corrections c ON m.reference_type = 'TRANSACTION_CORRECTION' AND c.id = m.reference_id
            LEFT JOIN financial_operations fo2 ON c.source_type = 'FINANCIAL_OPERATION' AND fo2.id = c.source_id
            WHERE m.occurred_at >= %s AND m.occurred_at < %s""")
            params += [start, end_exclusive]
        return self._fetch_all(" UNION ALL ".join(parts), tuple(params)) if parts else []

    def bank_movements(self, start, end_exclusive):
        return self._fetch_all(
            """
            SELECT m.id, m.bank_account_id AS account_id, t.code AS type_code, t.name AS type_name, m.amount_delta AS amount, m.transfer_group_id, m.reference_type, m.reference_id,
                   m.reference_code, m.description, m.occurred_at
            FROM bank_movements m JOIN bank_movement_types t ON t.id = m.movement_type_id
            WHERE m.occurred_at >= %s AND m.occurred_at < %s ORDER BY m.occurred_at, m.id
            """, (start, end_exclusive))
