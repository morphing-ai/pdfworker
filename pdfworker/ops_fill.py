"""fill op — fitz-based PDF stamping (coordinate text + checkbox drawing).

Runs the fitz drawing in this separate process so callers stay at arm's length.

Entry point: ``fill(pdf_bytes, spec) -> bytes`` where spec carries fields,
user_values, checkbox_style, and debug_mode.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Tuple

import fitz  # PyMuPDF — AGPL; confined to this process

logger = logging.getLogger(__name__)


# Shared coordinate helpers (relocated verbatim — see _geometry.py)
from ._geometry import group_fields_by_page, visual_bbox_to_pdf_rect  # noqa: E402


# ── PDF filling (sync core) ─────────────────────────────────────────────────────

class PDFFillingService:
    """Coordinate-based PDF form filler (fitz). Relocated verbatim."""

    MIN_FONT_SIZE = 10.0
    MAX_FONT_SIZE = 16.0
    DEFAULT_FONT_SIZE = 12.0
    TEXT_LEFT_MARGIN = 2.0
    BBOX_WIDTH_FACTOR = 0.95
    BBOX_HEIGHT_FACTOR = 0.8
    CHAR_WIDTH_RATIO = 0.6

    def __init__(self):
        self.default_font = "helv"
        self.default_color = (0, 0, 0)
        self.checkbox_styles = {
            "checkmark": self._draw_checkmark,
            "x": self._draw_x,
            "filled_square": self._draw_filled_square,
        }

    def _calculate_font_size(self, text: str, width: float, height: float) -> float:
        if not text or len(text) == 0:
            return self.DEFAULT_FONT_SIZE
        font_size = self.DEFAULT_FONT_SIZE
        available_width = width * self.BBOX_WIDTH_FACTOR
        available_height = height * self.BBOX_HEIGHT_FACTOR
        estimated_text_width = len(text) * self.CHAR_WIDTH_RATIO * font_size
        if estimated_text_width > available_width:
            font_size = available_width / (len(text) * self.CHAR_WIDTH_RATIO)
        if font_size > available_height:
            font_size = available_height
        font_size = max(self.MIN_FONT_SIZE, min(font_size, self.MAX_FONT_SIZE))
        return font_size

    def _validate_bounds(self, x: float, y: float, page_width: float, page_height: float, field_label: str) -> bool:
        if x < 0 or x > page_width or y < 0 or y > page_height:
            logger.warning(
                f"Field '{field_label}' has out-of-bounds coordinates: "
                f"({x:.1f}, {y:.1f}) on page {page_width:.1f}x{page_height:.1f}"
            )
            return False
        return True

    def fill_pdf_sync(
        self,
        pdf_content: bytes,
        fields: List[Dict[str, Any]],
        user_values: Dict[str, Any],
        checkbox_style: str = "checkmark",
        debug_mode: bool = False,
    ) -> bytes:
        """Synchronous PDF filling implementation."""
        logger.info(f"Filling PDF with {len(user_values)} user values (debug={debug_mode})")

        try:
            doc = fitz.open(stream=pdf_content, filetype="pdf")
        except Exception as e:
            logger.error(f"Failed to open PDF: {e}")
            raise ValueError(f"Cannot open PDF: {str(e)}")

        if doc.is_encrypted:
            success = doc.authenticate("")
            if not success:
                doc.close()
                raise ValueError("PDF is password-protected and cannot be filled")

        try:
            fields_by_page = self._group_fields_by_page(fields)
            logger.debug(f"Processing {len(fields_by_page)} pages with fields")

            for page_num, page_fields in fields_by_page.items():
                if page_num < 1 or page_num > len(doc):
                    logger.warning(f"Invalid page number {page_num}, skipping")
                    continue

                page = doc[page_num - 1]
                pdf_rect = page.rect
                logger.debug(f"Page {page_num} - PDF dimensions: {pdf_rect.width:.0f}x{pdf_rect.height:.0f}pts")
                logger.debug(f"Processing {len(page_fields)} fields on page {page_num}")

                for field in page_fields:
                    self._fill_field(page, field, user_values, checkbox_style)

                if debug_mode:
                    self._add_debug_markers(page, pdf_rect.width, pdf_rect.height, page.rotation)

            filled_pdf_bytes = doc.tobytes()
            logger.info(f"Successfully filled PDF ({len(filled_pdf_bytes)} bytes)")
            return filled_pdf_bytes

        except Exception as e:
            logger.error(f"Error filling PDF: {e}", exc_info=True)
            raise RuntimeError(f"PDF filling failed: {str(e)}")
        finally:
            doc.close()

    def _fill_field(self, page, field, user_values, checkbox_style) -> None:
        field_label = field.get('field_label')
        field_type = field.get('field_type')
        if not field_label or field_label not in user_values:
            return
        user_value = user_values[field_label]
        if field_type in ('key_value_pair', 'text', 'signature', 'date', 'number'):
            self._insert_text_field(page, field, str(user_value))
        elif field_type in ('selection_mark', 'checkbox'):
            is_checked = self._parse_checkbox_value(user_value)
            if is_checked:
                self._insert_checkbox(page, field, checkbox_style)

    def _insert_text_field(self, page, field, text: str) -> None:
        bounding_box = field.get('bounding_box')
        page_width = field.get('page_width')
        page_height = field.get('page_height')
        page_rotation = field.get('page_rotation', 0)
        field_label = field.get('field_label', 'unknown')

        logger.debug(f"Inserting text for field '{field_label}': '{text}' (rotation={page_rotation}°)")

        if not bounding_box or not page_width or not page_height:
            logger.warning(f"Missing coordinates for field '{field_label}', skipping")
            return

        x = bounding_box['x']
        y = bounding_box['y']
        width = bounding_box['width']
        height = bounding_box['height']

        font_size = self._calculate_font_size(text, width, height)
        logger.debug(f"  Calculated font size: {font_size:.1f}pt for bbox {width:.1f}x{height:.1f}")

        visual_x = x + self.TEXT_LEFT_MARGIN
        visual_y = y + font_size

        if not self._validate_bounds(visual_x, visual_y, page_width, page_height, field_label):
            return

        rect = page.rect
        if page_rotation == 270:
            text_x = rect.height - visual_y
            text_y = visual_x
            text_rotation = -90
        elif page_rotation == 90:
            text_x = visual_y
            text_y = rect.width - visual_x
            text_rotation = 90
        elif page_rotation == 180:
            text_x = rect.width - visual_x
            text_y = rect.height - visual_y
            text_rotation = 180
        else:
            text_x = visual_x
            text_y = visual_y
            text_rotation = 0

        logger.debug(f"  Transformed: ({visual_x:.1f}, {visual_y:.1f}) → ({text_x:.1f}, {text_y:.1f}) rot={text_rotation}°")

        try:
            page.insert_text(
                (text_x, text_y),
                text,
                fontsize=font_size,
                fontname=self.default_font,
                color=self.default_color,
                rotate=text_rotation,
            )
            logger.info(f"✓ Inserted text for field '{field_label}'")
        except Exception as e:
            logger.error(f"Failed to insert text for field '{field_label}': {e}")

    def _insert_checkbox(self, page, field, style: str) -> None:
        bounding_box = field.get('bounding_box')
        page_width = field.get('page_width')
        page_height = field.get('page_height')
        page_rotation = field.get('page_rotation', 0)

        if not bounding_box or not page_width or not page_height:
            logger.warning(f"Missing coordinates for checkbox field {field.get('field_label')}")
            return

        rect = visual_bbox_to_pdf_rect(bounding_box, page_width, page_height, page_rotation)
        draw_func = self.checkbox_styles.get(style, self._draw_checkmark)
        try:
            draw_func(page, rect)
        except Exception as e:
            logger.error(f"Failed to draw checkbox for field '{field.get('field_label')}': {e}")

    def _draw_checkmark(self, page, rect) -> None:
        x0, y0, x1, y1 = rect
        points = [
            (x0 + rect.width * 0.2, y0 + rect.height * 0.5),
            (x0 + rect.width * 0.4, y0 + rect.height * 0.7),
            (x0 + rect.width * 0.8, y0 + rect.height * 0.3),
        ]
        page.draw_polyline(points, color=self.default_color, width=2, overlay=True)

    def _draw_x(self, page, rect) -> None:
        page.draw_line((rect.x0, rect.y0), (rect.x1, rect.y1), color=self.default_color, width=2, overlay=True)
        page.draw_line((rect.x0, rect.y1), (rect.x1, rect.y0), color=self.default_color, width=2, overlay=True)

    def _draw_filled_square(self, page, rect) -> None:
        page.draw_rect(rect, color=self.default_color, fill=self.default_color, overlay=True)

    def _parse_checkbox_value(self, value: Any) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return value != 0
        if isinstance(value, str):
            return value.lower().strip() in ('true', 'yes', '1', 'checked', 'selected', 'on')
        return bool(value)

    def _add_debug_markers(self, page, page_width: float, page_height: float, rotation: int) -> None:
        red = (1, 0, 0)
        font_size = 14
        font_name = "helv"
        rect = page.rect

        margin_top = 30
        margin_bottom = 40
        text_width_estimate = 100

        visual_corners = {
            "TL": (15, margin_top),
            "TR": (rect.width - text_width_estimate, margin_top),
            "BL": (15, rect.height - margin_bottom),
            "BR": (rect.width - text_width_estimate, rect.height - margin_bottom),
        }

        if rotation == 270:
            text_rotation = -90
        elif rotation == 90:
            text_rotation = 90
        elif rotation == 180:
            text_rotation = 180
        else:
            text_rotation = 0

        for label, (visual_x, visual_y) in visual_corners.items():
            if rotation == 270:
                x = rect.height - visual_y
                y = visual_x
            elif rotation == 90:
                x = visual_y
                y = rect.width - visual_x
            elif rotation == 180:
                x = rect.width - visual_x
                y = rect.height - visual_y
            else:
                x = visual_x
                y = visual_y

            text = f"{label} ({visual_x:.0f}, {visual_y:.0f})"
            try:
                page.insert_text(
                    (x, y), text, fontsize=font_size, fontname=font_name,
                    color=red, rotate=text_rotation, overlay=True,
                )
                logger.debug(f"Added debug marker {label} at ({x:.0f}, {y:.0f})")
            except Exception as e:
                logger.warning(f"Failed to add debug marker {label}: {e}")

        info_text = (
            f"PDF: {page_width:.0f}x{page_height:.0f} (pre-rot) | "
            f"Visual: {rect.width:.0f}x{rect.height:.0f} | "
            f"Rotation: {rotation}°"
        )
        visual_info_x = rect.width / 2 - 150
        visual_info_y = 10

        if rotation == 270:
            info_x = rect.height - visual_info_y
            info_y = visual_info_x
        elif rotation == 90:
            info_x = visual_info_y
            info_y = rect.width - visual_info_x
        elif rotation == 180:
            info_x = rect.width - visual_info_x
            info_y = rect.height - visual_info_y
        else:
            info_x = visual_info_x
            info_y = visual_info_y

        try:
            page.insert_text(
                (info_x, info_y), info_text, fontsize=10, fontname=font_name,
                color=red, rotate=text_rotation,
            )
        except Exception as e:
            logger.warning(f"Failed to add top debug info: {e}")

    def _group_fields_by_page(self, fields: List[Dict[str, Any]]) -> Dict[int, List[Dict[str, Any]]]:
        return group_fields_by_page(fields)


def fill(pdf_bytes: bytes, spec: Dict[str, Any]) -> bytes:
    """Fill a PDF from a JSON spec (fields / user_values / checkbox_style / debug_mode)."""
    service = PDFFillingService()
    return service.fill_pdf_sync(
        pdf_bytes,
        spec.get("fields", []),
        spec.get("user_values", {}),
        spec.get("checkbox_style", "checkmark"),
        bool(spec.get("debug_mode", False)),
    )
