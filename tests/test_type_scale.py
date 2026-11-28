"""One type scale (owner 2026-11-28, base size 13): the Theme tokens hold the sizes and no QML file types a font size by hand. Static, no window."""
import re
import unittest
from pathlib import Path

QML = Path(__file__).resolve().parents[1] / "qml"
SCALE = {"fontPageTitle": 20, "fontSection": 15, "fontNumber": 22, "fontBodyStrong": 13, "fontBody": 13, "fontTableHeader": 12, "fontCaption": 11, "fontPriceHero": 34}
# the only literal sizes left: the big display figures of the home / price pages (read from a distance) — Main.qml
ALLOWED_LITERALS = {("Main.qml", 38), ("Main.qml", 40)}


class TypeScaleTests(unittest.TestCase):
    def test_theme_tokens_hold_the_agreed_scale(self):
        text = (QML / "Theme.qml").read_text(encoding="utf-8")
        for name, value in SCALE.items():
            match = re.search(rf"readonly property int {name}:\s*(\d+)", text)
            self.assertIsNotNone(match, name)
            self.assertEqual(int(match.group(1)), value, name)

    def test_no_qml_file_types_a_font_size_by_hand(self):
        found = []
        for path in sorted(QML.glob("*.qml")):
            for number in re.findall(r"pixelSize:[ \t]*(\d+)(?![\d.\w])", path.read_text(encoding="utf-8")):
                if (path.name, int(number)) not in ALLOWED_LITERALS:
                    found.append((path.name, int(number)))
        self.assertEqual(found, [], "use a theme.font* token instead of a hand-typed pixelSize")


if __name__ == "__main__":
    unittest.main()
