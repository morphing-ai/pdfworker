"""Shared coordinate helpers: rotation transforms, visual-bbox -> PDF-rect, and
field-by-page grouping. Used by the fill and acroform ops.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Tuple

import fitz

logger = logging.getLogger(__name__)


def transform_coords_for_rotation(
    x: float,
    y: float,
    width: float,
    height: float,
    visual_page_width: float,
    visual_page_height: float,
    rotation: int,
) -> Tuple[float, float, float, float]:
    """Transform coordinates from visual space (post-rotation) to PDF space."""
    if rotation == 0:
        return x, y, width, height

    elif rotation == 90:
        x_pdf = y
        y_pdf = visual_page_width - x - width
        width_pdf = height
        height_pdf = width
        return x_pdf, y_pdf, width_pdf, height_pdf

    elif rotation == 180:
        x_pdf = visual_page_width - x - width
        y_pdf = visual_page_height - y - height
        width_pdf = width
        height_pdf = height
        return x_pdf, y_pdf, width_pdf, height_pdf

    elif rotation == 270:
        x_pdf = visual_page_height - y - height
        y_pdf = x
        width_pdf = height
        height_pdf = width
        return x_pdf, y_pdf, width_pdf, height_pdf

    else:
        logger.warning(
            f"Unsupported rotation angle {rotation}°. "
            f"Valid rotations are 0, 90, 180, 270 degrees. "
            f"Returning coordinates unchanged - this may cause incorrect field placement."
        )
        return x, y, width, height


def visual_bbox_to_pdf_rect(
    bounding_box: Dict[str, float],
    visual_page_width: float,
    visual_page_height: float,
    rotation: int = 0,
) -> fitz.Rect:
    """Convert a bbox from visual space (pixels, post-rotation) to a PDF-space rect."""
    x = bounding_box['x']
    y = bounding_box['y']
    width = bounding_box['width']
    height = bounding_box['height']

    x_pdf, y_pdf, width_pdf, height_pdf = transform_coords_for_rotation(
        x, y, width, height,
        visual_page_width, visual_page_height,
        rotation,
    )

    if rotation in (90, 270):
        pdf_page_width = visual_page_height
        pdf_page_height = visual_page_width
    else:
        pdf_page_width = visual_page_width
        pdf_page_height = visual_page_height

    y0_pdf = pdf_page_height - (y_pdf + height_pdf)  # Bottom edge
    y1_pdf = pdf_page_height - y_pdf                  # Top edge

    x0_pdf = x_pdf
    x1_pdf = x_pdf + width_pdf

    return fitz.Rect(x0_pdf, y0_pdf, x1_pdf, y1_pdf)


def group_fields_by_page(fields: List[Dict[str, Any]]) -> Dict[int, List[Dict[str, Any]]]:
    """Group fields by page number; fields without ``page_number`` default to page 1."""
    by_page: Dict[int, List[Dict[str, Any]]] = {}
    for field in fields:
        page_num = field.get("page_number") or 1
        by_page.setdefault(page_num, []).append(field)
    return by_page
