"""Single-node defaults. All mutable data lives below Settings.data."""

from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    data: Path = ROOT / "var"
    host: str = "127.0.0.1"
    port: int = 8780
    web_dir: Path = ROOT / "web"
    examples_dir: Path = ROOT / "examples"
    trials_dir: Path = ROOT / "qa" / "mixed_500"


def _preset(name, width, height, material, thickness, margin, gap, nesting, price):
    return dict(name=name, width=width, height=height, sheets=1, material=material,
                thickness_mm=thickness, margin=margin, gap=gap,
                allow_hole_nesting=nesting, unit_price_m2=price)


DEFAULT_PRESETS = (
    _preset("标准工业整板", 2440, 1220, "Q235 碳钢", 2.0, 8, 2, True, 165),
    _preset("大幅面激光板", 3000, 1500, "304 不锈钢", 1.5, 10, 2, True, 290),
    _preset("铝合金板材", 2440, 1220, "6061 铝合金", 3.0, 8, 2, True, 240),
    _preset("亚克力/木板", 1220, 2440, "亚克力板", 5.0, 6, 3, False, 130),
    _preset("A4 照片拼版", 210, 297, "相纸", 0.3, 5, 2, False, 12),
    _preset("A3 印前拼版", 297, 420, "铜版纸", 0.3, 5, 2, False, 20),
)
