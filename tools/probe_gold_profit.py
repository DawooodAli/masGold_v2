r"""READ ONLY: where did the money in the gold-profit report come from? Only SELECTs inside a READ ONLY transaction, rolled back. Prints no credentials.
Run:  .venv\Scripts\python.exe -B tools\probe_gold_profit.py [FROM] [TO]     (dates YYYY-MM-DD, default 2026-11-09 and 2026-11-30)"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent if Path(__file__).parent.name == "tools" else Path(r"c:\Users\masjewelery\PycharmProjects\masGold_v2")
os.environ.setdefault("MASGOLD_ENV_FILE", ".env.production")
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")
from config.database_config import DatabaseConfig  # noqa: E402
from database.connection import DatabaseConnection  # noqa: E402

START = sys.argv[1] if len(sys.argv) > 1 else "2026-11-09"
END = sys.argv[2] if len(sys.argv) > 2 else "2026-11-30"
cfg = DatabaseConfig.from_env()
assert cfg.database in ("masgold_prod", "masgold_v2") and cfg.host in ("127.0.0.1", "localhost"), cfg.database
conn = DatabaseConnection(cfg).connect()
cur = conn.cursor(dictionary=True)
cur.execute("SET SESSION TRANSACTION READ ONLY")
cur.execute("SELECT DATABASE() AS db")
print("database:", cur.fetchone()["db"], "| period:", START, "->", END)


def show(title, sql, args=()):
    print("\n==", title)
    try:
        cur.execute(sql, args)
        for r in cur.fetchall():
            print({k: (str(v) if v is not None else None) for k, v in r.items()})
    except Exception as exc:                                   # a table of an older schema level: say so, go on
        print("  (skipped:", str(exc)[:120], ")")


show("1) stocktaking sheets of the period", """SELECT id, snapshot_kind, taken_at, gold_shop_eq21 shop, gold_custody_eq21 custody, gold_suppliers_eq21 suppliers, gold_total_eq21 gold,
       cash_egp, bank_egp, owed_customers_egp oc, owed_suppliers_egp os, owed_marketer_egp om FROM position_snapshots WHERE taken_at >= %s - INTERVAL 1 DAY AND taken_at < %s ORDER BY taken_at, id""", (START, END))
show("2) CASH movements of the period by type (net EGP)", """SELECT t.code, m.reference_type, COUNT(*) n, SUM(m.amount_delta) net FROM cash_movements m JOIN cash_movement_types t ON t.id = m.movement_type_id
       WHERE m.occurred_at >= %s AND m.occurred_at < %s GROUP BY t.code, m.reference_type ORDER BY ABS(SUM(m.amount_delta)) DESC""", (START, END))
show("3) BANK / wallet movements of the period by type (net EGP)", """SELECT t.code, m.reference_type, COUNT(*) n, SUM(m.amount_delta) net FROM bank_movements m JOIN bank_movement_types t ON t.id = m.movement_type_id
       WHERE m.occurred_at >= %s AND m.occurred_at < %s GROUP BY t.code, m.reference_type ORDER BY ABS(SUM(m.amount_delta)) DESC""", (START, END))
show("4) debts the shop owes NOW (customers credit / supplier making / marketer negative)", """SELECT
       (SELECT COALESCE(-SUM(CASE WHEN balance < 0 THEN balance END), 0) FROM vw_customer_balances) AS customers,
       (SELECT COALESCE(SUM(amount_delta), 0) FROM supplier_making_movements) AS suppliers_making""")
show("5) supplier gold ledger of the period by karat (grams, positive = the shop owes the supplier)", """SELECT k.karat_value, COUNT(*) n, SUM(m.weight_delta_grams) grams FROM supplier_gold_movements m JOIN karats k ON k.id = m.karat_id
       WHERE m.occurred_at >= %s AND m.occurred_at < %s GROUP BY k.karat_value""", (START, END))
conn.rollback()
conn.close()
