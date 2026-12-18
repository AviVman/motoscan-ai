import base64
import csv
import hashlib
import html
import io
import json
import math
import os
import re
import sqlite3
import urllib.error
import urllib.request
import uuid
import xml.etree.ElementTree as ET
import zipfile

from datetime import datetime, timezone
from db import DEFAULT_TENANT_ID, normalize_sku, now_iso

NESHER_STALE_HOURS = 24.0


def get_nesher_sync_status(conn: sqlite3.Connection) -> dict:
    row = conn.execute("SELECT last_nesher_sync_at FROM tenants WHERE id=?", (DEFAULT_TENANT_ID,)).fetchone()
    last_sync = row["last_nesher_sync_at"] if row and row["last_nesher_sync_at"] else None
    if not last_sync:
        return {
            "last_sync_at": None,
            "hours_since_sync": None,
            "is_stale": True,
            "stale_threshold_hours": NESHER_STALE_HOURS,
        }
    try:
        dt = datetime.fromisoformat(last_sync.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        hours = round(max(0.0, (datetime.now(timezone.utc) - dt).total_seconds() / 3600.0), 1)
    except Exception:
        hours = 999.0
    return {
        "last_sync_at": last_sync,
        "hours_since_sync": hours,
        "is_stale": hours >= NESHER_STALE_HOURS,
        "stale_threshold_hours": NESHER_STALE_HOURS,
    }


def resync_open_documents_with_nesher(conn: sqlite3.Connection) -> int:
    """Re-matches all unapproved documents against the latest Nesher orders data."""
    open_docs = conn.execute(
        "SELECT * FROM documents WHERE tenant_id=? AND status IN ('has_exceptions', 'needs_review')",
        (DEFAULT_TENANT_ID,),
    ).fetchall()
    resynced = 0
    for doc in open_docs:
        lines = conn.execute("SELECT * FROM document_lines WHERE document_id=?", (doc["id"],)).fetchall()
        has_exc = False
        for ln in lines:
            effective_sku = ln["matched_internal_sku"] or ln["raw_sku"] or ""
            match = match_line_to_orders(
                conn,
                doc["supplier_id"],
                effective_sku,
                float(ln["received_qty"] or 0),
                float(ln["unit_purchase_price"] or 0),
                ln["description"] or "",
            )
            if match["match_status"] not in ("matched", "non_inventory"):
                has_exc = True
            conn.execute(
                """
                UPDATE document_lines
                SET matched_internal_sku=?,
                    matched_order_number=?,
                    matched_order_line_id=?,
                    ordered_qty=?,
                    expected_purchase_price=?,
                    match_status=?
                WHERE id=?
                """,
                (
                    match["matched_internal_sku"] or ln["matched_internal_sku"],
                    match["matched_order_number"],
                    match["matched_order_line_id"],
                    match["ordered_qty"],
                    match["expected_purchase_price"],
                    match["match_status"],
                    ln["id"],
                ),
            )
        recon_gap = abs(float(doc["extracted_total"] or 0) - float(doc["calculated_total"] or 0))
        next_status = "has_exceptions" if (has_exc or recon_gap > 0.5) else "needs_review"
        conn.execute("UPDATE documents SET status=?, updated_at=? WHERE id=?", (next_status, now_iso(), doc["id"]))
        resynced += 1
    return resynced

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")

# Built-in realistic demo invoices for 1-click live client presentations
DEMO_SCENARIOS = [
    {
        "id": "metro_mixed",
        "title": "תעודת משלוח – מטרו מוטור (פער מחיר + כמות חלקית + מק\"ט חדש)",
        "doc_type": "delivery_note",
        "supplier_name": "מטרו מוטור שיווק (חלפים)",
        "supplier_tax_id": "511234567",
        "doc_number": "DN-89104",
        "doc_date": "2026-12-17",
        "currency": "ILS",
        "vat_rate": 18.0,
        "prices_include_vat": False,
        "doc_discount_pct": 0.0,
        "lines": [
            {"raw_sku": "YAM-5GH-13440-61", "description": "מסנן שמן מקורי ימאהה MT-07 / Tracer", "qty": 10, "unit_price": 52.00, "discount_pct": 0, "confidence": 0.99},
            {"raw_sku": "1WS-25805-00", "description": "רפידות בלם קדמיות מקוריות ימאהה", "qty": 4, "unit_price": 162.00, "discount_pct": 0, "confidence": 0.95},
            {"raw_sku": "B7N-14451-00", "description": "מסנן אוויר מקורי Tenere 700", "qty": 2, "unit_price": 118.00, "discount_pct": 0, "confidence": 0.93},
            {"raw_sku": "MTR-WSH-14MM", "description": "שייבת ריקון שמן 14 מ\"מ", "qty": 20, "unit_price": 6.50, "discount_pct": 0, "confidence": 0.81},
        ],
    },
    {
        "id": "avnir_clean",
        "title": "חשבונית מס – עופר אבניר (הנחת שורה + התאמה מלאה)",
        "doc_type": "invoice",
        "supplier_name": "עופר אבניר חלקי חילוף בע\"מ",
        "supplier_tax_id": "512345678",
        "doc_number": "INV-2026-10482",
        "doc_date": "2026-12-17",
        "currency": "ILS",
        "vat_rate": 18.0,
        "prices_include_vat": False,
        "doc_discount_pct": 0.0,
        "lines": [
            {"raw_sku": "NGK-CR9EIA9", "description": "מצת אירידיום NGK CR9EIA-9", "qty": 8, "unit_price": 62.00, "discount_pct": 5, "confidence": 0.99},
            {"raw_sku": "DID-525VX3-118", "description": "שרשרת הנעה DID 525VX3 זהב 118 חוליות", "qty": 2, "unit_price": 345.00, "discount_pct": 0, "confidence": 0.97},
            {"raw_sku": "MOT-7100-10W40", "description": "שמן מנוע Motul 7100 10W40 4L", "qty": 6, "unit_price": 168.00, "discount_pct": 0, "confidence": 0.98},
        ],
    },
    {
        "id": "ofnoit_extra",
        "title": "תעודת משלוח – אופנועית (פריט ללא הזמנה + דמי משלוח)",
        "doc_type": "delivery_note",
        "supplier_name": "אופנועית סחר ואביזרים",
        "supplier_tax_id": "513456789",
        "doc_number": "DN-56018",
        "doc_date": "2026-12-17",
        "currency": "ILS",
        "vat_rate": 18.0,
        "prices_include_vat": False,
        "doc_discount_pct": 0.0,
        "lines": [
            {"raw_sku": "EBC-FA252HH", "description": "רפידות בלם EBC סינטר FA252HH", "qty": 5, "unit_price": 132.00, "discount_pct": 0, "confidence": 0.98},
            {"raw_sku": "HF-204", "description": "פילטר שמן Hiflofiltro HF204", "qty": 15, "unit_price": 28.00, "discount_pct": 0, "confidence": 0.99},
            {"raw_sku": "SHIP-001", "description": "דמי משלוח אקספרס מוסך", "qty": 1, "unit_price": 45.00, "discount_pct": 0, "confidence": 0.92},
        ],
    },
]


def add_audit_log(
    conn: sqlite3.Connection,
    entity_type: str,
    entity_id: str,
    action: str,
    summary: str,
    details: dict | None = None,
    user_name: str = "אבי כהן (מנהל מוסך)",
) -> None:
    conn.execute(
        "INSERT INTO audit_logs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            str(uuid.uuid4()),
            DEFAULT_TENANT_ID,
            entity_type,
            entity_id,
            action,
            user_name,
            summary,
            json.dumps(details or {}, ensure_ascii=False),
            now_iso(),
        ),
    )


def round_to_step(value: float, step: float) -> float:
    if step <= 0:
        return round(value, 2)
    return round(math.ceil(value / step) * step, 2)


def calculate_suggested_sale_price(
    conn: sqlite3.Connection,
    supplier_id: str | None,
    unit_purchase_price: float,
    catalog_sale_price: float | None,
    vat_rate: float = 18.0,
    prices_include_vat: bool = False,
) -> float:
    rule = None
    if supplier_id:
        rule = conn.execute(
            "SELECT * FROM pricing_rules WHERE tenant_id=? AND supplier_id=? AND is_active=1 ORDER BY priority ASC LIMIT 1",
            (DEFAULT_TENANT_ID, supplier_id),
        ).fetchone()
    if not rule:
        rule = conn.execute(
            "SELECT * FROM pricing_rules WHERE tenant_id=? AND supplier_id IS NULL AND is_active=1 ORDER BY priority ASC LIMIT 1",
            (DEFAULT_TENANT_ID,),
        ).fetchone()

    preserve_catalog = bool(rule["preserve_catalog_price"]) if rule else True
    markup_pct = float(rule["markup_pct"]) if rule else 45.0
    apply_vat = bool(rule["apply_vat_to_sale"]) if rule else True
    rounding_step = float(rule["rounding_step"]) if rule else 5.0

    if preserve_catalog and catalog_sale_price and catalog_sale_price > 0:
        return round(float(catalog_sale_price), 2)

    base_cost = unit_purchase_price
    if prices_include_vat and vat_rate > 0:
        base_cost = unit_purchase_price / (1.0 + vat_rate / 100.0)

    sale = base_cost * (1.0 + markup_pct / 100.0)
    if apply_vat and vat_rate > 0:
        sale = sale * (1.0 + vat_rate / 100.0)
    return round_to_step(sale, rounding_step)


def resolve_supplier(conn: sqlite3.Connection, supplier_name: str | None, tax_id: str | None) -> str | None:
    if tax_id:
        clean_tax = "".join(ch for ch in tax_id if ch.isdigit())
        row = conn.execute(
            "SELECT id FROM suppliers WHERE tenant_id=? AND tax_id=?",
            (DEFAULT_TENANT_ID, clean_tax),
        ).fetchone()
        if row:
            return row["id"]

    if supplier_name:
        rows = conn.execute(
            "SELECT id, name, aliases_json FROM suppliers WHERE tenant_id=?",
            (DEFAULT_TENANT_ID,),
        ).fetchall()
        needle = supplier_name.strip().lower()
        for r in rows:
            if needle in r["name"].lower() or r["name"].lower() in needle:
                return r["id"]
            aliases = json.loads(r["aliases_json"] or "[]")
            for a in aliases:
                if a.lower() in needle or needle in a.lower():
                    return r["id"]
    return None


def match_line_to_orders(
    conn: sqlite3.Connection,
    supplier_id: str | None,
    raw_sku: str,
    received_qty: float,
    unit_purchase_price: float,
    description: str,
) -> dict:
    norm_sku = normalize_sku(raw_sku)

    # Check non-inventory keywords (shipping, delivery fee)
    if any(kw in (description or "") for kw in ["משלוח", "הובלה", "שליחות"]) or norm_sku.startswith("SHIP"):
        return {
            "matched_internal_sku": None,
            "matched_order_number": None,
            "matched_order_line_id": None,
            "ordered_qty": None,
            "expected_purchase_price": None,
            "catalog_sale_price": None,
            "match_status": "non_inventory",
            "is_non_inventory": 1,
        }

    # 1. Check learned supplier SKU mappings
    mapped_internal_sku = None
    if supplier_id and norm_sku:
        m = conn.execute(
            """
            SELECT internal_sku FROM supplier_sku_mappings
            WHERE tenant_id=? AND supplier_id=? AND supplier_sku_normalized=?
            """,
            (DEFAULT_TENANT_ID, supplier_id, norm_sku),
        ).fetchone()
        if m:
            mapped_internal_sku = m["internal_sku"]

    search_norm = normalize_sku(mapped_internal_sku) if mapped_internal_sku else norm_sku

    # 2. Search open order lines (prefer same supplier)
    order_line = None
    if search_norm:
        if supplier_id:
            order_line = conn.execute(
                """
                SELECT ol.*, o.order_number
                FROM order_lines ol
                JOIN orders o ON o.id = ol.order_id
                WHERE ol.tenant_id=? AND o.supplier_id=? AND o.status IN ('open', 'partially_received')
                  AND (ol.internal_sku_normalized=? OR ol.supplier_sku_normalized=?)
                LIMIT 1
                """,
                (DEFAULT_TENANT_ID, supplier_id, search_norm, norm_sku),
            ).fetchone()
        if not order_line:
            order_line = conn.execute(
                """
                SELECT ol.*, o.order_number
                FROM order_lines ol
                JOIN orders o ON o.id = ol.order_id
                WHERE ol.tenant_id=? AND o.status IN ('open', 'partially_received')
                  AND (ol.internal_sku_normalized=? OR ol.supplier_sku_normalized=?)
                LIMIT 1
                """,
                (DEFAULT_TENANT_ID, search_norm, norm_sku),
            ).fetchone()

    if not order_line:
        return {
            "matched_internal_sku": mapped_internal_sku,
            "matched_order_number": None,
            "matched_order_line_id": None,
            "ordered_qty": None,
            "expected_purchase_price": None,
            "catalog_sale_price": None,
            "match_status": "no_order" if mapped_internal_sku else "unmatched_sku",
            "is_non_inventory": 0,
        }

    ordered_qty = float(order_line["ordered_qty"])
    expected_price = float(order_line["expected_purchase_price"]) if order_line["expected_purchase_price"] is not None else None
    catalog_sale = float(order_line["catalog_sale_price"]) if order_line["catalog_sale_price"] is not None else None

    status = "matched"
    if expected_price is not None and abs(unit_purchase_price - expected_price) > 0.5:
        status = "price_mismatch"
    elif received_qty < ordered_qty:
        status = "partial_qty"
    elif received_qty > ordered_qty:
        status = "qty_mismatch"

    return {
        "matched_internal_sku": order_line["internal_sku"],
        "matched_order_number": order_line["order_number"],
        "matched_order_line_id": order_line["id"],
        "ordered_qty": ordered_qty,
        "expected_purchase_price": expected_price,
        "catalog_sale_price": catalog_sale,
        "match_status": status,
        "is_non_inventory": 0,
    }


def extract_with_gemini_pages(pages: list[tuple[bytes, str]]) -> dict | None:
    if not GEMINI_API_KEY or not pages:
        return None

    multi_hint = (
        f"המסמך מורכב מ-{len(pages)} עמודים של אותה תעודת משלוח/חשבונית. "
        "חלץ ואחד את כל שורות הפריטים מכל העמודים לפי הסדר לרשימת lines אחת רציפה, וקח את הסכום הסופי (extracted_total) מהעמוד האחרון. "
        if len(pages) > 1
        else ""
    )
    prompt = (
        "אתה מנוע חילוץ נתונים ממסמכי ספקים למוסך אופנועים בישראל (תעודות משלוח, חשבוניות מס, זיכויים). "
        + multi_hint
        + "חלץ את כל הנתונים מהמסמך והחזר JSON תקני בלבד במבנה הבא:\n"
        "{\n"
        '  "doc_type": "delivery_note" | "invoice" | "receipt_invoice" | "credit_note",\n'
        '  "supplier_name": string,\n'
        '  "supplier_tax_id": string | null,\n'
        '  "doc_number": string,\n'
        '  "doc_date": "YYYY-MM-DD",\n'
        '  "currency": "ILS" | "USD" | "EUR",\n'
        '  "vat_rate": number,\n'
        '  "prices_include_vat": boolean,\n'
        '  "doc_discount_pct": number,\n'
        '  "extracted_total": number | null,\n'
        '  "lines": [\n'
        '    {"raw_sku": string, "description": string, "qty": number, "unit_price": number, "discount_pct": number, "confidence": number}\n'
        "  ]\n"
        "}"
    )

    parts: list[dict] = [{"text": prompt}]
    for page_bytes, mime_type in pages:
        parts.append(
            {
                "inline_data": {
                    "mime_type": mime_type,
                    "data": base64.b64encode(page_bytes).decode("ascii"),
                }
            }
        )

    payload = {
        "contents": [{"parts": parts}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.1,
        },
    }

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent?key={GEMINI_API_KEY}"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            text = body["candidates"][0]["content"]["parts"][0]["text"]
            return json.loads(text)
    except Exception:
        return None


def extract_with_gemini(image_bytes: bytes, mime_type: str) -> dict | None:
    return extract_with_gemini_pages([(image_bytes, mime_type)])


def ingest_extracted_document(
    conn: sqlite3.Connection,
    extracted: dict,
    file_hash: str,
    ocr_model: str,
    uploaded_data_url: str | None = None,
) -> dict:
    doc_id = f"doc-{uuid.uuid4().hex[:8]}"
    ts = now_iso()

    supplier_id = resolve_supplier(conn, extracted.get("supplier_name"), extracted.get("supplier_tax_id"))
    doc_type = extracted.get("doc_type") or "delivery_note"
    doc_number = (extracted.get("doc_number") or f"DOC-{uuid.uuid4().hex[:5].upper()}").strip()
    doc_date = extracted.get("doc_date") or ts[:10]
    currency = extracted.get("currency") or "ILS"
    vat_rate = float(extracted.get("vat_rate") if extracted.get("vat_rate") is not None else 18.0)
    prices_include_vat = bool(extracted.get("prices_include_vat", False))
    doc_discount_pct = float(extracted.get("doc_discount_pct") or 0.0)

    # Check duplicate document number for same supplier
    dup = None
    if supplier_id and doc_number:
        dup = conn.execute(
            """
            SELECT id, doc_number FROM documents
            WHERE tenant_id=? AND supplier_id=? AND doc_type=? AND doc_number=? AND status <> 'archived_duplicate'
            LIMIT 1
            """,
            (DEFAULT_TENANT_ID, supplier_id, doc_type, doc_number),
        ).fetchone()
        if dup:
            doc_number = f"{doc_number}-DUP-{uuid.uuid4().hex[:3].upper()}"

    lines_input = extracted.get("lines") or []
    subtotal = 0.0
    prepared_lines = []
    has_exceptions = bool(dup)

    for idx, ln in enumerate(lines_input, start=1):
        raw_sku = str(ln.get("raw_sku") or "").strip()
        desc = str(ln.get("description") or "").strip()
        qty = float(ln.get("qty") or 0)
        unit_price = float(ln.get("unit_price") or 0)
        disc_pct = float(ln.get("discount_pct") or 0)
        confidence = float(ln.get("confidence") if ln.get("confidence") is not None else 0.92)
        line_total = round(qty * unit_price * (1.0 - disc_pct / 100.0), 2)
        subtotal += line_total

        match = match_line_to_orders(conn, supplier_id, raw_sku, qty, unit_price, desc)
        if match["match_status"] not in ("matched", "non_inventory") or confidence < 0.85:
            has_exceptions = True

        suggested_sale = calculate_suggested_sale_price(
            conn,
            supplier_id,
            unit_price * (1.0 - disc_pct / 100.0),
            match["catalog_sale_price"],
            vat_rate,
            prices_include_vat,
        )

        prepared_lines.append(
            (
                f"dl-{uuid.uuid4().hex[:8]}",
                DEFAULT_TENANT_ID,
                doc_id,
                idx,
                raw_sku,
                normalize_sku(raw_sku),
                match["matched_internal_sku"],
                match["matched_order_number"],
                match["matched_order_line_id"],
                desc,
                match["ordered_qty"],
                qty,
                match["expected_purchase_price"],
                unit_price,
                disc_pct,
                line_total,
                suggested_sale,
                suggested_sale,
                confidence,
                match["match_status"],
                match["is_non_inventory"],
                0,
            )
        )

    after_doc_disc = round(subtotal * (1.0 - doc_discount_pct / 100.0), 2)
    if prices_include_vat:
        calc_total = after_doc_disc
        calc_vat = round(calc_total - calc_total / (1.0 + vat_rate / 100.0), 2)
        calc_sub = round(calc_total - calc_vat, 2)
    else:
        calc_sub = after_doc_disc
        calc_vat = round(calc_sub * (vat_rate / 100.0), 2)
        calc_total = round(calc_sub + calc_vat, 2)

    extracted_total = float(extracted["extracted_total"]) if extracted.get("extracted_total") is not None else calc_total
    if abs(extracted_total - calc_total) > 0.5:
        has_exceptions = True

    status = "has_exceptions" if has_exceptions else "needs_review"
    preview_url = uploaded_data_url or f"/api/documents/{doc_id}/preview.svg"

    conn.execute(
        """
        INSERT INTO documents (
            id, tenant_id, supplier_id, doc_type, extracted_supplier_name, extracted_supplier_tax,
            doc_number, doc_date, currency, vat_rate, prices_include_vat, doc_discount_pct,
            extracted_subtotal, extracted_vat, extracted_total, calculated_total, status,
            file_hash, ocr_model, raw_ocr_json, idempotency_key, notes, preview_image_url, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            doc_id,
            DEFAULT_TENANT_ID,
            supplier_id,
            doc_type,
            extracted.get("supplier_name"),
            extracted.get("supplier_tax_id"),
            doc_number,
            doc_date,
            currency,
            vat_rate,
            1 if prices_include_vat else 0,
            doc_discount_pct,
            calc_sub,
            calc_vat,
            extracted_total,
            calc_total,
            status,
            file_hash,
            ocr_model,
            json.dumps(extracted, ensure_ascii=False),
            str(uuid.uuid4()),
            "התראה: זוהה מסמך דומה קיים במערכת" if dup else "",
            preview_url,
            ts,
            ts,
        ),
    )

    conn.executemany(
        "INSERT INTO document_lines VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        prepared_lines,
    )

    add_audit_log(
        conn,
        "document",
        doc_id,
        "extracted",
        f"פוענח מסמך {doc_number} ({extracted.get('supplier_name') or 'ספק לא מזוהה'}) – {len(prepared_lines)} שורות",
        {"model": ocr_model, "status": status, "duplicate_warning": bool(dup)},
        user_name=f"מנוע AI ({ocr_model})",
    )
    conn.commit()
    return {"id": doc_id, "status": status, "duplicate_warning": bool(dup)}


def recalculate_document_totals(conn: sqlite3.Connection, doc_id: str) -> None:
    doc = conn.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
    if not doc:
        return
    lines = conn.execute("SELECT line_total FROM document_lines WHERE document_id=?", (doc_id,)).fetchall()
    subtotal = sum(float(r["line_total"] or 0) for r in lines)
    disc_pct = float(doc["doc_discount_pct"] or 0)
    vat_rate = float(doc["vat_rate"] or 18.0)
    incl_vat = bool(doc["prices_include_vat"])

    after_disc = round(subtotal * (1.0 - disc_pct / 100.0), 2)
    if incl_vat:
        calc_total = after_disc
        calc_vat = round(calc_total - calc_total / (1.0 + vat_rate / 100.0), 2)
        calc_sub = round(calc_total - calc_vat, 2)
    else:
        calc_sub = after_disc
        calc_vat = round(calc_sub * (vat_rate / 100.0), 2)
        calc_total = round(calc_sub + calc_vat, 2)

    conn.execute(
        "UPDATE documents SET extracted_subtotal=?, extracted_vat=?, calculated_total=?, updated_at=? WHERE id=?",
        (calc_sub, calc_vat, calc_total, now_iso(), doc_id),
    )


def _encode_csv_output(csv_text: str, encoding: str = "utf-8-bom") -> tuple[bytes, str]:
    if encoding == "cp1255":
        return csv_text.encode("cp1255", errors="replace"), "text/csv; charset=windows-1255"
    return ("\ufeff" + csv_text).encode("utf-8"), "text/csv; charset=utf-8"


def _write_nesher_rows(writer, doc, lines) -> None:
    for ln in lines:
        writer.writerow(
            [
                ln["matched_order_number"] or "",
                doc["extracted_supplier_name"] or "",
                doc["extracted_supplier_tax"] or "",
                doc["doc_number"] or "",
                doc["doc_date"] or "",
                ln["matched_internal_sku"] or ln["raw_sku"] or "",
                ln["raw_sku"] or "",
                ln["description"] or "",
                ln["ordered_qty"] if ln["ordered_qty"] is not None else "",
                ln["received_qty"],
                ln["unit_purchase_price"],
                ln["line_discount_pct"],
                ln["line_total"],
                ln["approved_sale_price"] or "",
                ln["match_status"],
                doc["approved_by"] or "",
                doc["approved_at"] or "",
                doc["id"],
            ]
        )


NESHER_EXPORT_HEADERS = [
    "מספר הזמנה",
    "ספק",
    "ח.פ. ספק",
    "מספר מסמך",
    "תאריך מסמך",
    "מק\"ט פנימי (נשר)",
    "מק\"ט ספק",
    "תיאור פריט",
    "כמות מוזמנת",
    "כמות שהתקבלה",
    "מחיר קנייה",
    "הנחה %",
    "סה\"כ שורה",
    "מחיר מכירה מאושר",
    "סטטוס התאמה",
    "מאשר",
    "זמן אישור",
    "מזהה מסמך MotoScan",
]


def export_document_csv(conn: sqlite3.Connection, doc_id: str, encoding: str = "utf-8-bom") -> tuple[str, bytes, str]:
    doc = conn.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
    lines = conn.execute(
        "SELECT * FROM document_lines WHERE document_id=? ORDER BY line_number ASC",
        (doc_id,),
    ).fetchall()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(NESHER_EXPORT_HEADERS)
    _write_nesher_rows(writer, doc, lines)

    filename = f"nesher_export_{doc['doc_number'] or doc['id']}.csv"
    data, content_type = _encode_csv_output(buf.getvalue(), encoding)
    return filename, data, content_type


def export_approved_batch_csv(conn: sqlite3.Connection, encoding: str = "utf-8-bom") -> tuple[str, bytes, str, list[str]]:
    docs = conn.execute(
        "SELECT * FROM documents WHERE tenant_id=? AND status='approved' ORDER BY doc_date ASC, created_at ASC",
        (DEFAULT_TENANT_ID,),
    ).fetchall()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(NESHER_EXPORT_HEADERS)
    exported_ids = []
    for doc in docs:
        lines = conn.execute(
            "SELECT * FROM document_lines WHERE document_id=? ORDER BY line_number ASC",
            (doc["id"],),
        ).fetchall()
        _write_nesher_rows(writer, doc, lines)
        exported_ids.append(doc["id"])

    today = now_iso()[:10]
    filename = f"nesher_batch_{today}.csv"
    data, content_type = _encode_csv_output(buf.getvalue(), encoding)
    return filename, data, content_type, exported_ids


def _col_letters_to_idx(ref: str) -> int:
    letters = "".join(ch for ch in ref if ch.isalpha()).upper()
    idx = 0
    for ch in letters:
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return max(0, idx - 1)


def _parse_xlsx_bytes(raw_bytes: bytes) -> tuple[list[str], list[dict]]:
    with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            ns = {"a": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
            for si in root.findall("a:si", ns):
                parts = [t.text or "" for t in si.findall(".//a:t", ns)]
                shared_strings.append("".join(parts))

        sheet_name = "xl/worksheets/sheet1.xml"
        if sheet_name not in zf.namelist():
            candidates = sorted(n for n in zf.namelist() if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
            if not candidates:
                raise ValueError("לא נמצא גיליון נתונים בקובץ ה-Excel")
            sheet_name = candidates[0]

        root = ET.fromstring(zf.read(sheet_name))
        ns = {"a": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        raw_rows: list[list[str]] = []
        for row_el in root.findall(".//a:sheetData/a:row", ns):
            row_vals: list[str] = []
            for c_el in row_el.findall("a:c", ns):
                col_idx = _col_letters_to_idx(c_el.attrib.get("r", "A1"))
                while len(row_vals) <= col_idx:
                    row_vals.append("")
                c_type = c_el.attrib.get("t", "")
                val = ""
                if c_type == "s":
                    v_el = c_el.find("a:v", ns)
                    if v_el is not None and v_el.text and v_el.text.isdigit():
                        s_idx = int(v_el.text)
                        if s_idx < len(shared_strings):
                            val = shared_strings[s_idx]
                elif c_type == "inlineStr":
                    val = "".join(t.text or "" for t in c_el.findall(".//a:t", ns))
                else:
                    v_el = c_el.find("a:v", ns)
                    if v_el is not None and v_el.text is not None:
                        val = v_el.text
                row_vals[col_idx] = val.strip()
            if any(v != "" for v in row_vals):
                raw_rows.append(row_vals)

    if not raw_rows:
        raise ValueError("קובץ ה-Excel ריק")

    headers = [h or f"עמודה {i + 1}" for i, h in enumerate(raw_rows[0])]
    rows: list[dict] = []
    for r in raw_rows[1:]:
        row_dict = {headers[i]: (r[i] if i < len(r) else "") for i in range(len(headers))}
        if any(v != "" for v in row_dict.values()):
            rows.append(row_dict)
    return headers, rows


def parse_spreadsheet_bytes(raw_bytes: bytes, filename: str = "") -> tuple[list[str], list[dict]]:
    if filename.lower().endswith(".xlsx") or raw_bytes[:4] == b"PK\x03\x04":
        return _parse_xlsx_bytes(raw_bytes)

    text = None
    for enc in ("utf-8-sig", "utf-8", "cp1255"):
        try:
            text = raw_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ValueError("לא ניתן לפענח את קידוד הקובץ (נתמך Excel .xlsx, UTF-8 ו-Windows-1255)")

    first_line = text.splitlines()[0] if text.splitlines() else ""
    delimiter = ";" if first_line.count(";") > first_line.count(",") else ("\t" if first_line.count("\t") > first_line.count(",") else ",")
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    headers = [h.strip() for h in (reader.fieldnames or []) if h is not None]
    rows = []
    for row in reader:
        clean = {(k.strip() if k else ""): (str(v).strip() if v is not None else "") for k, v in row.items()}
        if any(v != "" for v in clean.values()):
            rows.append(clean)
    if not headers:
        raise ValueError("לא נמצאו כותרות עמודות בקובץ")
    return headers, rows


def detect_order_columns(headers: list[str]) -> dict[str, str]:
    patterns = {
        "order_number": ["מספר הזמנה", "הזמנה", "מס' הזמנה", "order_number", "order", "po"],
        "supplier": ["ספק", "שם ספק", "supplier", "vendor"],
        "sku": ["מק\"ט", "מקט", "קוד פריט", "מספר פריט", "internal_sku", "sku", "part"],
        "description": ["תיאור", "תיאור פריט", "שם פריט", "פריט", "description", "name"],
        "qty": ["כמות מוזמנת", "כמות", "ordered_qty", "qty", "quantity"],
        "purchase_price": ["מחיר קנייה", "מחיר קניה", "מחיר יחידה", "עלות", "מחיר", "purchase_price", "cost", "price"],
        "sale_price": ["מחיר מכירה", "מחירון", "לצרכן", "sale_price", "retail"],
    }
    detected: dict[str, str] = {}
    used: set[str] = set()
    for field, keywords in patterns.items():
        for kw in keywords:
            for h in headers:
                if h in used:
                    continue
                if kw.lower() in h.lower():
                    detected[field] = h
                    used.add(h)
                    break
            if field in detected:
                break
    return detected


def _parse_num(val: str) -> float | None:
    if not val:
        return None
    cleaned = re.sub(r"[^\d.\-]", "", str(val).replace(",", ""))
    if not cleaned:
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def import_orders_with_mapping(
    conn: sqlite3.Connection,
    rows: list[dict],
    mapping: dict[str, str],
    filename: str = "nesher_orders",
) -> dict:
    ts = now_iso()
    orders_created = 0
    lines_imported = 0

    for row in rows:
        def get_field(key: str) -> str:
            col = mapping.get(key) or ""
            return str(row.get(col, "")).strip() if col else ""

        order_num = get_field("order_number")
        supplier_name = get_field("supplier")
        sku = get_field("sku")
        desc = get_field("description")
        qty = _parse_num(get_field("qty")) or 0.0
        purchase_price = _parse_num(get_field("purchase_price")) or 0.0
        sale_price = _parse_num(get_field("sale_price"))

        if not order_num or not sku:
            continue

        sup_id = resolve_supplier(conn, supplier_name, None)
        if not sup_id and supplier_name:
            sup_id = f"sup-{uuid.uuid4().hex[:6]}"
            conn.execute(
                "INSERT INTO suppliers VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (sup_id, DEFAULT_TENANT_ID, supplier_name, None, None, "[]", 0, "ILS", ts),
            )

        existing_order = conn.execute(
            "SELECT id FROM orders WHERE tenant_id=? AND order_number=?",
            (DEFAULT_TENANT_ID, order_num),
        ).fetchone()
        if existing_order:
            order_id = existing_order["id"]
        else:
            order_id = f"ord-{uuid.uuid4().hex[:8]}"
            conn.execute(
                "INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (order_id, DEFAULT_TENANT_ID, sup_id, order_num, ts[:10], "open", "file_import", ts),
            )
            orders_created += 1

        # Avoid duplicate SKU line inside the same order on re-import
        existing_line = conn.execute(
            "SELECT id FROM order_lines WHERE order_id=? AND internal_sku_normalized=?",
            (order_id, normalize_sku(sku)),
        ).fetchone()
        if existing_line:
            conn.execute(
                """
                UPDATE order_lines
                SET description=?, ordered_qty=?, expected_purchase_price=?, catalog_sale_price=?
                WHERE id=?
                """,
                (desc, qty, purchase_price, sale_price, existing_line["id"]),
            )
        else:
            line_no = conn.execute("SELECT COUNT(*) FROM order_lines WHERE order_id=?", (order_id,)).fetchone()[0] + 1
            conn.execute(
                "INSERT INTO order_lines VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    f"ol-{uuid.uuid4().hex[:8]}",
                    DEFAULT_TENANT_ID,
                    order_id,
                    line_no,
                    sku,
                    normalize_sku(sku),
                    None,
                    desc,
                    qty,
                    0,
                    purchase_price,
                    sale_price,
                ),
            )
        lines_imported += 1

    # Update last Nesher sync timestamp and re-sync all open documents with the fresh orders
    conn.execute("UPDATE tenants SET last_nesher_sync_at=? WHERE id=?", (ts, DEFAULT_TENANT_ID))
    resynced_docs = resync_open_documents_with_nesher(conn)

    add_audit_log(
        conn,
        "orders",
        DEFAULT_TENANT_ID,
        "imported",
        f"סונכרן דוח חדש מנשר ({filename}): {orders_created} הזמנות חדשות, {lines_imported} שורות, ורועננו {resynced_docs} תעודות פתוחות",
        {"orders_created": orders_created, "lines_imported": lines_imported, "resynced_docs": resynced_docs, "filename": filename},
    )
    conn.commit()
    return {
        "orders_created": orders_created,
        "lines_imported": lines_imported,
        "resynced_docs": resynced_docs,
        "nesher_sync": get_nesher_sync_status(conn),
    }


def import_orders_csv(conn: sqlite3.Connection, csv_bytes: bytes, filename: str = "orders.csv") -> dict:
    headers, rows = parse_spreadsheet_bytes(csv_bytes, filename)
    mapping = detect_order_columns(headers)
    return import_orders_with_mapping(conn, rows, mapping, filename)


def render_demo_invoice_svg(conn: sqlite3.Connection, doc_id: str, highlight_line: int | None = None) -> str:
    """Generates a crisp, zero-overlap Israeli supplier invoice SVG for demo preview."""
    doc = conn.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
    if not doc:
        return "<svg xmlns='http://www.w3.org/2000/svg' width='600' height='200'></svg>"
    lines = conn.execute(
        "SELECT * FROM document_lines WHERE document_id=? ORDER BY line_number ASC",
        (doc_id,),
    ).fetchall()

    doc_type_map = {
        "delivery_note": "תעודת משלוח",
        "invoice": "חשבונית מס",
        "receipt_invoice": "חשבונית מס / קבלה",
        "credit_note": "תעודת זיכוי",
    }
    title = doc_type_map.get(doc["doc_type"], "מסמך ספק")
    supplier = html.escape(doc["extracted_supplier_name"] or "ספק חלפים")
    tax_id = html.escape(doc["extracted_supplier_tax"] or "510000000")
    doc_num = html.escape(doc["doc_number"] or "")
    doc_date = html.escape(doc["doc_date"] or "")

    rows_svg = []
    y = 266
    for ln in lines:
        line_no = int(ln["line_number"] or 1)
        sku = html.escape((ln["raw_sku"] or "")[:18])
        raw_desc = (ln["description"] or "").strip()
        if len(raw_desc) > 36:
            cut = raw_desc[:35].rsplit(" ", 1)[0] or raw_desc[:35]
            raw_desc = f"{cut}…"
        desc = html.escape(raw_desc)
        qty = f"{ln['received_qty']:g}"
        price = f"{ln['unit_purchase_price']:,.2f}"
        total = f"{ln['line_total']:,.2f}"
        is_hl = highlight_line == line_no
        bg_rect = (
            f'<rect x="34" y="{y - 22}" width="632" height="36" rx="4" fill="#fff7ed" stroke="#fdba74" stroke-width="1"/>'
            if is_hl
            else ""
        )
        rows_svg.append(
            f"""
            {bg_rect}
            <line x1="36" y1="{y + 14}" x2="664" y2="{y + 14}" stroke="#e4e4e0" stroke-width="1"/>
            <text x="656" y="{y}" text-anchor="end" font-size="11" font-weight="600" fill="#71717a" font-family="monospace">{line_no:02d}</text>
            <text x="624" y="{y}" text-anchor="end" font-size="11.5" fill="#18181b" font-family="monospace">{sku}</text>
            <text x="480" y="{y}" text-anchor="end" font-size="12" fill="#27272a" font-family="Arial, sans-serif">{desc}</text>
            <text x="234" y="{y}" text-anchor="middle" font-size="12.5" fill="#18181b" font-family="monospace">{qty}</text>
            <text x="194" y="{y}" text-anchor="end" font-size="12" fill="#3f3f46" font-family="monospace">{price}</text>
            <text x="110" y="{y}" text-anchor="end" font-size="12.5" font-weight="700" fill="#18181b" font-family="monospace">{total}</text>
            """
        )
        y += 38

    totals_y = max(y + 28, 470)
    sub = float(doc["extracted_subtotal"] or 0)
    vat = float(doc["extracted_vat"] or 0)
    tot = float(doc["extracted_total"] or 0)
    height = totals_y + 158

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 700 {height}" width="700" height="{height}">
      <defs>
        <filter id="paperShadow" x="-5%" y="-5%" width="110%" height="110%">
          <feDropShadow dx="0" dy="2" stdDeviation="5" flood-color="#18181b" flood-opacity="0.09"/>
        </filter>
      </defs>
      <rect width="700" height="{height}" fill="#ecece8"/>
      <rect x="16" y="16" width="668" height="{height - 32}" rx="6" fill="#ffffff" filter="url(#paperShadow)"/>
      <!-- Top industrial accent bar -->
      <rect x="16" y="16" width="668" height="8" rx="3" fill="#18181b"/>
      <rect x="540" y="16" width="144" height="8" rx="2" fill="#c2410c"/>

      <!-- Supplier info (right side) -->
      <text x="660" y="64" text-anchor="end" font-size="21" font-weight="700" fill="#18181b" font-family="Arial, sans-serif">{supplier}</text>
      <text x="660" y="88" text-anchor="end" font-size="12" fill="#52525b" font-family="Arial, sans-serif">ח.פ. {tax_id}  |  מחלקת חלפים למוסכים</text>

      <!-- Document badge box (left side) -->
      <rect x="36" y="42" width="212" height="58" rx="6" fill="#fafaf8" stroke="#d4d4d0"/>
      <text x="142" y="66" text-anchor="middle" font-size="15" font-weight="700" fill="#18181b" font-family="Arial, sans-serif">{title}</text>
      <text x="142" y="88" text-anchor="middle" font-size="12" font-weight="600" fill="#52525b" font-family="monospace">{doc_num}</text>

      <line x1="36" y1="118" x2="664" y2="118" stroke="#e4e4e0" stroke-width="1.5"/>

      <!-- Recipient & Date -->
      <text x="660" y="146" text-anchor="end" font-size="13" font-weight="700" fill="#27272a" font-family="Arial, sans-serif">לכבוד: מוסך דרום אופנועים בע&quot;מ</text>
      <text x="660" y="168" text-anchor="end" font-size="12" fill="#71717a" font-family="Arial, sans-serif">ח.פ. 514892310  |  א.ת. עמק שרה, באר שבע</text>

      <text x="38" y="146" text-anchor="start" font-size="12" font-weight="600" fill="#27272a" font-family="monospace">{doc_date}</text>
      <text x="38" y="168" text-anchor="start" font-size="11" fill="#71717a" font-family="Arial, sans-serif">מקור — סריקת MotoScan</text>

      <!-- Table Header -->
      <rect x="36" y="196" width="628" height="32" rx="4" fill="#f4f4f1" stroke="#deded9"/>
      <text x="656" y="217" text-anchor="end" font-size="11" font-weight="700" fill="#52525b">#</text>
      <text x="624" y="217" text-anchor="end" font-size="12" font-weight="700" fill="#3f3f46" font-family="Arial, sans-serif">מק&quot;ט ספק</text>
      <text x="478" y="217" text-anchor="end" font-size="12" font-weight="700" fill="#3f3f46" font-family="Arial, sans-serif">תיאור פריט</text>
      <text x="234" y="217" text-anchor="middle" font-size="12" font-weight="700" fill="#3f3f46" font-family="Arial, sans-serif">כמות</text>
      <text x="194" y="217" text-anchor="end" font-size="12" font-weight="700" fill="#3f3f46" font-family="Arial, sans-serif">מחיר יח׳ (₪)</text>
      <text x="110" y="217" text-anchor="end" font-size="12" font-weight="700" fill="#3f3f46" font-family="Arial, sans-serif">סה&quot;כ (₪)</text>

      {''.join(rows_svg)}

      <!-- Totals Box (Left side, clean non-overlapping geometry) -->
      <rect x="36" y="{totals_y}" width="268" height="108" rx="6" fill="#fafaf8" stroke="#deded9"/>
      <text x="288" y="{totals_y + 28}" text-anchor="end" font-size="13" fill="#52525b" font-family="Arial, sans-serif">סה&quot;כ לפני מע&quot;מ</text>
      <text x="52" y="{totals_y + 28}" text-anchor="start" font-size="13" fill="#18181b" font-family="Arial, sans-serif">₪ {sub:,.2f}</text>

      <text x="288" y="{totals_y + 54}" text-anchor="end" font-size="13" fill="#52525b" font-family="Arial, sans-serif">מע&quot;מ ({doc['vat_rate']:g}%)</text>
      <text x="52" y="{totals_y + 54}" text-anchor="start" font-size="13" fill="#18181b" font-family="Arial, sans-serif">₪ {vat:,.2f}</text>

      <line x1="50" y1="{totals_y + 68}" x2="290" y2="{totals_y + 68}" stroke="#d4d4d0"/>
      <text x="288" y="{totals_y + 92}" text-anchor="end" font-size="14" font-weight="700" fill="#18181b" font-family="Arial, sans-serif">סה&quot;כ לתשלום</text>
      <text x="52" y="{totals_y + 92}" text-anchor="start" font-size="15" font-weight="700" fill="#c2410c" font-family="Arial, sans-serif">₪ {tot:,.2f}</text>

      <!-- Subtle Warehouse Stamp -->
      <g transform="translate(476, {totals_y + 24}) rotate(-5)">
        <rect x="0" y="0" width="166" height="56" rx="5" fill="none" stroke="#52525b" stroke-width="1.6" stroke-dasharray="4 2" opacity="0.5"/>
        <text x="83" y="25" text-anchor="middle" font-size="12" font-weight="700" fill="#3f3f46" opacity="0.65" font-family="Arial, sans-serif">התקבל במחסן המוסך</text>
        <text x="83" y="43" text-anchor="middle" font-size="11" fill="#52525b" opacity="0.65" font-family="monospace">{doc_date}</text>
      </g>
    </svg>"""
