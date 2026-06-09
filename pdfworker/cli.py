"""pdfworker CLI — a standalone, AGPL-licensed PDF utility.

This program is invoked at arm's length (separate process, file + JSON I/O) by
other services so those callers are NOT a combined work with PyMuPDF. It is the
ONLY place PyMuPDF (`fitz`) is used.

Commands (files in, files/JSON out — every call is reproducible by hand):

  pdfworker pageinfo    --in IN.pdf
        -> stdout JSON {"page_count": N, "pages": [{"width","height","rotation"}...]}

  pdfworker render      --in IN.pdf [--pages 0,1,2] (--scale S | --dpi D) --out-dir DIR
        -> writes DIR/<index>.png per page; stdout JSON {"pages":[{"index","path","width","height"}...]}

  pdfworker extract-page --in IN.pdf --page N --out OUT.pdf      (N is 1-indexed)
        -> writes OUT.pdf (single page); stdout JSON {"out","pages":1}

  pdfworker acroform    --in IN.pdf --fields FIELDS.json --out OUT.pdf   (forthcoming)
  pdfworker fill        --in IN.pdf --spec SPEC.json     --out OUT.pdf   (forthcoming)

On error: a JSON object {"error": "..."} is written to stderr and the process
exits non-zero.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import List

import fitz  # PyMuPDF — AGPL; confined to this process


def _open(path: str):
    """Open a PDF, authenticating with an empty password if it's encrypted
    (mirrors the former in-process callers)."""
    doc = fitz.open(path)
    if doc.is_encrypted:
        doc.authenticate("")
    return doc


def _parse_pages(spec: str, page_count: int) -> List[int]:
    """Parse a ``0,1,2`` page spec into in-range 0-based indices (all if empty)."""
    if not spec:
        return list(range(page_count))
    out: List[int] = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        idx = int(part)
        if 0 <= idx < page_count:
            out.append(idx)
    return out


def cmd_pageinfo(args) -> dict:
    doc = _open(args.inp)
    try:
        pages = [
            {
                "width": page.rect.width,
                "height": page.rect.height,
                "rotation": page.rotation,
            }
            for page in doc
        ]
        return {"page_count": len(pages), "pages": pages}
    finally:
        doc.close()


def cmd_render(args) -> dict:
    if args.scale is not None:
        scale = args.scale
    elif args.dpi is not None:
        scale = args.dpi / 72.0
    else:
        scale = 1.0
    os.makedirs(args.out_dir, exist_ok=True)
    doc = _open(args.inp)
    try:
        indices = _parse_pages(args.pages, len(doc))
        rendered = []
        matrix = fitz.Matrix(scale, scale)
        for idx in indices:
            pix = doc[idx].get_pixmap(matrix=matrix)
            path = os.path.join(args.out_dir, f"{idx}.png")
            pix.save(path)
            rendered.append(
                {"index": idx, "path": path, "width": pix.width, "height": pix.height}
            )
        return {"pages": rendered}
    finally:
        doc.close()


def cmd_extract_page(args) -> dict:
    doc = _open(args.inp)
    try:
        n = len(doc)
        if args.page < 1 or args.page > n:
            raise ValueError(f"page {args.page} out of range (1..{n})")
        new = fitz.open()
        try:
            new.insert_pdf(
                doc, from_page=args.page - 1, to_page=args.page - 1, start_at=-1
            )
            new.save(args.out)
        finally:
            new.close()
        return {"out": args.out, "pages": 1}
    finally:
        doc.close()


def cmd_extract_range(args) -> dict:
    doc = _open(args.inp)
    try:
        n = len(doc)
        if args.frm < 0 or args.to < args.frm or args.to >= n:
            raise ValueError(f"range {args.frm}-{args.to} out of bounds (0..{n - 1})")
        new = fitz.open()
        try:
            new.insert_pdf(doc, from_page=args.frm, to_page=args.to)
            new.save(args.out)
        finally:
            new.close()
        return {"out": args.out, "from": args.frm, "to": args.to}
    finally:
        doc.close()


def cmd_fill(args) -> dict:
    from . import ops_fill
    with open(args.spec, "r") as fh:
        spec = json.load(fh)
    with open(args.inp, "rb") as fh:
        pdf_bytes = fh.read()
    out = ops_fill.fill(pdf_bytes, spec)
    with open(args.out, "wb") as fh:
        fh.write(out)
    return {"out": args.out, "bytes": len(out)}


def cmd_acroform(args) -> dict:
    from . import ops_acroform
    with open(args.fields, "r") as fh:
        fields = json.load(fh)
    with open(args.inp, "rb") as fh:
        pdf_bytes = fh.read()
    out = ops_acroform.create_acroform(pdf_bytes, fields)
    with open(args.out, "wb") as fh:
        fh.write(out)
    return {"out": args.out, "bytes": len(out)}


def cmd_acroform_markers(args) -> dict:
    from . import ops_html_acroform
    with open(args.spec, "r") as fh:
        spec = json.load(fh)
    with open(args.inp, "rb") as fh:
        pdf_bytes = fh.read()
    out = ops_html_acroform.add_acroform_fields(
        pdf_bytes, spec.get("markers", []), spec.get("field_values"))
    with open(args.out, "wb") as fh:
        fh.write(out)
    return {"out": args.out, "bytes": len(out)}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pdfworker", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("pageinfo", help="page count, dimensions, rotation")
    p.add_argument("--in", dest="inp", required=True)
    p.set_defaults(func=cmd_pageinfo)

    p = sub.add_parser("render", help="rasterize pages to PNG")
    p.add_argument("--in", dest="inp", required=True)
    p.add_argument("--pages", default="", help="comma-separated 0-based indices; all if omitted")
    p.add_argument("--scale", type=float, default=None, help="zoom factor (e.g. 2.0)")
    p.add_argument("--dpi", type=int, default=None, help="render DPI (alternative to --scale)")
    p.add_argument("--out-dir", dest="out_dir", required=True)
    p.set_defaults(func=cmd_render)

    p = sub.add_parser("extract-page", help="extract one 1-indexed page as a new PDF")
    p.add_argument("--in", dest="inp", required=True)
    p.add_argument("--page", type=int, required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_extract_page)

    p = sub.add_parser("extract-range", help="extract a 0-indexed inclusive page range as a new PDF")
    p.add_argument("--in", dest="inp", required=True)
    p.add_argument("--from", dest="frm", type=int, required=True)
    p.add_argument("--to", dest="to", type=int, required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_extract_range)

    p = sub.add_parser("fill", help="stamp text/checkmarks onto a PDF from a JSON spec")
    p.add_argument("--in", dest="inp", required=True)
    p.add_argument("--spec", required=True, help="JSON: fields, user_values, checkbox_style, debug_mode")
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_fill)

    p = sub.add_parser("acroform", help="add fillable AcroForm widgets from a JSON field list")
    p.add_argument("--in", dest="inp", required=True)
    p.add_argument("--fields", required=True, help="JSON list of field dicts")
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_acroform)

    p = sub.add_parser("acroform-markers", help="add widgets at [FIELD_xxxx] placeholder positions (HTML flow)")
    p.add_argument("--in", dest="inp", required=True)
    p.add_argument("--spec", required=True, help="JSON: {markers:[...], field_values:{...}}")
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_acroform_markers)

    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = args.func(args)
        if result is not None:
            json.dump(result, sys.stdout)
            sys.stdout.write("\n")
        return 0
    except Exception as exc:  # noqa: BLE001 — surface as JSON error + non-zero exit
        json.dump({"error": str(exc), "type": type(exc).__name__}, sys.stderr)
        sys.stderr.write("\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
