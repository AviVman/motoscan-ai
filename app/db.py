import json
import os
import re
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone

DB_PATH = os.environ.get("DB_PATH", os.path.join(os.path.dirname(__file__), "motoscan.db"))
DEFAULT_TENANT_ID = "00000000-0000-0000-0000-000000000001"
DEFAULT_USER_ID = "00000000-0000-0000-0000-000000000010"

ROLE_DEFAULT_PERMISSIONS: dict[str, dict[str, bool]] = {
    "admin": {
        "can_scan": True,
        "can_edit_lines": True,
        "can_approve": True,
        "can_export_nesher": True,
        "can_edit_pricing": True,
        "can_manage_users": True,
    },
    "staff": {
        "can_scan": True,
        "can_edit_lines": True,
        "can_approve": False,
        "can_export_nesher": False,
        "can_edit_pricing": False,
        "can_manage_users": False,
    },
    "viewer": {
        "can_scan": False,
        "can_edit_lines": False,
        "can_approve": False,
        "can_export_nesher": True,
        "can_edit_pricing": False,
        "can_manage_users": False,
    },
}


def default_permissions_for_role(role: str) -> dict[str, bool]:
    return dict(ROLE_DEFAULT_PERMISSIONS.get(role, ROLE_DEFAULT_PERMISSIONS["staff"]))


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalize_sku(sku: str | None) -> str:
    if not sku:
        return ""
    return re.sub(r"[^A-Z0-9]", "", sku.upper().strip())


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db() -> None:
    conn = get_conn()
    cur = conn.cursor()

    cur.executescript(
        """
        CREATE TABLE IF NOT EXISTS tenants (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            business_id TEXT,
            default_vat_pct REAL NOT NULL DEFAULT 18.0,
            last_nesher_sync_at TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL REFERENCES tenants(id),
            full_name TEXT NOT NULL,
            email TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'admin',
            permissions_json TEXT NOT NULL DEFAULT '{}',
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS suppliers (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL REFERENCES tenants(id),
            name TEXT NOT NULL,
            tax_id TEXT,
            nesher_supplier_code TEXT,
            aliases_json TEXT NOT NULL DEFAULT '[]',
            default_prices_incl_vat INTEGER NOT NULL DEFAULT 0,
            default_currency TEXT NOT NULL DEFAULT 'ILS',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS supplier_sku_mappings (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL REFERENCES tenants(id),
            supplier_id TEXT NOT NULL REFERENCES suppliers(id),
            supplier_sku_raw TEXT NOT NULL,
            supplier_sku_normalized TEXT NOT NULL,
            internal_sku TEXT NOT NULL,
            internal_description TEXT,
            usage_count INTEGER NOT NULL DEFAULT 1,
            updated_at TEXT NOT NULL,
            UNIQUE(tenant_id, supplier_id, supplier_sku_normalized)
        );

        CREATE TABLE IF NOT EXISTS pricing_rules (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL REFERENCES tenants(id),
            supplier_id TEXT REFERENCES suppliers(id),
            name TEXT NOT NULL,
            priority INTEGER NOT NULL DEFAULT 100,
            preserve_catalog_price INTEGER NOT NULL DEFAULT 1,
            markup_pct REAL NOT NULL DEFAULT 45.0,
            apply_vat_to_sale INTEGER NOT NULL DEFAULT 1,
            rounding_step REAL NOT NULL DEFAULT 5.0,
            is_active INTEGER NOT NULL DEFAULT 1
        );

        CREATE TABLE IF NOT EXISTS orders (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL REFERENCES tenants(id),
            supplier_id TEXT REFERENCES suppliers(id),
            order_number TEXT NOT NULL,
            order_date TEXT,
            status TEXT NOT NULL DEFAULT 'open',
            source TEXT NOT NULL DEFAULT 'file_import',
            created_at TEXT NOT NULL,
            UNIQUE(tenant_id, order_number)
        );

        CREATE TABLE IF NOT EXISTS order_lines (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL REFERENCES tenants(id),
            order_id TEXT NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
            line_number INTEGER NOT NULL,
            internal_sku TEXT NOT NULL,
            internal_sku_normalized TEXT NOT NULL,
            supplier_sku_normalized TEXT,
            description TEXT,
            ordered_qty REAL NOT NULL,
            previously_received_qty REAL NOT NULL DEFAULT 0,
            expected_purchase_price REAL,
            catalog_sale_price REAL
        );

        CREATE TABLE IF NOT EXISTS documents (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL REFERENCES tenants(id),
            supplier_id TEXT REFERENCES suppliers(id),
            doc_type TEXT NOT NULL DEFAULT 'delivery_note',
            extracted_supplier_name TEXT,
            extracted_supplier_tax TEXT,
            doc_number TEXT,
            doc_date TEXT,
            currency TEXT NOT NULL DEFAULT 'ILS',
            vat_rate REAL NOT NULL DEFAULT 18.0,
            prices_include_vat INTEGER NOT NULL DEFAULT 0,
            doc_discount_pct REAL NOT NULL DEFAULT 0,
            extracted_subtotal REAL,
            extracted_vat REAL,
            extracted_total REAL,
            calculated_total REAL,
            status TEXT NOT NULL DEFAULT 'needs_review',
            file_hash TEXT NOT NULL,
            ocr_model TEXT,
            raw_ocr_json TEXT,
            nesher_ref_id TEXT,
            idempotency_key TEXT NOT NULL,
            approved_by TEXT,
            approved_at TEXT,
            notes TEXT,
            preview_image_url TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS document_lines (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL REFERENCES tenants(id),
            document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            line_number INTEGER NOT NULL,
            raw_sku TEXT,
            normalized_sku TEXT,
            matched_internal_sku TEXT,
            matched_order_number TEXT,
            matched_order_line_id TEXT REFERENCES order_lines(id) ON DELETE SET NULL,
            description TEXT,
            ordered_qty REAL,
            received_qty REAL NOT NULL DEFAULT 0,
            expected_purchase_price REAL,
            unit_purchase_price REAL NOT NULL DEFAULT 0,
            line_discount_pct REAL NOT NULL DEFAULT 0,
            line_total REAL NOT NULL DEFAULT 0,
            suggested_sale_price REAL,
            approved_sale_price REAL,
            ocr_confidence REAL NOT NULL DEFAULT 0.95,
            match_status TEXT NOT NULL DEFAULT 'unmatched_sku',
            is_non_inventory INTEGER NOT NULL DEFAULT 0,
            manual_entered_v1 INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS document_pages (
            id TEXT PRIMARY KEY,
            document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            page_number INTEGER NOT NULL,
            storage_filename TEXT NOT NULL,
            mime_type TEXT NOT NULL,
            original_filename TEXT,
            file_size_bytes INTEGER NOT NULL DEFAULT 0,
            sha256_hash TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(document_id, page_number)
        );

        CREATE TABLE IF NOT EXISTS audit_logs (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL REFERENCES tenants(id),
            entity_type TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            action TEXT NOT NULL,
            user_name TEXT NOT NULL,
            summary TEXT NOT NULL,
            details_json TEXT,
            created_at TEXT NOT NULL
        );
        """
    )

    conn.commit()
    # Safe migration for existing SQLite databases created before permissions_json / last_nesher_sync_at
    tenant_cols = {r["name"] for r in cur.execute("PRAGMA table_info(tenants)").fetchall()}
    if "last_nesher_sync_at" not in tenant_cols:
        cur.execute("ALTER TABLE tenants ADD COLUMN last_nesher_sync_at TEXT")
        stale_ts = (datetime.now(timezone.utc) - timedelta(hours=28)).isoformat()
        cur.execute("UPDATE tenants SET last_nesher_sync_at=? WHERE last_nesher_sync_at IS NULL", (stale_ts,))

    user_cols = {r["name"] for r in cur.execute("PRAGMA table_info(users)").fetchall()}
    if "permissions_json" not in user_cols:
        cur.execute("ALTER TABLE users ADD COLUMN permissions_json TEXT NOT NULL DEFAULT '{}'")
    if "is_active" not in user_cols:
        cur.execute("ALTER TABLE users ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1")
    for u in cur.execute("SELECT id, role, permissions_json FROM users").fetchall():
        if not u["permissions_json"] or u["permissions_json"] == "{}":
            cur.execute(
                "UPDATE users SET permissions_json=? WHERE id=?",
                (json.dumps(default_permissions_for_role(u["role"])), u["id"]),
            )
    conn.commit()
    seed_demo_data(conn)
    conn.close()


def reset_db() -> None:
    if os.path.exists(DB_PATH):
        os.remove(DB_PATH)
    init_db()


def seed_demo_data(conn: sqlite3.Connection) -> None:
    cur = conn.cursor()
    if cur.execute("SELECT COUNT(*) FROM tenants").fetchone()[0] > 0:
        return

    ts = now_iso()
    stale_sync_ts = (datetime.now(timezone.utc) - timedelta(hours=28)).isoformat()
    cur.execute(
        "INSERT INTO tenants (id, name, business_id, default_vat_pct, last_nesher_sync_at, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (DEFAULT_TENANT_ID, "מוסך דרום אופנועים בע\"מ", "514892310", 18.0, stale_sync_ts, ts),
    )
    cur.executemany(
        "INSERT INTO users (id, tenant_id, full_name, email, role, permissions_json, is_active, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                DEFAULT_USER_ID,
                DEFAULT_TENANT_ID,
                "אבי כהן (מנהל מוסך)",
                "avi@darom-moto.co.il",
                "admin",
                json.dumps(default_permissions_for_role("admin")),
                1,
                ts,
            ),
            (
                "user-staff-001",
                DEFAULT_TENANT_ID,
                "דני לוי (מחסנאי)",
                "dani@darom-moto.co.il",
                "staff",
                json.dumps(default_permissions_for_role("staff")),
                1,
                ts,
            ),
            (
                "user-viewer-001",
                DEFAULT_TENANT_ID,
                "מיכל שרון (הנהלת חשבונות)",
                "michal@darom-moto.co.il",
                "viewer",
                json.dumps(default_permissions_for_role("viewer")),
                1,
                ts,
            ),
        ],
    )

    # Suppliers
    sup_metro = "sup-metro-001"
    sup_avnir = "sup-avnir-002"
    sup_ofnoit = "sup-ofnoit-003"
    suppliers = [
        (sup_metro, DEFAULT_TENANT_ID, "מטרו מוטור שיווק (חלפים)", "511234567", "S-104", json.dumps(["מטרו מוטור", "Metro Motor"]), 0, "ILS", ts),
        (sup_avnir, DEFAULT_TENANT_ID, "עופר אבניר חלקי חילוף בע\"מ", "512345678", "S-208", json.dumps(["עופר אבניר", "Ofer Avnir"]), 0, "ILS", ts),
        (sup_ofnoit, DEFAULT_TENANT_ID, "אופנועית סחר ואביזרים", "513456789", "S-315", json.dumps(["אופנועית", "Ofnoit"]), 0, "ILS", ts),
    ]
    cur.executemany(
        "INSERT INTO suppliers VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        suppliers,
    )

    # Pricing rules
    cur.executemany(
        "INSERT INTO pricing_rules VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            ("rule-default", DEFAULT_TENANT_ID, None, "ברירת מחדל מוסך (+45%, עיגול ל-5 ₪)", 100, 1, 45.0, 1, 5.0, 1),
            ("rule-metro", DEFAULT_TENANT_ID, sup_metro, "חלפים מקוריים מטרו (+38%, עיגול ל-5 ₪)", 10, 1, 38.0, 1, 5.0, 1),
            ("rule-ofnoit", DEFAULT_TENANT_ID, sup_ofnoit, "ציוד מתכלה ואביזרים (+55%, עיגול ל-1 ₪)", 20, 0, 55.0, 1, 1.0, 1),
        ],
    )

    # Existing learned SKU mappings
    cur.executemany(
        "INSERT INTO supplier_sku_mappings VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                "map-001",
                DEFAULT_TENANT_ID,
                sup_metro,
                "YAM-5GH-13440-61",
                normalize_sku("YAM-5GH-13440-61"),
                "5GH-13440-61",
                "מסנן שמן מקורי ימאהה",
                14,
                ts,
            ),
            (
                "map-002",
                DEFAULT_TENANT_ID,
                sup_avnir,
                "NGK-CR9EIA9",
                normalize_sku("NGK-CR9EIA9"),
                "CR9EIA-9",
                "מצת אירידיום NGK CR9EIA-9",
                9,
                ts,
            ),
        ],
    )

    # Open Orders from Nesher
    ord_1 = "ord-40812"
    ord_2 = "ord-40819"
    ord_3 = "ord-40825"
    cur.executemany(
        "INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (ord_1, DEFAULT_TENANT_ID, sup_metro, "PO-40812", "2026-12-14", "open", "file_import", ts),
            (ord_2, DEFAULT_TENANT_ID, sup_avnir, "PO-40819", "2026-12-15", "open", "file_import", ts),
            (ord_3, DEFAULT_TENANT_ID, sup_ofnoit, "PO-40825", "2026-12-16", "open", "file_import", ts),
        ],
    )

    order_lines = [
        # PO-40812 (Metro Motor)
        ("ol-1", DEFAULT_TENANT_ID, ord_1, 1, "5GH-13440-61", normalize_sku("5GH-13440-61"), normalize_sku("YAM-5GH-13440-61"), "מסנן שמן מקורי ימאהה MT-07 / Tracer", 10, 0, 52.00, 95.00),
        ("ol-2", DEFAULT_TENANT_ID, ord_1, 2, "1WS-25805-00", normalize_sku("1WS-25805-00"), None, "רפידות בלם קדמיות מקוריות ימאהה", 4, 0, 148.00, 265.00),
        ("ol-3", DEFAULT_TENANT_ID, ord_1, 3, "B7N-14451-00", normalize_sku("B7N-14451-00"), None, "מסנן אוויר מקורי Tenere 700", 3, 0, 118.00, 210.00),
        ("ol-4", DEFAULT_TENANT_ID, ord_1, 4, "90430-14240", normalize_sku("90430-14240"), None, "שייבת ריקון שמן 14 מ\"מ (חבילה)", 20, 0, 6.50, 15.00),
        # PO-40819 (Ofer Avnir)
        ("ol-5", DEFAULT_TENANT_ID, ord_2, 1, "CR9EIA-9", normalize_sku("CR9EIA-9"), normalize_sku("NGK-CR9EIA9"), "מצת אירידיום NGK CR9EIA-9", 8, 0, 62.00, 115.00),
        ("ol-6", DEFAULT_TENANT_ID, ord_2, 2, "DID-525VX3-118", normalize_sku("DID-525VX3-118"), None, "שרשרת הנעה DID 525VX3 זהב 118 חוליות", 2, 0, 345.00, 590.00),
        ("ol-7", DEFAULT_TENANT_ID, ord_2, 3, "MOT-7100-10W40", normalize_sku("MOT-7100-10W40"), None, "שמן מנוע Motul 7100 10W40 סינטטי 4 ליטר", 6, 0, 168.00, 275.00),
        # PO-40825 (Ofnoit)
        ("ol-8", DEFAULT_TENANT_ID, ord_3, 1, "EBC-FA252HH", normalize_sku("EBC-FA252HH"), None, "רפידות בלם EBC סינטר FA252HH", 5, 0, 132.00, 240.00),
        ("ol-9", DEFAULT_TENANT_ID, ord_3, 2, "HF-204", normalize_sku("HF-204"), None, "פילטר שמן Hiflofiltro HF204", 15, 0, 28.00, 55.00),
    ]
    cur.executemany(
        "INSERT INTO order_lines VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        order_lines,
    )

    # Pre-seeded Demo Documents (1 with exceptions awaiting review, 1 approved & ready for export, 1 already exported)
    doc_1 = "doc-demo-101"
    doc_2 = "doc-demo-102"
    doc_3 = "doc-demo-103"

    # Doc 1: Metro Motor Delivery Note - HAS EXCEPTIONS (price jump on brake pads, partial qty on air filter, unknown supplier SKU for oil washer)
    # Lines subtotal: (10*52) + (4*164) + (2*118) + (20*6.50) = 520 + 656 + 236 + 130 = 1542.00; VAT 18% = 277.56; Total = 1819.56
    cur.execute(
        """
        INSERT INTO documents (
            id, tenant_id, supplier_id, doc_type, extracted_supplier_name, extracted_supplier_tax,
            doc_number, doc_date, currency, vat_rate, prices_include_vat, doc_discount_pct,
            extracted_subtotal, extracted_vat, extracted_total, calculated_total, status,
            file_hash, ocr_model, idempotency_key, preview_image_url, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            doc_1, DEFAULT_TENANT_ID, sup_metro, "delivery_note", "מטרו מוטור שיווק (חלפים)", "511234567",
            "DN-88421", "2026-12-16", "ILS", 18.0, 0, 0.0,
            1542.00, 277.56, 1819.56, 1819.56, "has_exceptions",
            "demo-hash-88421", "gemini-2.5-flash", str(uuid.uuid4()),
            f"/api/documents/{doc_1}/preview.svg", ts, ts,
        ),
    )

    cur.executemany(
        "INSERT INTO document_lines VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            ("dl-101-1", DEFAULT_TENANT_ID, doc_1, 1, "YAM-5GH-13440-61", normalize_sku("YAM-5GH-13440-61"), "5GH-13440-61", "PO-40812", "ol-1", "מסנן שמן מקורי ימאהה MT-07 / Tracer", 10, 10, 52.00, 52.00, 0, 520.00, 95.00, 95.00, 0.99, "matched", 0, 0),
            ("dl-101-2", DEFAULT_TENANT_ID, doc_1, 2, "1WS-25805-00", normalize_sku("1WS-25805-00"), "1WS-25805-00", "PO-40812", "ol-2", "רפידות בלם קדמיות מקוריות ימאהה", 4, 4, 148.00, 164.00, 0, 656.00, 265.00, 265.00, 0.96, "price_mismatch", 0, 0),
            ("dl-101-3", DEFAULT_TENANT_ID, doc_1, 3, "B7N-14451-00", normalize_sku("B7N-14451-00"), "B7N-14451-00", "PO-40812", "ol-3", "מסנן אוויר מקורי Tenere 700", 3, 2, 118.00, 118.00, 0, 236.00, 210.00, 210.00, 0.94, "partial_qty", 0, 0),
            ("dl-101-4", DEFAULT_TENANT_ID, doc_1, 4, "MTR-WSH-14MM", normalize_sku("MTR-WSH-14MM"), None, None, None, "שייבת אלומיניום אטימה 14 מ\"מ", None, 20, None, 6.50, 0, 130.00, 15.00, 15.00, 0.78, "unmatched_sku", 0, 0),
        ],
    )

    # Doc 2: Ofer Avnir - APPROVED (ready for V1 CSV export / manual assist / V2 send)
    # Subtotal: (8*62) + (2*345) + (6*168) = 496 + 690 + 1008 = 2194.00; VAT 18% = 394.92; Total = 2588.92
    cur.execute(
        """
        INSERT INTO documents (
            id, tenant_id, supplier_id, doc_type, extracted_supplier_name, extracted_supplier_tax,
            doc_number, doc_date, currency, vat_rate, prices_include_vat, doc_discount_pct,
            extracted_subtotal, extracted_vat, extracted_total, calculated_total, status,
            file_hash, ocr_model, idempotency_key, approved_by, approved_at, preview_image_url, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            doc_2, DEFAULT_TENANT_ID, sup_avnir, "invoice", "עופר אבניר חלקי חילוף בע\"מ", "512345678",
            "INV-2026-9914", "2026-12-15", "ILS", 18.0, 0, 0.0,
            2194.00, 394.92, 2588.92, 2588.92, "approved",
            "demo-hash-9914", "gemini-2.5-flash", str(uuid.uuid4()), "אבי כהן (מנהל מוסך)", ts,
            f"/api/documents/{doc_2}/preview.svg", ts, ts,
        ),
    )
    cur.executemany(
        "INSERT INTO document_lines VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            ("dl-102-1", DEFAULT_TENANT_ID, doc_2, 1, "NGK-CR9EIA9", normalize_sku("NGK-CR9EIA9"), "CR9EIA-9", "PO-40819", "ol-5", "מצת אירידיום NGK CR9EIA-9", 8, 8, 62.00, 62.00, 0, 496.00, 115.00, 115.00, 0.99, "matched", 0, 0),
            ("dl-102-2", DEFAULT_TENANT_ID, doc_2, 2, "DID-525VX3-118", normalize_sku("DID-525VX3-118"), "DID-525VX3-118", "PO-40819", "ol-6", "שרשרת הנעה DID 525VX3 זהב 118 חוליות", 2, 2, 345.00, 345.00, 0, 690.00, 590.00, 590.00, 0.98, "matched", 0, 0),
            ("dl-102-3", DEFAULT_TENANT_ID, doc_2, 3, "MOT-7100-10W40", normalize_sku("MOT-7100-10W40"), "MOT-7100-10W40", "PO-40819", "ol-7", "שמן מנוע Motul 7100 10W40 סינטטי 4 ליטר", 6, 6, 168.00, 168.00, 0, 1008.00, 275.00, 275.00, 0.99, "matched", 0, 0),
        ],
    )

    # Doc 3: Ofnoit - EXPORTED (completed)
    # Subtotal: (5*132) + (15*28) = 660 + 420 = 1080; VAT 18% = 194.40; Total = 1274.40
    cur.execute(
        """
        INSERT INTO documents (
            id, tenant_id, supplier_id, doc_type, extracted_supplier_name, extracted_supplier_tax,
            doc_number, doc_date, currency, vat_rate, prices_include_vat, doc_discount_pct,
            extracted_subtotal, extracted_vat, extracted_total, calculated_total, status,
            file_hash, ocr_model, idempotency_key, nesher_ref_id, approved_by, approved_at, preview_image_url, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            doc_3, DEFAULT_TENANT_ID, sup_ofnoit, "delivery_note", "אופנועית סחר ואביזרים", "513456789",
            "DN-55209", "2026-12-13", "ILS", 18.0, 0, 0.0,
            1080.00, 194.40, 1274.40, 1274.40, "exported",
            "demo-hash-55209", "gemini-2.5-flash", str(uuid.uuid4()), None, "אבי כהן (מנהל מוסך)", ts,
            f"/api/documents/{doc_3}/preview.svg", ts, ts,
        ),
    )
    cur.executemany(
        "INSERT INTO document_lines VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            ("dl-103-1", DEFAULT_TENANT_ID, doc_3, 1, "EBC-FA252HH", normalize_sku("EBC-FA252HH"), "EBC-FA252HH", "PO-40825", "ol-8", "רפידות בלם EBC סינטר FA252HH", 5, 5, 132.00, 132.00, 0, 660.00, 240.00, 240.00, 0.98, "matched", 0, 1),
            ("dl-103-2", DEFAULT_TENANT_ID, doc_3, 2, "HF-204", normalize_sku("HF-204"), "HF-204", "PO-40825", "ol-9", "פילטר שמן Hiflofiltro HF204", 15, 15, 28.00, 28.00, 0, 420.00, 55.00, 55.00, 0.99, "matched", 0, 1),
        ],
    )

    # Audit log entries
    cur.executemany(
        "INSERT INTO audit_logs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (str(uuid.uuid4()), DEFAULT_TENANT_ID, "document", doc_3, "exported", "אבי כהן (מנהל מוסך)", "ייצוא קובץ לנשר הושלם עבור תעודה DN-55209 (אופנועית)", json.dumps({"doc_number": "DN-55209"}), ts),
            (str(uuid.uuid4()), DEFAULT_TENANT_ID, "document", doc_2, "approved", "אבי כהן (מנהל מוסך)", "אושרה חשבונית INV-2026-9914 (עופר אבניר) – 3 שורות בהתאמה מלאה", json.dumps({"doc_number": "INV-2026-9914"}), ts),
            (str(uuid.uuid4()), DEFAULT_TENANT_ID, "document", doc_1, "extracted", "מערכת AI (Gemini)", "פוענחה תעודת משלוח DN-88421 (מטרו מוטור) – זוהו 3 חריגות לבדיקה", json.dumps({"exceptions": 3}), ts),
        ],
    )
    conn.commit()
