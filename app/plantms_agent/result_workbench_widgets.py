from __future__ import annotations

import json
import re
from typing import Any

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget


MONOISOTOPIC_MASS = {
    "C": 12.0,
    "H": 1.00782503223,
    "N": 14.00307400443,
    "O": 15.99491461957,
    "P": 30.97376199842,
    "S": 31.9720711744,
    "F": 18.99840316273,
    "Cl": 34.968852682,
    "Br": 78.9183376,
    "Na": 22.9897692820,
    "K": 38.9637064864,
}

ADDUCT_MASS_SHIFT = {
    "[M-H]-": -1.007276466621,
    "[M-2H]2-": -2.014552933242,
    "[M+HCOO]-": 44.998201,
    "[M+H]+": 1.007276466621,
    "[M+Na]+": 22.989218,
    "[M+K]+": 38.963158,
    "[M+NH4]+": 18.033823,
    "[M]+": -0.00054858,
}

ADDUCT_ABS_CHARGE = {"[M-2H]2-": 2}


def _number(row: dict[str, Any], *keys: str) -> float | None:
    for key in keys:
        value = row.get(key)
        if value in (None, ""):
            continue
        try:
            return float(value)
        except (TypeError, ValueError):
            continue
    return None


def _first_text(row: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = str(row.get(key, "") or "").strip()
        if value:
            return value
    return ""


def neutral_monoisotopic_mass(formula: str) -> float | None:
    """Return neutral monoisotopic mass for a strict elemental formula."""
    compact = re.sub(r"\s+", "", str(formula or ""))
    if not compact or any(token in compact for token in ("·", ".", "(", ")", "+", "-")):
        return None
    tokens = re.findall(r"([A-Z][a-z]?)(\d*)", compact)
    if not tokens or "".join(element + count for element, count in tokens) != compact:
        return None
    total = 0.0
    for element, count_text in tokens:
        mass = MONOISOTOPIC_MASS.get(element)
        if mass is None:
            return None
        total += mass * int(count_text or "1")
    return total


def theoretical_precursor_evidence(row: dict[str, Any]) -> dict[str, Any]:
    """Calculate formula/adduct theoretical m/z without substituting literature m/z."""
    observed = _number(row, "precursor_mz", "peak_ms2_precursor_mz", "peak_feature_mz", "peak_mz")
    formula = _first_text(
        row,
        "substance_literature_formula",
        "formula",
        "molecular_formula",
        "sirius_formula",
        "pubchem_formula",
    )
    adduct = _first_text(
        row,
        "substance_literature_adduct",
        "adduct",
        "peak_adduct",
        "formula_validation_adduct",
    )
    neutral = neutral_monoisotopic_mass(formula)
    if observed is None:
        return {"status": "missing_observed_mz", "formula": formula, "adduct": adduct}
    if neutral is None:
        return {"status": "missing_or_unparseable_formula", "formula": formula, "adduct": adduct}
    if adduct not in ADDUCT_MASS_SHIFT:
        return {"status": "missing_or_unsupported_adduct", "formula": formula, "adduct": adduct}
    theoretical = (neutral + ADDUCT_MASS_SHIFT[adduct]) / ADDUCT_ABS_CHARGE.get(adduct, 1)
    delta_da = observed - theoretical
    return {
        "status": "calculated",
        "formula": formula,
        "adduct": adduct,
        "observed_mz": observed,
        "theoretical_mz": theoretical,
        "delta_da": delta_da,
        "ppm_error": delta_da / theoretical * 1_000_000.0,
    }


def literature_precursor_difference(row: dict[str, Any]) -> dict[str, float] | None:
    observed = _number(row, "precursor_mz", "peak_ms2_precursor_mz", "peak_feature_mz", "peak_mz")
    reference = _number(row, "reference_precursor_mz", "substance_literature_reference_precursor_mz", "substance_literature_precursor_mz")
    if observed is None or reference is None or reference <= 0:
        return None
    delta_da = observed - reference
    return {
        "observed_mz": observed,
        "reference_mz": reference,
        "delta_da": delta_da,
        "ppm_difference": delta_da / reference * 1_000_000.0,
    }


def _fragment_pairs(raw: Any) -> list[tuple[float, float | None]]:
    text = str(raw or "").strip()
    if not text:
        return []
    pairs: list[tuple[float, float | None]] = []
    for token in re.split(r"[;,|/]\s*", text):
        numbers = re.findall(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", token)
        if not numbers:
            continue
        try:
            mz = float(numbers[0])
            intensity = float(numbers[1]) if len(numbers) > 1 and ":" in token else None
        except ValueError:
            continue
        pairs.append((mz, intensity))
    return pairs


def _trace_pairs(row: dict[str, Any]) -> list[tuple[float, float]]:
    raw = next(
        (
            row.get(key)
            for key in ("eic_trace", "eic_points", "trace_points", "eic_rt_intensity_pairs")
            if row.get(key) not in (None, "")
        ),
        None,
    )
    if raw is None:
        return []
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = None
        if parsed is not None:
            raw = parsed
    points: list[tuple[float, float]] = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                rt = item.get("rt_min", item.get("rt"))
                intensity = item.get("intensity", item.get("i"))
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                rt, intensity = item[0], item[1]
            else:
                continue
            try:
                points.append((float(rt), float(intensity)))
            except (TypeError, ValueError):
                continue
        return sorted(points)
    for token in re.split(r"[;|]\s*", str(raw)):
        values = re.findall(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", token)
        if len(values) < 2:
            continue
        try:
            points.append((float(values[0]), float(values[1])))
        except ValueError:
            continue
    return sorted(points)


def ms2_display_spectra(row):
    current = _fragment_pairs(row.get('all_ms2_fragments') if 'all_ms2_fragments' in row else
        row.get('top_ms2_fragments') or row.get('top3_ms2_fragments') or row.get('peak_top_ms2_fragments'))
    reference = _fragment_pairs(row.get('reference_fragments') or row.get('substance_literature_reference_fragments')
        or row.get('substance_literature_fragments'))
    return current,reference


class ScientificEvidencePlot(QWidget):
    """Compact evidence plot that never invents missing chromatographic data."""

    EIC = "eic"
    MS1 = "ms1"
    MS2 = "ms2"

    def __init__(self, mode: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        if mode not in {self.EIC, self.MS1, self.MS2}:
            raise ValueError(f"Unsupported plot mode: {mode}")
        self.mode = mode
        self.row: dict[str, Any] = {}
        self.setMinimumHeight(118 if mode == self.EIC else 108)
        self.setStyleSheet("background:#ffffff;border:1px solid #d8e0e4;border-radius:4px;")

    def sizeHint(self) -> QSize:
        return QSize(520, 180 if self.mode == self.EIC else 150)

    def set_result_row(self, row: dict[str, Any] | None) -> None:
        self.row = dict(row or {})
        self.update()

    def clear(self) -> None:
        self.set_result_row(None)

    def _colors(self) -> dict[str, QColor]:
        return {
            "text": QColor("#17262c"),
            "muted": QColor("#65757c"),
            "line": QColor("#d8e0e4"),
            "line_strong": QColor("#aebcc2"),
            "accent": QColor("#087f75"),
            "accent_soft": QColor(8, 127, 117, 24),
            "blue": QColor("#2d68d2"),
            "red": QColor("#b83a3a"),
            "theory": QColor("#147a56"),
            "warning": QColor("#b15c18"),
            "match": QColor("#147a56"),
        }

    def paintEvent(self, _event: Any) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        colors = self._colors()
        painter.fillRect(self.rect(), QColor("#ffffff"))
        painter.setPen(QPen(colors["line"]))
        painter.drawLine(0, 32, self.width(), 32)
        painter.setFont(QFont("Microsoft YaHei UI", 9, QFont.Weight.DemiBold))
        painter.setPen(colors["text"])
        title = {
            self.EIC: "EIC 与峰边界",
            self.MS1: "MS1 前体对照",
            self.MS2: "MS/MS 镜像比对",
        }[self.mode]
        painter.drawText(QRectF(10, 0, self.width() - 20, 32), Qt.AlignmentFlag.AlignVCenter, title)
        painter.setFont(QFont("Consolas", 7))
        painter.setPen(colors["muted"])
        painter.drawText(
            QRectF(110, 0, self.width() - 120, 32),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            self._meta_text(),
        )
        plot = QRectF(44, 44, max(40, self.width() - 58), max(38, self.height() - 66))
        self._draw_grid(painter, plot, colors)
        if not self.row:
            painter.setFont(QFont("Microsoft YaHei UI", 8))
            painter.setPen(colors["muted"])
            painter.drawText(plot, Qt.AlignmentFlag.AlignCenter, "选择候选后显示真实证据")
            return
        if self.mode == self.EIC:
            self._draw_eic(painter, plot, colors)
        elif self.mode == self.MS1:
            self._draw_ms1(painter, plot, colors)
        else:
            self._draw_ms2(painter, plot, colors)

    def _draw_grid(self, painter: QPainter, plot: QRectF, colors: dict[str, QColor]) -> None:
        painter.save()
        grid_pen = QPen(colors["line"])
        grid_pen.setStyle(Qt.PenStyle.DotLine)
        painter.setPen(grid_pen)
        for fraction in (0.25, 0.5, 0.75):
            y = plot.top() + plot.height() * fraction
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
        painter.setPen(QPen(colors["line_strong"]))
        painter.drawLine(plot.bottomLeft(), plot.bottomRight())
        painter.drawLine(plot.topLeft(), plot.bottomLeft())
        painter.restore()

    def _meta_text(self) -> str:
        if not self.row:
            return ""
        if self.mode == self.EIC:
            mz = _number(self.row, "precursor_mz", "peak_feature_mz", "peak_mz")
            start = _number(self.row, "peak_rt_start_min", "feature_rt_start_min", "rt_start_min")
            end = _number(self.row, "peak_rt_end_min", "feature_rt_end_min", "rt_end_min")
            if mz is not None and start is not None and end is not None:
                return f"m/z {mz:.5f} · RT {start:.3f}-{end:.3f} min"
        elif self.mode == self.MS1:
            theoretical = theoretical_precursor_evidence(self.row)
            literature = literature_precursor_difference(self.row)
            if theoretical.get("status") == "calculated":
                theory_text = f"理论误差 {float(theoretical['ppm_error']):+.2f} ppm"
            else:
                theory_text = "理论误差 不可计算"
            if literature is not None:
                return f"{theory_text} · 文献差 {literature['ppm_difference']:+.2f} ppm"
            return theory_text
        else:
            shared = str(self.row.get("substance_literature_shared_fragment_count", "") or "-")
            coverage = _number(self.row, "substance_literature_fragment_coverage")
            if coverage is not None:
                return f"共享 {shared} · 覆盖 {coverage:.0%}"
            return f"共享 {shared}"
        return "真实数据字段未完整载入"

    def _draw_eic(self, painter: QPainter, plot: QRectF, colors: dict[str, QColor]) -> None:
        trace = _trace_pairs(self.row)
        apex = (_number(self.row, 'eic_apex_rt_min') if self.row.get('eic_apex_verified')=='yes'
                else _number(self.row, 'peak_eic_apex_rt_min'))
        start = _number(self.row, "peak_rt_start_min", "feature_rt_start_min", "rt_start_min")
        end = _number(self.row, "peak_rt_end_min", "feature_rt_end_min", "rt_end_min")
        if apex is not None and start is not None and end is not None and not start<=apex<=end:
            apex = None
        known_rt = [value for value in (start, apex, end) if value is not None]
        if trace:
            known_rt.extend(point[0] for point in trace)
        if not known_rt:
            self._draw_center_note(painter, plot, colors, "没有可显示的 RT 字段")
            return
        low, high = min(known_rt), max(known_rt)
        span = max(high - low, 0.08)
        low -= span * 0.22
        high += span * 0.22

        def x_for(rt: float) -> float:
            return plot.left() + (rt - low) / max(high - low, 1e-9) * plot.width()

        if start is not None and end is not None:
            region = QRectF(x_for(start), plot.top(), max(2, x_for(end) - x_for(start)), plot.height())
            painter.fillRect(region, colors["accent_soft"])
            boundary_pen = QPen(colors["accent"])
            boundary_pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(boundary_pen)
            painter.drawLine(region.topLeft(), region.bottomLeft())
            painter.drawLine(region.topRight(), region.bottomRight())
        if apex is not None:
            apex_pen = QPen(colors["warning"])
            apex_pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(apex_pen)
            painter.drawLine(QPointF(x_for(apex), plot.top()), QPointF(x_for(apex), plot.bottom()))
        if trace:
            intensities = [point[1] for point in trace]
            maximum = max(intensities) or 1.0
            path = QPainterPath()
            for index, (rt, intensity) in enumerate(trace):
                point = QPointF(x_for(rt), plot.bottom() - intensity / maximum * plot.height() * 0.9)
                path.moveTo(point) if index == 0 else path.lineTo(point)
            painter.setPen(QPen(colors["accent"], 1.8))
            painter.drawPath(path)
        else:
            self._draw_center_note(painter, plot, colors, "峰区间已载入 · EIC 强度数组未保存")
        self._draw_axis_values(painter, plot, colors, low, high, "min")

    def _draw_ms1(self, painter: QPainter, plot: QRectF, colors: dict[str, QColor]) -> None:
        current = _number(self.row, "precursor_mz", "peak_ms2_precursor_mz", "peak_feature_mz", "peak_mz")
        reference = _number(self.row, "reference_precursor_mz", "substance_literature_reference_precursor_mz", "substance_literature_precursor_mz")
        theoretical_evidence = theoretical_precursor_evidence(self.row)
        theoretical = (
            float(theoretical_evidence["theoretical_mz"])
            if theoretical_evidence.get("status") == "calculated"
            else None
        )
        values = [value for value in (current, reference, theoretical) if value is not None]
        if not values:
            self._draw_center_note(painter, plot, colors, "没有可显示的 MS1 前体")
            return
        center = sum(values) / len(values)
        half_span = max(0.03, max(abs(value - center) for value in values) * 1.8)
        low, high = center - half_span, center + half_span

        def x_for(mz: float) -> float:
            return plot.left() + (mz - low) / max(high - low, 1e-9) * plot.width()

        painter.setFont(QFont("Consolas", 7))
        if current is not None:
            x = x_for(current)
            painter.setPen(QPen(colors["blue"], 2))
            painter.drawLine(QPointF(x, plot.bottom()), QPointF(x, plot.top() + 8))
            painter.setPen(colors["blue"])
            painter.drawText(QRectF(x - 55, plot.top(), 110, 14), Qt.AlignmentFlag.AlignHCenter, f"样品 {current:.5f}")
        if theoretical is not None:
            x = x_for(theoretical)
            painter.setPen(QPen(colors["theory"], 1.8))
            painter.drawLine(QPointF(x, plot.bottom()), QPointF(x, plot.top() + plot.height() * 0.36))
            painter.setPen(colors["theory"])
            painter.drawText(
                QRectF(x - 62, plot.top() + plot.height() * 0.36 - 14, 124, 14),
                Qt.AlignmentFlag.AlignHCenter,
                f"理论 {theoretical:.5f}",
            )
        if reference is not None:
            x = x_for(reference)
            painter.setPen(QPen(colors["red"], 1.7))
            painter.drawLine(QPointF(x, plot.bottom()), QPointF(x, plot.top() + plot.height() * 0.68))
            painter.setPen(colors["red"])
            painter.drawText(
                QRectF(x - 62, plot.top() + plot.height() * 0.68 - 14, 124, 14),
                Qt.AlignmentFlag.AlignHCenter,
                f"参考 {reference:.5f}",
            )
        self._draw_axis_values(painter, plot, colors, low, high, "m/z")

    def _draw_ms2(self, painter: QPainter, plot: QRectF, colors: dict[str, QColor]) -> None:
        current, reference = ms2_display_spectra(self.row)
        all_mz = [mz for mz, _ in current + reference]
        if not all_mz:
            self._draw_center_note(painter, plot, colors, "没有可显示的 MS2 碎片")
            return
        low = max(0.0, min(all_mz) - max(5.0, (max(all_mz) - min(all_mz)) * 0.08))
        high = max(all_mz) + max(5.0, (max(all_mz) - min(all_mz)) * 0.08)
        baseline = plot.center().y()
        painter.setPen(QPen(colors["line_strong"]))
        painter.drawLine(QPointF(plot.left(), baseline), QPointF(plot.right(), baseline))

        def x_for(mz: float) -> float:
            return plot.left() + (mz - low) / max(high - low, 1e-9) * plot.width()

        intensities = [intensity for _, intensity in current if intensity is not None]
        maximum = max(intensities) if intensities else 1.0
        ranked = sorted(current, key=lambda item: item[1] or 0.0, reverse=True)[:3]
        painter.setFont(QFont("Consolas", 7))
        for mz, intensity in current:
            height = ((intensity or maximum * 0.25) / maximum) * max(8.0, baseline - plot.top() - 7)
            x = x_for(mz)
            painter.setPen(QPen(colors["blue"], 1.4))
            painter.drawLine(QPointF(x, baseline), QPointF(x, baseline - height))
            if (mz, intensity) in ranked:
                painter.setPen(colors["blue"])
                painter.drawText(QRectF(x - 25, baseline - height - 13, 50, 12), Qt.AlignmentFlag.AlignHCenter, f"{mz:.3f}")
        for mz, _intensity in reference:
            x = x_for(mz)
            painter.setPen(QPen(colors["red"], 1.4))
            painter.drawLine(QPointF(x, baseline), QPointF(x, baseline + (plot.bottom() - baseline) * 0.58))
        painter.setPen(colors["muted"])
        painter.drawText(QRectF(plot.left() + 4, plot.bottom() - 14, plot.width() - 8, 12), Qt.AlignmentFlag.AlignRight, "参考仅显示 m/z 位置，未使用参考相对强度")
        self._draw_axis_values(painter, plot, colors, low, high, "m/z")

    def _draw_center_note(self, painter: QPainter, plot: QRectF, colors: dict[str, QColor], text: str) -> None:
        painter.setFont(QFont("Microsoft YaHei UI", 8))
        painter.setPen(colors["muted"])
        painter.drawText(plot.adjusted(8, 8, -8, -8), Qt.AlignmentFlag.AlignCenter, text)

    def _draw_axis_values(
        self,
        painter: QPainter,
        plot: QRectF,
        colors: dict[str, QColor],
        low: float,
        high: float,
        unit: str,
    ) -> None:
        painter.setFont(QFont("Consolas", 7))
        painter.setPen(colors["muted"])
        decimals = 3 if unit == "min" else 2
        painter.drawText(QRectF(plot.left() - 2, plot.bottom() + 3, 80, 14), f"{low:.{decimals}f}")
        painter.drawText(
            QRectF(plot.right() - 92, plot.bottom() + 3, 92, 14),
            Qt.AlignmentFlag.AlignRight,
            f"{high:.{decimals}f} {unit}",
        )
