"""«إقرار بيع مشغولات ذهبية» (owner 2026-12-14): a declaration the customer signs when the shop buys his gold
without its original invoice. White A5 PORTRAIT paper, fully drawn (frame, logo, text, table), filled from
the scrap lines of the invoice on screen. The national ID, the signatures and the ID-copy note stay for the pen.

Nothing is saved: the declaration is a paper the cashier prints on demand. The numbers come from the
invoice preview the service calculated (Decimal); this module only formats and draws them."""
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from app.formatting import whole
from services import bill_overlay

PAPER_W, PAPER_H = 148.0, 210.0                      # A5 portrait, mm
LOGO_IMAGE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "resources", "logo_color.png")
GOLD, INK, GRAY = "#8B6B2E", "#111111", "#666666"
KIND_TEXT = {"POUND": "جنيهات", "BAR": "سبائك"}
MIN_ROWS = 5
NOTHING_TEXT = "أضف الكسر أولاً حتى يُحسب، ثم اطبع الإقرار."


@dataclass(frozen=True)
class DeclarationRow:
    item: str
    weight: str
    price: str
    discount: str
    amount: str


@dataclass(frozen=True)
class Declaration:
    customer_name: str
    date_text: str
    rows: tuple
    total: str
    total_exact: Decimal


def _dec(value):
    return Decimal(str(value if value not in (None, "") else "0"))


def _rate(value):
    number = _dec(value)
    return f"{number:,.0f}" if number == number.to_integral_value() else f"{number:,.2f}"


def declaration_data(customer_name, when, old_lines, preview_lines, typed_total=None):
    """old_lines: the invoice's scrap lines (karat, weight, scrap_kind); preview_lines: the service's
    calculated old_gold_lines in the same order. `typed_total`: the amount the cashier typed (owner 2026-12-14); when
    positive it is printed as the total exactly as typed, the rows stay the calculated lines.
    Raises ValueError when there is nothing calculated."""
    if not old_lines or len(preview_lines or []) != len(old_lines):
        raise ValueError(NOTHING_TEXT)
    rows, total = [], Decimal("0")
    for line, calc in zip(old_lines, preview_lines):
        kind = KIND_TEXT.get(line.get("scrap_kind") or "", "كسر")
        gross, discount, amount = _dec(calc.get("gross_total")), _dec(calc.get("discount_amount")), _dec(calc.get("line_total"))
        percent = "—"
        if discount > 0 and gross > 0:
            value = (discount * 100 / gross).quantize(Decimal("0.01"))
            percent = f"{value.normalize():f}%"
        rows.append(DeclarationRow(item=f"{kind} عيار {line.get('karat')}", weight=f"{_dec(line.get('weight')):.2f}",
                                   price=_rate(calc.get("gold_price_per_gram")), discount=percent, amount=whole(amount)))
        total += amount
    if typed_total is not None and Decimal(typed_total) > 0:
        total = Decimal(typed_total)
        total_text = _rate(total)
    else:
        total_text = whole(total)
    return Declaration(customer_name=(customer_name or "").strip(), date_text=when.strftime("%d-%m-%Y"),
                       rows=tuple(rows), total=total_text, total_exact=total)


# ------------------------------------------------------------------ drawing (millimetres on the page)

def paint(painter, data, dots_per_mm):
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QFont, QImage, QPen

    bill_overlay.ensure_fonts()
    k = dots_per_mm

    def r(x0, y0, x1, y1):
        return QRectF(x0 * k, y0 * k, (x1 - x0) * k, (y1 - y0) * k)

    def font(pt, bold=False):
        f = QFont(bill_overlay.FONT_FAMILY)
        f.setPixelSize(max(1, round(pt * 25.4 / 72 * k)))
        f.setBold(bold)
        return f

    def pen(color, width_mm, style=Qt.SolidLine):
        p = QPen(QColor(color))
        p.setWidthF(width_mm * k)
        p.setStyle(style)
        return p

    def text(x0, y0, x1, y1, value, pt, bold=False, color=INK, align=Qt.AlignRight):
        painter.setFont(font(pt, bold))
        painter.setPen(QColor(color))
        painter.drawText(r(x0, y0, x1, y1), int(align | Qt.AlignVCenter | Qt.TextWordWrap), value)

    def line(x0, y0, x1, y1, color=GOLD, width=0.35, style=Qt.SolidLine):
        painter.setPen(pen(color, width, style))
        painter.drawLine(QPointF(x0 * k, y0 * k), QPointF(x1 * k, y1 * k))

    painter.save()
    painter.setRenderHint(painter.RenderHint.Antialiasing)
    painter.fillRect(r(0, 0, PAPER_W, PAPER_H), QColor("white"))

    # double frame
    painter.setBrush(Qt.NoBrush)
    painter.setPen(pen(INK, 0.9))
    painter.drawRect(r(6, 6, PAPER_W - 6, PAPER_H - 6))
    painter.setPen(pen(GOLD, 0.35))
    painter.drawRect(r(8, 8, PAPER_W - 8, PAPER_H - 8))
    L, R = 13.0, PAPER_W - 13.0

    # header: logo, name, line
    logo = QImage(LOGO_IMAGE)
    if not logo.isNull():
        h = 14.0
        w = h * logo.width() / max(1, logo.height())
        painter.drawImage(r((PAPER_W - w) / 2, 11, (PAPER_W + w) / 2, 11 + h), logo)
    text(L, 25, R, 33, "مجوهرات ماس", 17, True, align=Qt.AlignHCenter)
    text(L, 32.5, R, 36.5, "M a s G o l d", 7, color=GOLD, align=Qt.AlignHCenter)
    line(L, 38, R, 38, width=0.4)
    text(L, 40, R, 49, "إقرار بيع مشغولات ذهبية", 16, True, color=GOLD, align=Qt.AlignHCenter)

    # the three filled fields: value on the dotted line, label on the right
    y = 51.0
    for label, value in (("أقرّ أنا السيد /", data.customer_name), ("وأحمل بطاقة رقم قومي /", ""),
                         ("بتاريخ /", data.date_text)):
        label_w = 4 + len(label) * 1.5
        text(R - label_w, y, R, y + 6.5, label, 10, True)
        line(L, y + 5.6, R - label_w - 1, y + 5.6, color=GRAY, width=0.2, style=Qt.DotLine)
        if value:
            text(L, y, R - label_w - 2, y + 5.5, value, 10.5, True)
        y += 8.0

    text(L, y, R, y + 12, "بأنني أبيع هذه المشغولات الذهبية بموجب هذا الإقرار لفقدان الفاتورة، وأنا مسؤول عنها كامل "
                         "المسؤولية أمام الجهات المختصة، ولا تقع أي مسؤولية قانونية على المحل أو المشتري، وهذا إقرار مني بذلك.",
         8.6, True)
    y += 14.0

    # table: right-to-left columns  الصنف | الوزن | سعر اليوم | نسبة الخصم | إجمالي المبلغ
    widths = (40.0, 18.0, 22.0, 20.0, 22.0)
    heads = ("الصنف", "الوزن", "سعر اليوم", "نسبة الخصم", "إجمالي المبلغ")
    xs, x = [], R
    for w in widths:
        xs.append((x - w, x))
        x -= w
    rows = list(data.rows) + [None] * max(0, MIN_ROWS - len(data.rows))
    space = 150.0 - y - 7.0                           # the table never pushes the pledges off the page
    row_h = min(6.6, space / (len(rows) + 2))
    body_pt = 9.0 if row_h >= 6 else max(6.5, row_h * 1.35)
    top = y
    painter.setPen(pen(GOLD, 0.35))
    painter.drawRect(r(xs[-1][0], top, R, top + row_h * (len(rows) + 2)))
    for i, (x0, x1) in enumerate(xs):
        text(x0 + 1, y, x1 - 1, y + row_h, heads[i], body_pt, True, align=Qt.AlignHCenter)
    for row in rows:
        y += row_h
        line(xs[-1][0], y, R, y, width=0.25)
        if row is not None:
            values = (row.item, row.weight, row.price, row.discount, row.amount)
            for i, (x0, x1) in enumerate(xs):
                text(x0 + 1, y, x1 - 1, y + row_h, values[i], body_pt, i == 4, align=Qt.AlignHCenter)
    y += row_h
    line(xs[-1][0], y, R, y, width=0.25)
    text(xs[-1][1] + 2, y, R - 2, y + row_h, "الإجمالي", body_pt + 0.5, True)
    text(xs[-1][0] + 1, y, xs[-1][1] - 1, y + row_h, data.total, body_pt + 0.5, True, align=Qt.AlignHCenter)
    for x0, _ in xs[:-1]:
        line(x0, top, x0, y, width=0.25)
    line(xs[-1][1], y, xs[-1][1], y + row_h, width=0.25)
    y += row_h + 4

    # pledges, signatures, footer
    text(L, y, R, y + 6, "أقرّ وأتعهد بالآتي:", 10.5, True)
    text(L, y + 6.5, R, y + 11.5, "١ ـ أن هذه المصوغات ملك خالص لي ولا نزاع عليها.", 9.2)
    text(L, y + 11.5, R, y + 16.5, "٢ ـ أنني مخوَّل ببيعها بصفة قانونية.", 9.2)
    sig = max(y + 22, 168.0)
    text(PAPER_W / 2 + 4, sig, R - 6, sig + 6, "توقيع البائع", 10.5, True, align=Qt.AlignHCenter)
    text(L + 6, sig, PAPER_W / 2 - 4, sig + 6, "توقيع ممثل المحل", 10.5, True, align=Qt.AlignHCenter)
    line(PAPER_W / 2 + 8, sig + 16, R - 10, sig + 16, color=GRAY, width=0.2, style=Qt.DotLine)
    line(L + 10, sig + 16, PAPER_W / 2 - 8, sig + 16, color=GRAY, width=0.2, style=Qt.DotLine)
    line(L, PAPER_H - 20, R, PAPER_H - 20, width=0.4)
    text(L, PAPER_H - 19, R, PAPER_H - 12, "مرفق بالإقرار صورة بطاقة البائع", 9.5, True, align=Qt.AlignHCenter)
    painter.restore()


def configure_printer(printer, name):
    """The Bill printer with WHITE A5 portrait paper. (ok, message)."""
    from PySide6.QtGui import QPageLayout, QPageSize

    printer.setPrinterName(name)
    if printer.printerName() != name:
        return False, f"طابعة الفواتير '{name}' غير متاحة حالياً."
    printer.setFullPage(True)
    printer.setPageSize(QPageSize(QPageSize.A5))
    printer.setPageOrientation(QPageLayout.Portrait)
    layout = printer.pageLayout()
    if layout.pageSize().id() != QPageSize.A5 or layout.orientation() != QPageLayout.Portrait:
        return False, "طابعة الفواتير لم تقبل ورق A5 طولي. لم تتم الطباعة."
    return True, ""


def write_pdf(data, path=None):
    from PySide6.QtCore import QMarginsF
    from PySide6.QtGui import QPageLayout, QPageSize, QPainter
    from PySide6.QtPrintSupport import QPrinter

    path = path or os.path.join(tempfile.gettempdir(), f"declaration_{datetime.now():%Y%m%d_%H%M%S_%f}.pdf")
    printer = QPrinter(QPrinter.HighResolution)
    printer.setOutputFormat(QPrinter.PdfFormat)
    printer.setOutputFileName(path)
    printer.setFullPage(True)
    printer.setPageLayout(QPageLayout(QPageSize(QPageSize.A5), QPageLayout.Portrait, QMarginsF(0, 0, 0, 0),
                                      QPageLayout.Millimeter))
    painter = QPainter(printer)
    try:
        paint(painter, data, printer.resolution() / 25.4)
    finally:
        painter.end()
    return path
