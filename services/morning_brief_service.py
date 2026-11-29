"""Morning brief (owner 2026-11-29): the iPad home card with at most five risk signals and three public headlines. READ ONLY: nothing is written, nothing is ordered, no shop figure leaves the machine
(the only outbound call is the existing public news feed, which carries nothing about the shop).

The numbers come from the existing services (`DashboardService` snapshot, `GoldPositionService`, `InventoryRepository`) plus three small read queries of `DashboardRepository`; `morning_brief_rules`
turns them into signals. Every part runs in its own `try`: a part the user may not see, or one that fails, is simply left out (never a zero) and the others still answer. The actor is the AppSession user.
"""
from datetime import date
from decimal import Decimal
import logging

from repositories.dashboard_repository import DashboardRepository
from repositories.inventory_repository import InventoryRepository
from services import market_reading, morning_brief_rules as rules
from services.dashboard_service import DashboardService
from services.gold_position_service import GoldPositionService, read_transaction

logger = logging.getLogger("morning_brief")
HEADLINES = 3
CALM = "لا يوجد ما يستدعي الانتباه الآن"
FAILED = "تعذر إعداد الملخص الآن."
PARTIAL = "بعض أجزاء الملخص تعذر إعدادها الآن."


def _public_news():
    from services import gold_news
    return gold_news.shared().snapshot()


class MorningBriefService:
    def __init__(self, session, *, dashboard=DashboardService, position=GoldPositionService, transaction_factory=read_transaction, repository=DashboardRepository,
                 inventory=InventoryRepository, news=None):
        self._session = session
        self._dashboard, self._position = dashboard, position
        self._transaction, self._repository, self._inventory = transaction_factory, repository, inventory
        self._news = news or _public_news

    def _actor(self, expected_actor):
        actor = self._session.require_authenticated()
        if expected_actor is not None and not self._session.is_current(expected_actor):
            raise PermissionError("انتهت جلسة الدخول.")
        return actor

    def brief(self, *, _expected_actor=None):
        actor = self._actor(_expected_actor)
        failed = []

        def part(name, run, default=None):
            try:
                return run()
            except PermissionError:
                raise
            except Exception:
                logger.exception("morning brief: %s failed", name)
                failed.append(name)
                return default

        snap = part("dashboard", lambda: self._dashboard(self._session).today(_expected_actor=actor))
        candidates, offered = [], False
        if snap:
            week, position = self._price(snap)
            can_sales, can_stock = bool(snap.get("can_see_sales")), bool(snap.get("can_see_stock"))
            may_see_position = bool(part("permission", lambda: self._position(self._session).can_view(), False))
            total = part("position", lambda: self._total_eq21(actor)) if may_see_position else None
            offered = may_see_position or can_stock or bool(snap.get("can_see_balances"))                   # at least one part of the summary was permitted to this user
            candidates.append(rules.price_move_signal(week, total))
            if can_sales and can_stock:
                candidates += part("database", lambda: self._database_signals(snap, position, week), []) or []
            if can_stock:
                candidates.append(rules.count_signal("below_min", "تحت الحد الأدنى للمخزون", len(snap.get("below_min") or []), "inventory", 2, "payable"))
            if snap.get("can_see_balances") and snap.get("overdue"):
                candidates.append(rules.count_signal("overdue", "عملاء متأخرين في السداد", int(snap["overdue"].get("customers") or 0), "customers", 2, "payable"))
            if can_stock:
                dead = sum(int(r.get("pieces") or 0) for r in (snap.get("dead_stock") or {}).get("rows") or [])
                candidates.append(rules.count_signal("dead_stock", "مخزون راكد (قطع)", dead, "inventory", 3, "gold"))
        headlines = part("news", self._headlines, []) or []
        signals = rules.assemble(candidates)
        message = (FAILED if not signals else PARTIAL) if failed else CALM if offered and not signals else ""     # a part that did not run is never reported as "all calm"
        return {"signals": signals, "headlines": headlines, "message": message, "disclaimer": market_reading.DISCLAIMER}

    @staticmethod
    def _price(snap):
        """(the 21K SHOP_BUY move over 7 days in percent or None, the position inside the 90-day range or None) from the stored daily prices of the snapshot."""
        points = [(date.fromisoformat(str(r["day"])), Decimal(str(r["buy"]))) for r in snap.get("price_series") or []]
        stats = market_reading.stats(points)
        gold = (snap.get("readings") or {}).get("gold") or {}
        return (stats["week"] if stats else None), (gold.get("position") if gold.get("available") else None)

    def _total_eq21(self, actor):
        try:
            found = self._position(self._session).position(_expected_actor=actor)
        except PermissionError:                                    # the position right was taken away after login: this line is simply not offered (a stale session was already refused by the dashboard read)
            return None
        return Decimal(str(found["summary"]["total_eq21"]))

    def _database_signals(self, snap, price_position, week):
        with self._transaction() as connection:
            repository, inventory = self._repository(connection), self._inventory(connection)
            history = repository.sales_history_days()
            sold = {int(r["karat_value"]): Decimal(str(r["grams"])) for r in repository.sold_grams_by_karat(rules.COVER_WINDOW_DAYS)}
            last_out = {int(r["karat_value"]): (None if r["days"] is None else int(r["days"])) for r in repository.last_old_gold_out_days()}
            stock = {int(r["karat_value"]): Decimal(str(r["weight_grams"])) for r in inventory.get_stock_weight_by_karat()}
        scrap = {int(r["karat"]): Decimal(str(r["balance"])) for r in snap.get("old_gold") or []}
        return [*rules.stock_cover_signals(stock, sold, history), rules.idle_scrap_signal(scrap, last_out, price_position, week)]

    def _headlines(self):
        items = (self._news() or {}).get("items") or []
        return [{"title": str(i["title"]), "link": str(i["link"]), "time": str(i["time"])} for i in items[:HEADLINES]]
