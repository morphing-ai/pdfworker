"""acroform op — fitz AcroForm widget creation.

Adds interactive (transparent) text/checkbox widgets to an existing PDF at
explicit field rectangles.

Entry point: ``create_acroform(pdf_bytes, fields) -> bytes``.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List
from uuid import uuid4

import fitz  # PyMuPDF — AGPL; confined to this process

from ._geometry import group_fields_by_page, visual_bbox_to_pdf_rect

logger = logging.getLogger(__name__)


def generate_field_name(label: str, existing_names: set) -> str:
    """Convert a field label to a unique, valid AcroForm field name."""
    if not label:
        base_name = f"field_{uuid4().hex[:8]}"
    else:
        name = label.lower().strip()
        name = re.sub(r'[^a-z0-9\s]', '', name)
        name = re.sub(r'\s+', '_', name)
        base_name = (name or f"field_{uuid4().hex[:8]}")[:200]

    final_name = base_name
    counter = 1
    while final_name in existing_names:
        final_name = f"{base_name}_{counter}"
        counter += 1

    return final_name


class AcroFormService:
    """Converts image-based PDFs to fillable AcroForms (transparent overlay)."""

    TEXT_WIDGET = fitz.PDF_WIDGET_TYPE_TEXT
    CHECKBOX_WIDGET = fitz.PDF_WIDGET_TYPE_CHECKBOX

    DEFAULT_FONT_SIZE = 10.0
    DEFAULT_TEXT_COLOR = (0, 0, 0)

    def __init__(self):
        pass

    def create_acroform(self, pdf_content: bytes, fields: List[Dict[str, Any]]) -> bytes:
        """Create an AcroForm PDF by adding interactive form fields."""
        logger.info(f"Creating AcroForm with {len(fields)} fields")

        try:
            doc = fitz.open(stream=pdf_content, filetype="pdf")
        except Exception as e:
            logger.error(f"Failed to open PDF: {e}")
            raise ValueError(f"Cannot open PDF: {str(e)}")

        if doc.is_encrypted:
            success = doc.authenticate("")
            if not success:
                doc.close()
                raise ValueError("PDF is password-protected")

        try:
            fields_by_page = self._group_fields_by_page(fields)
            used_names = set()

            for page_num, page_fields in fields_by_page.items():
                if page_num < 1 or page_num > len(doc):
                    logger.warning(f"Invalid page number {page_num}, skipping")
                    continue

                page = doc[page_num - 1]
                logger.debug(f"Processing page {page_num} with {len(page_fields)} fields")

                for field in page_fields:
                    self._add_field_widget(page, field, used_names)

            pdf_bytes = doc.tobytes(clean=True)
            logger.info(f"Created AcroForm PDF ({len(pdf_bytes)} bytes)")
            return pdf_bytes

        except Exception as e:
            logger.error(f"Error creating AcroForm: {e}", exc_info=True)
            raise RuntimeError(f"AcroForm creation failed: {str(e)}")
        finally:
            doc.close()

    def _add_field_widget(self, page, field: Dict[str, Any], used_names: set) -> None:
        field_name = field.get('field_name')
        field_label = field.get('field_label', '')
        field_type = field.get('field_type', 'text')
        bounding_box = field.get('bounding_box')
        page_width = field.get('page_width')
        page_height = field.get('page_height')
        page_rotation = field.get('page_rotation', 0)

        if not bounding_box or not page_width or not page_height:
            logger.warning(f"Missing coordinates for field '{field_name}', skipping")
            return

        if not field_name:
            field_name = generate_field_name(field_label, used_names)
        elif field_name in used_names:
            field_name = generate_field_name(field_name, used_names)

        used_names.add(field_name)

        try:
            rect = visual_bbox_to_pdf_rect(
                bounding_box, page_width, page_height, page_rotation
            )
        except Exception as e:
            logger.error(f"Failed to convert coordinates for '{field_name}': {e}")
            return

        try:
            if field_type in ('checkbox', 'selection_mark'):
                self._add_checkbox_widget(page, rect, field_name)
            elif field_type == 'signature':
                self._add_text_widget(page, rect, field_name, multiline=True)
            else:
                self._add_text_widget(page, rect, field_name)

            logger.debug(f"Added {field_type} widget '{field_name}'")
        except Exception as e:
            logger.error(f"Failed to add widget '{field_name}': {e}")

    def _add_text_widget(self, page, rect, field_name: str, multiline: bool = False) -> None:
        widget = fitz.Widget()
        widget.field_type = self.TEXT_WIDGET
        widget.rect = rect
        widget.field_name = field_name

        widget.fill_color = None
        widget.border_width = 0
        widget.border_color = None

        widget.text_fontsize = self.DEFAULT_FONT_SIZE
        widget.text_color = self.DEFAULT_TEXT_COLOR

        if multiline:
            widget.field_flags = fitz.PDF_TX_FIELD_IS_MULTILINE
        else:
            widget.field_flags = 0

        page.add_widget(widget)
        widget.update()

    def _add_checkbox_widget(self, page, rect, field_name: str) -> None:
        widget = fitz.Widget()
        widget.field_type = self.CHECKBOX_WIDGET
        widget.rect = rect
        widget.field_name = field_name

        widget.fill_color = None
        widget.border_width = 0
        widget.border_color = None

        page.add_widget(widget)
        widget.update()

    def _group_fields_by_page(self, fields: List[Dict[str, Any]]) -> Dict[int, List[Dict[str, Any]]]:
        return group_fields_by_page(fields)


def create_acroform(pdf_bytes: bytes, fields: List[Dict[str, Any]]) -> bytes:
    """Add fillable AcroForm widgets to a PDF from a field list."""
    return AcroFormService().create_acroform(pdf_bytes, fields)
