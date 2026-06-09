"""html-acroform op — add AcroForm widgets at placeholder positions in a PDF.

Finds ``[FIELD_xxxx]`` placeholders in an already-rendered PDF, redacts them, adds
text/checkbox widgets (detecting nearby font size), and pre-fills.

Entry point: ``add_acroform_fields(pdf_bytes, markers, field_values) -> bytes``
where ``markers`` is a list of dicts with the FieldMarker fields.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import List, Optional

import fitz  # PyMuPDF — AGPL; confined to this process

logger = logging.getLogger(__name__)


@dataclass
class FieldMarker:
    """Relocated from html_to_acroform_service.FieldMarker."""
    description: str
    field_type: str
    field_name: str
    marker_text: str
    placeholder_id: str


class _HtmlAcroFormBuilder:
    def add_acroform_fields(
        self,
        pdf_bytes: bytes,
        markers: List[FieldMarker],
        field_values: Optional[dict] = None,
    ) -> bytes:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        logger.info(f"Processing PDF with {len(doc)} pages")

        if field_values:
            logger.info(f"Pre-filling {len(field_values)} field values: {list(field_values.keys())[:5]}...")
        else:
            logger.info("No field_values provided for pre-filling")

        for page_num, page in enumerate(doc):
            for marker in markers:
                search_text = f"[{marker.placeholder_id}]"

                text_instances = page.search_for(search_text)

                if text_instances:
                    logger.info(f"Page {page_num + 1}: Found {len(text_instances)} instance(s) of {marker.placeholder_id}")

                for rect in text_instances:
                    prefill_value = None
                    if field_values:
                        prefill_value = field_values.get(marker.description)
                        if prefill_value is None and marker.description:
                            logger.debug(f"No value found for '{marker.description}', available keys: {list(field_values.keys())[:5]}...")

                    field_rect = fitz.Rect(rect)

                    if prefill_value and marker.field_type != 'checkbox':
                        value_str = str(prefill_value)
                        detected_fontsize = self._get_nearby_font_size(page, rect)
                        required_width = fitz.get_text_length(value_str, fontname="helv", fontsize=detected_fontsize)
                        required_width += 8  # Small padding
                        if required_width > field_rect.width:
                            field_rect.x1 = field_rect.x0 + required_width

                    redact_rect = fitz.Rect(rect.x0, rect.y0, field_rect.x1, rect.y1)
                    page.add_redact_annot(redact_rect, fill=(1, 1, 1))

                    if marker.field_type == 'checkbox':
                        self._add_checkbox_widget(page, field_rect, marker, prefill_value)
                    else:
                        self._add_text_widget(page, field_rect, marker, prefill_value)

            page.apply_redactions()

        return doc.tobytes()

    def _get_nearby_font_size(self, page, rect) -> float:
        default_size = 11.0

        try:
            blocks = page.get_text("dict", flags=fitz.TEXT_PRESERVE_WHITESPACE)["blocks"]

            nearby_sizes = []
            search_margin = 100

            expanded_rect = fitz.Rect(
                rect.x0 - search_margin,
                rect.y0 - search_margin,
                rect.x1 + search_margin,
                rect.y1 + search_margin,
            )

            for block in blocks:
                if block.get("type") != 0:
                    continue

                for line in block.get("lines", []):
                    line_rect = fitz.Rect(line["bbox"])

                    if expanded_rect.intersects(line_rect):
                        for span in line.get("spans", []):
                            size = span.get("size", 0)
                            text = span.get("text", "")
                            font = span.get("font", "").lower()

                            if size < 8:
                                continue
                            if "mono" in font or "courier" in font:
                                continue
                            if "[FIELD_" in text:
                                continue

                            if size > 0:
                                nearby_sizes.append(size)

            if nearby_sizes:
                from collections import Counter
                size_counts = Counter(round(s) for s in nearby_sizes)
                most_common_size = size_counts.most_common(1)[0][0]
                logger.info(f"Detected nearby font sizes: {set(round(s) for s in nearby_sizes)}, using most common: {most_common_size}")
                return float(most_common_size)

        except Exception as e:
            logger.warning(f"Could not detect font size: {e}")

        return default_size

    def _add_text_widget(self, page, rect, marker: FieldMarker, prefill_value: Optional[str] = None):
        detected_fontsize = self._get_nearby_font_size(page, rect)

        field_rect = fitz.Rect(rect)

        min_height = detected_fontsize * 1.4
        if field_rect.height < min_height:
            center_y = (field_rect.y0 + field_rect.y1) / 2
            field_rect.y0 = center_y - min_height / 2
            field_rect.y1 = center_y + min_height / 2

        logger.info(f"Field '{marker.description}': font={detected_fontsize}pt, rect={field_rect.width:.1f}x{field_rect.height:.1f}")

        widget = fitz.Widget()
        widget.field_type = fitz.PDF_WIDGET_TYPE_TEXT
        widget.field_name = marker.field_name
        widget.rect = field_rect

        widget.fill_color = None
        widget.border_color = None
        widget.border_width = 0
        widget.text_color = (0, 0, 0)
        widget.text_font = "helv"
        widget.text_fontsize = detected_fontsize

        widget.field_label = marker.description

        if prefill_value:
            widget.field_value = str(prefill_value)
        else:
            widget.field_value = ""

        page.add_widget(widget)

        if prefill_value:
            widget.update()

    def _add_checkbox_widget(self, page, rect, marker: FieldMarker, prefill_value: Optional[str] = None):
        size = min(rect.height, 10)
        checkbox_rect = fitz.Rect(
            rect.x0,
            rect.y0 + (rect.height - size) / 2,
            rect.x0 + size,
            rect.y0 + (rect.height - size) / 2 + size,
        )

        widget = fitz.Widget()
        widget.field_type = fitz.PDF_WIDGET_TYPE_CHECKBOX
        widget.field_name = marker.field_name
        widget.rect = checkbox_rect

        widget.fill_color = None
        widget.border_color = (0.6, 0.6, 0.6)
        widget.border_width = 0.5

        if prefill_value and str(prefill_value).lower() in ('true', 'yes', 'on', '1', 'checked'):
            widget.field_value = "Yes"
            logger.debug(f"Pre-checked checkbox '{marker.description}'")
        else:
            widget.field_value = "Off"

        page.add_widget(widget)


def add_acroform_fields(pdf_bytes: bytes, markers: list, field_values: Optional[dict] = None) -> bytes:
    """Add AcroForm widgets at placeholder positions in a rendered PDF."""
    marker_objs = [m if isinstance(m, FieldMarker) else FieldMarker(**m) for m in markers]
    return _HtmlAcroFormBuilder().add_acroform_fields(pdf_bytes, marker_objs, field_values)
