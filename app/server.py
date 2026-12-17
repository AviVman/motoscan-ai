#!/usr/bin/env python3
import base64
import hashlib
import json
import mimetypes
import os
import sys
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# Ensure local imports resolve cleanly regardless of cwd
APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

from db import (
    DEFAULT_TENANT_ID,
    DEFAULT_USER_ID,
    ROLE_DEFAULT_PERMISSIONS,
    default_permissions_for_role,
    get_conn,
    init_db,
    normalize_sku,
    now_iso,
    reset_db,
)
from services import (
    DEMO_SCENARIOS,
    GEMINI_API_KEY,
    GEMINI_MODEL,
    add_audit_log,
    detect_order_columns,
    export_approved_batch_csv,
    export_document_csv,
    extract_with_gemini,
    import_orders_csv,
    import_orders_with_mapping,
    ingest_extracted_document,
    match_line_to_orders,
    parse_spreadsheet_bytes,
    recalculate_document_totals,
    render_demo_invoice_svg,
)

STATIC_DIR = os.path.join(APP_DIR, "static")
PORT = int(os.environ.get("PORT", "8080"))


def row_to_dict(row) -> dict:
    return dict(row) if row is not None else {}


class MotoScanHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:
        # Concise server log
        sys.stdout.write(f"[MotoScan] {self.address_string()} - {format % args}\n")
        sys.stdout.flush()

    def send_json(self, data: dict | list, status: int = 200) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def send_bytes(self, data: bytes, content_type: str, status: int = 200, extra_headers: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def get_active_user(self, conn) -> dict:
        req_uid = (self.headers.get("X-User-Id") or "").strip() or DEFAULT_USER_ID
        row = conn.execute(
            "SELECT * FROM users WHERE id=? AND tenant_id=? AND is_active=1",
            (req_uid, DEFAULT_TENANT_ID),
        ).fetchone()
        if not row:
            row = conn.execute(
                "SELECT * FROM users WHERE id=? AND tenant_id=?",
                (DEFAULT_USER_ID, DEFAULT_TENANT_ID),
            ).fetchone()
        if not row:
            return {
                "id": DEFAULT_USER_ID,
                "full_name": "מנהל מוסך",
                "email": "",
                "role": "admin",
                "is_active": 1,
                "permissions": default_permissions_for_role("admin"),
            }
        d = dict(row)
        perms = default_permissions_for_role(d["role"])
        try:
            stored = json.loads(d.get("permissions_json") or "{}")
            if isinstance(stored, dict):
                perms.update({k: bool(v) for k, v in stored.items()})
        except Exception:
            pass
        d["permissions"] = perms
        return d

    def list_users_clean(self, conn) -> list[dict]:
        rows = conn.execute(
            "SELECT * FROM users WHERE tenant_id=? ORDER BY CASE role WHEN 'admin' THEN 1 WHEN 'staff' THEN 2 ELSE 3 END, created_at ASC",
            (DEFAULT_TENANT_ID,),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            perms = default_permissions_for_role(d["role"])
            try:
                stored = json.loads(d.get("permissions_json") or "{}")
                if isinstance(stored, dict):
                    perms.update({k: bool(v) for k, v in stored.items()})
            except Exception:
                pass
            d["permissions"] = perms
            out.append(d)
        return out

    def require_perm(self, conn, perm_key: str, action_label: str) -> dict | None:
        user = self.get_active_user(conn)
        if not user["permissions"].get(perm_key, False):
            self.send_json(
                {"error": f"אין לך הרשאה ל{action_label} ({user['full_name']}). פנה למנהל המוסך."},
                status=403,
            )
            return None
        return user

    def read_json_body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/api/health":
            return self.send_json(
                {
                    "ok": True,
                    "ai_mode": "gemini_live" if GEMINI_API_KEY else "demo_ready",
                    "model": GEMINI_MODEL,
                }
            )

        if path == "/api/dashboard":
            return self.handle_dashboard()

        if path == "/api/documents":
            return self.handle_list_documents(qs)

        if path.startswith("/api/documents/"):
            parts = path.strip("/").split("/")
            # /api/documents/<id>
            if len(parts) == 3:
                return self.handle_get_document(parts[2])
            # /api/documents/<id>/preview.svg
            if len(parts) == 4 and parts[3] == "preview.svg":
                hl_raw = (qs.get("highlight") or [""])[0]
                hl = int(hl_raw) if hl_raw.isdigit() else None
                conn = get_conn()
                svg = render_demo_invoice_svg(conn, parts[2], highlight_line=hl)
                conn.close()
                return self.send_bytes(svg.encode("utf-8"), "image/svg+xml; charset=utf-8")
            # /api/documents/<id>/export.csv
            if len(parts) == 4 and parts[3] == "export.csv":
                enc = (qs.get("encoding") or ["utf-8-bom"])[0]
                return self.handle_export_csv(parts[2], encoding=enc)

        if path == "/api/exports/approved.csv":
            enc = (qs.get("encoding") or ["utf-8-bom"])[0]
            return self.handle_export_approved_batch(encoding=enc)

        if path == "/api/orders":
            return self.handle_list_orders()

        if path == "/api/orders/sample.csv":
            sample = (
                "\ufeffמספר הזמנה,ספק,מק\"ט,תיאור,כמות מוזמנת,מחיר קנייה,מחיר מכירה\n"
                "PO-40901,מטרו מוטור שיווק (חלפים),5GH-13440-61,מסנן שמן מקורי ימאהה,12,52.00,95.00\n"
                "PO-40901,מטרו מוטור שיווק (חלפים),1WS-25805-00,רפידות בלם קדמיות ימאהה,6,148.00,265.00\n"
                "PO-40902,עופר אבניר חלקי חילוף בע\"מ,CR9EIA-9,מצת אירידיום NGK,10,62.00,115.00\n"
            ).encode("utf-8")
            return self.send_bytes(
                sample,
                "text/csv; charset=utf-8",
                extra_headers={"Content-Disposition": 'attachment; filename="nesher_orders_sample.csv"'},
            )

        if path == "/api/settings":
            return self.handle_get_settings()

        if path == "/api/users":
            return self.handle_list_users()

        # Static files
        return self.serve_static(path)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        try:
            if path == "/api/documents/scan-demo":
                return self.handle_scan_demo()
            if path == "/api/documents/upload":
                return self.handle_upload_document()
            if path.startswith("/api/documents/") and path.endswith("/approve"):
                doc_id = path.strip("/").split("/")[2]
                return self.handle_approve_document(doc_id)
            if path.startswith("/api/documents/") and path.endswith("/reopen"):
                doc_id = path.strip("/").split("/")[2]
                return self.handle_reopen_document(doc_id)
            if path.startswith("/api/documents/") and path.endswith("/sync-v2-demo"):
                doc_id = path.strip("/").split("/")[2]
                return self.handle_sync_v2_demo(doc_id)
            if path == "/api/orders/import-csv":
                return self.handle_import_orders_csv()
            if path == "/api/orders/preview-file":
                return self.handle_preview_orders_file()
            if path == "/api/orders/commit-file":
                return self.handle_commit_orders_file()
            if path == "/api/pricing-rules":
                return self.handle_update_pricing_rule()
            if path == "/api/users":
                return self.handle_create_user()
            if path == "/api/demo/reset":
                conn = get_conn()
                if not self.require_perm(conn, "can_manage_users", "איפוס נתוני הדגמה"):
                    conn.close()
                    return
                conn.close()
                reset_db()
                return self.send_json({"ok": True})
        except Exception as exc:
            return self.send_json({"error": str(exc)}, status=400)

        return self.send_json({"error": "Not found"}, status=404)

    def do_PATCH(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        parts = parsed.path.strip("/").split("/")
        # /api/documents/<doc_id>/lines/<line_id>
        if len(parts) == 5 and parts[0] == "api" and parts[1] == "documents" and parts[3] == "lines":
            try:
                return self.handle_update_line(parts[2], parts[4])
            except Exception as exc:
                return self.send_json({"error": str(exc)}, status=400)
        # /api/users/<user_id>
        if len(parts) == 3 and parts[0] == "api" and parts[1] == "users":
            try:
                return self.handle_update_user(parts[2])
            except Exception as exc:
                return self.send_json({"error": str(exc)}, status=400)
        return self.send_json({"error": "Not found"}, status=404)

    def do_DELETE(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        parts = parsed.path.strip("/").split("/")
        if len(parts) == 3 and parts[0] == "api" and parts[1] == "sku-mappings":
            conn = get_conn()
            if not self.require_perm(conn, "can_edit_lines", "ניהול מיפויי מק\"טים"):
                conn.close()
                return
            conn.execute("DELETE FROM supplier_sku_mappings WHERE id=? AND tenant_id=?", (parts[2], DEFAULT_TENANT_ID))
            conn.commit()
            conn.close()
            return self.send_json({"ok": True})
        if len(parts) == 3 and parts[0] == "api" and parts[1] == "users":
            return self.handle_delete_user(parts[2])
        return self.send_json({"error": "Not found"}, status=404)

    # --- Handlers ---

    def handle_dashboard(self) -> None:
        conn = get_conn()
        docs = [
            dict(r)
            for r in conn.execute(
                """
                SELECT d.*,
                       (SELECT COUNT(*) FROM document_lines dl WHERE dl.document_id = d.id) AS line_count,
                       (SELECT COUNT(*) FROM document_lines dl WHERE dl.document_id = d.id AND dl.match_status NOT IN ('matched', 'non_inventory')) AS exception_count
                FROM documents d
                WHERE d.tenant_id=?
                ORDER BY d.created_at DESC
                """,
                (DEFAULT_TENANT_ID,),
            ).fetchall()
        ]
        tenant = dict(conn.execute("SELECT * FROM tenants WHERE id=?", (DEFAULT_TENANT_ID,)).fetchone())
        mappings_count = conn.execute(
            "SELECT COUNT(*) FROM supplier_sku_mappings WHERE tenant_id=?", (DEFAULT_TENANT_ID,)
        ).fetchone()[0]
        open_orders_count = conn.execute(
            "SELECT COUNT(*) FROM orders WHERE tenant_id=? AND status IN ('open', 'partially_received')",
            (DEFAULT_TENANT_ID,),
        ).fetchone()[0]
        current_user = self.get_active_user(conn)
        users_list = self.list_users_clean(conn)
        conn.close()

        stats = {
            "total_documents": len(docs),
            "pending_review": sum(1 for d in docs if d["status"] in ("needs_review", "has_exceptions")),
            "has_exceptions": sum(1 for d in docs if d["status"] == "has_exceptions"),
            "approved_ready": sum(1 for d in docs if d["status"] == "approved"),
            "completed": sum(1 for d in docs if d["status"] in ("exported", "synced_to_nesher")),
            "learned_skus": mappings_count,
            "open_orders": open_orders_count,
        }

        self.send_json(
            {
                "tenant": tenant,
                "current_user": current_user,
                "users": users_list,
                "ai_mode": "gemini_live" if GEMINI_API_KEY else "demo_ready",
                "stats": stats,
                "recent_documents": docs[:10],
                "demo_scenarios": [{"id": s["id"], "title": s["title"], "supplier_name": s["supplier_name"]} for s in DEMO_SCENARIOS],
            }
        )

    def handle_list_documents(self, qs: dict) -> None:
        status_filter = (qs.get("status") or [""])[0].strip()
        q = (qs.get("q") or [""])[0].strip()

        conn = get_conn()
        sql = """
            SELECT d.*,
                   (SELECT COUNT(*) FROM document_lines dl WHERE dl.document_id = d.id) AS line_count,
                   (SELECT COUNT(*) FROM document_lines dl WHERE dl.document_id = d.id AND dl.match_status NOT IN ('matched', 'non_inventory')) AS exception_count
            FROM documents d
            WHERE d.tenant_id=?
        """
        params: list = [DEFAULT_TENANT_ID]
        if status_filter and status_filter != "all":
            sql += " AND d.status=?"
            params.append(status_filter)
        if q:
            like = f"%{q}%"
            sql += """
                AND (
                    d.doc_number LIKE ?
                    OR d.extracted_supplier_name LIKE ?
                    OR EXISTS (
                        SELECT 1 FROM document_lines dl
                        WHERE dl.document_id = d.id
                          AND (dl.raw_sku LIKE ? OR dl.matched_internal_sku LIKE ? OR dl.description LIKE ? OR dl.matched_order_number LIKE ?)
                    )
                )
            """
            params.extend([like, like, like, like, like, like])
        sql += " ORDER BY d.created_at DESC"
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
        conn.close()
        self.send_json({"documents": rows})

    def handle_get_document(self, doc_id: str) -> None:
        conn = get_conn()
        doc = conn.execute("SELECT * FROM documents WHERE id=? AND tenant_id=?", (doc_id, DEFAULT_TENANT_ID)).fetchone()
        if not doc:
            conn.close()
            return self.send_json({"error": "מסמך לא נמצא"}, status=404)

        lines = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM document_lines WHERE document_id=? ORDER BY line_number ASC",
                (doc_id,),
            ).fetchall()
        ]
        open_order_lines = [
            dict(r)
            for r in conn.execute(
                """
                SELECT ol.id, o.order_number, ol.internal_sku, ol.description, ol.ordered_qty, ol.expected_purchase_price, ol.catalog_sale_price
                FROM order_lines ol
                JOIN orders o ON o.id = ol.order_id
                WHERE ol.tenant_id=? AND o.status IN ('open', 'partially_received')
                ORDER BY o.order_number, ol.line_number
                """,
                (DEFAULT_TENANT_ID,),
            ).fetchall()
        ]
        audits = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM audit_logs WHERE tenant_id=? AND entity_id=? ORDER BY created_at DESC LIMIT 20",
                (DEFAULT_TENANT_ID, doc_id),
            ).fetchall()
        ]
        conn.close()
        self.send_json(
            {
                "document": dict(doc),
                "lines": lines,
                "open_order_lines": open_order_lines,
                "audit_logs": audits,
            }
        )

    def handle_scan_demo(self) -> None:
        conn = get_conn()
        if not self.require_perm(conn, "can_scan", "צילום או סריקת תעודות"):
            conn.close()
            return
        body = self.read_json_body()
        scenario_id = body.get("scenario_id") or DEMO_SCENARIOS[0]["id"]
        scenario = next((s for s in DEMO_SCENARIOS if s["id"] == scenario_id), DEMO_SCENARIOS[0])

        # Generate a unique doc number suffix so presenter can run the demo multiple times cleanly
        cloned = json.loads(json.dumps(scenario))
        cloned["doc_number"] = f"{scenario['doc_number']}-{uuid.uuid4().hex[:2].upper()}"

        result = ingest_extracted_document(
            conn,
            cloned,
            file_hash=hashlib.sha256(f"{scenario_id}-{uuid.uuid4()}".encode()).hexdigest(),
            ocr_model="gemini-2.5-flash (Demo)",
        )
        conn.close()
        self.send_json(result, status=201)

    def handle_upload_document(self) -> None:
        conn = get_conn()
        if not self.require_perm(conn, "can_scan", "העלאת תעודות"):
            conn.close()
            return
        body = self.read_json_body()
        data_url = body.get("data_url") or ""
        mime_type = body.get("mime_type") or "image/jpeg"
        filename = body.get("filename") or "scan.jpg"

        if "," not in data_url:
            conn.close()
            return self.send_json({"error": "קובץ לא תקין"}, status=400)

        header, b64_part = data_url.split(",", 1)
        if header.startswith("data:") and ";" in header:
            mime_type = header.split(";")[0].replace("data:", "")
        raw_bytes = base64.b64decode(b64_part)
        file_hash = hashlib.sha256(raw_bytes).hexdigest()

        extracted = extract_with_gemini(raw_bytes, mime_type)
        used_model = GEMINI_MODEL
        if not extracted:
            # Graceful fallback when GEMINI_API_KEY is not configured during offline client demo
            extracted = json.loads(json.dumps(DEMO_SCENARIOS[0]))
            extracted["doc_number"] = f"SCAN-{uuid.uuid4().hex[:4].upper()}"
            used_model = "Demo Extractor (הגדר GEMINI_API_KEY לחילוץ חי)"

        # Only store inline preview if image and <= 2.5MB
        stored_preview = data_url if (mime_type.startswith("image/") and len(raw_bytes) <= 2_500_000) else None
        result = ingest_extracted_document(conn, extracted, file_hash=file_hash, ocr_model=used_model, uploaded_data_url=stored_preview)
        conn.close()
        self.send_json({**result, "filename": filename, "used_model": used_model}, status=201)

    def handle_update_line(self, doc_id: str, line_id: str) -> None:
        body = self.read_json_body()
        conn = get_conn()
        # Allow manual_entered_v1 checkbox for anyone with export/view; require can_edit_lines for actual edits
        is_only_check = list(body.keys()) == ["manual_entered_v1"]
        user = self.require_perm(
            conn,
            "can_export_nesher" if is_only_check else "can_edit_lines",
            "סימון הזנה" if is_only_check else "עריכת כמויות, מק\"טים ומחירים",
        )
        if not user:
            conn.close()
            return
        doc = conn.execute("SELECT * FROM documents WHERE id=? AND tenant_id=?", (doc_id, DEFAULT_TENANT_ID)).fetchone()
        line = conn.execute("SELECT * FROM document_lines WHERE id=? AND document_id=?", (line_id, doc_id)).fetchone()
        if not doc or not line:
            conn.close()
            return self.send_json({"error": "שורה לא נמצאה"}, status=404)

        matched_internal_sku = body.get("matched_internal_sku", line["matched_internal_sku"])
        received_qty = float(body.get("received_qty", line["received_qty"]))
        unit_purchase_price = float(body.get("unit_purchase_price", line["unit_purchase_price"]))
        line_discount_pct = float(body.get("line_discount_pct", line["line_discount_pct"]))
        approved_sale_price = float(body.get("approved_sale_price", line["approved_sale_price"] or 0))
        manual_entered_v1 = 1 if body.get("manual_entered_v1", bool(line["manual_entered_v1"])) else 0
        save_sku_mapping = bool(body.get("save_sku_mapping", False))

        line_total = round(received_qty * unit_purchase_price * (1.0 - line_discount_pct / 100.0), 2)

        # Save learned SKU mapping if requested and supplier is known
        if save_sku_mapping and doc["supplier_id"] and line["raw_sku"] and matched_internal_sku:
            norm_sup = normalize_sku(line["raw_sku"])
            existing = conn.execute(
                """
                SELECT id, usage_count FROM supplier_sku_mappings
                WHERE tenant_id=? AND supplier_id=? AND supplier_sku_normalized=?
                """,
                (DEFAULT_TENANT_ID, doc["supplier_id"], norm_sup),
            ).fetchone()
            if existing:
                conn.execute(
                    "UPDATE supplier_sku_mappings SET internal_sku=?, usage_count=?, updated_at=? WHERE id=?",
                    (matched_internal_sku.strip(), existing["usage_count"] + 1, now_iso(), existing["id"]),
                )
            else:
                conn.execute(
                    "INSERT INTO supplier_sku_mappings VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        f"map-{uuid.uuid4().hex[:8]}",
                        DEFAULT_TENANT_ID,
                        doc["supplier_id"],
                        line["raw_sku"],
                        norm_sup,
                        matched_internal_sku.strip(),
                        line["description"],
                        1,
                        now_iso(),
                    ),
                )
            add_audit_log(
                conn,
                "document",
                doc_id,
                "sku_mapped",
                f"נשמר מיפוי מק\"ט לומד: {line['raw_sku']} ← {matched_internal_sku.strip()}",
                {"raw_sku": line["raw_sku"], "internal_sku": matched_internal_sku.strip()},
            )

        # Re-evaluate match against open orders using the updated internal SKU
        effective_sku = matched_internal_sku or line["raw_sku"]
        rematch = match_line_to_orders(
            conn,
            doc["supplier_id"],
            effective_sku,
            received_qty,
            unit_purchase_price,
            line["description"] or "",
        )

        # If user explicitly confirmed price/qty via UI, allow resolving status if requested
        new_status = body.get("match_status") or rematch["match_status"]

        conn.execute(
            """
            UPDATE document_lines
            SET matched_internal_sku=?,
                matched_order_number=?,
                matched_order_line_id=?,
                ordered_qty=?,
                expected_purchase_price=?,
                received_qty=?,
                unit_purchase_price=?,
                line_discount_pct=?,
                line_total=?,
                approved_sale_price=?,
                match_status=?,
                manual_entered_v1=?
            WHERE id=?
            """,
            (
                rematch["matched_internal_sku"] or matched_internal_sku,
                rematch["matched_order_number"],
                rematch["matched_order_line_id"],
                rematch["ordered_qty"],
                rematch["expected_purchase_price"],
                received_qty,
                unit_purchase_price,
                line_discount_pct,
                line_total,
                approved_sale_price,
                new_status,
                manual_entered_v1,
                line_id,
            ),
        )

        recalculate_document_totals(conn, doc_id)

        # Auto-sync document status between has_exceptions and needs_review while open
        if doc["status"] in ("has_exceptions", "needs_review"):
            exc_cnt = conn.execute(
                "SELECT COUNT(*) FROM document_lines WHERE document_id=? AND match_status NOT IN ('matched', 'non_inventory')",
                (doc_id,),
            ).fetchone()[0]
            updated_doc = conn.execute("SELECT extracted_total, calculated_total FROM documents WHERE id=?", (doc_id,)).fetchone()
            recon_gap = abs(float(updated_doc["extracted_total"] or 0) - float(updated_doc["calculated_total"] or 0))
            next_status = "has_exceptions" if (exc_cnt > 0 or recon_gap > 0.5) else "needs_review"
            conn.execute("UPDATE documents SET status=?, updated_at=? WHERE id=?", (next_status, now_iso(), doc_id))

        if "manual_entered_v1" not in body or len(body) > 1:
            add_audit_log(
                conn,
                "document",
                doc_id,
                "line_updated",
                f"עודכנה שורה {line['line_number']} ({matched_internal_sku or line['raw_sku']}): כמות {received_qty:g}, קנייה ₪{unit_purchase_price:.2f}, מכירה ₪{approved_sale_price:.2f}",
                {"line_id": line_id},
            )

        conn.commit()
        conn.close()
        self.send_json({"ok": True})

    def handle_reopen_document(self, doc_id: str) -> None:
        conn = get_conn()
        user = self.require_perm(conn, "can_approve", "פתיחה מחדש של תעודה מאושרת")
        if not user:
            conn.close()
            return
        doc = conn.execute("SELECT * FROM documents WHERE id=? AND tenant_id=?", (doc_id, DEFAULT_TENANT_ID)).fetchone()
        if not doc:
            conn.close()
            return self.send_json({"error": "מסמך לא נמצא"}, status=404)
        exc_cnt = conn.execute(
            "SELECT COUNT(*) FROM document_lines WHERE document_id=? AND match_status NOT IN ('matched', 'non_inventory')",
            (doc_id,),
        ).fetchone()[0]
        next_status = "has_exceptions" if exc_cnt > 0 else "needs_review"
        conn.execute("UPDATE documents SET status=?, updated_at=? WHERE id=?", (next_status, now_iso(), doc_id))
        add_audit_log(conn, "document", doc_id, "reopened", f"מסמך {doc['doc_number']} נפתח מחדש לעריכה", user_name=user["full_name"])
        conn.commit()
        conn.close()
        self.send_json({"ok": True, "status": next_status})

    def handle_approve_document(self, doc_id: str) -> None:
        conn = get_conn()
        user = self.require_perm(conn, "can_approve", "אישור סופי של תעודה")
        if not user:
            conn.close()
            return
        doc = conn.execute("SELECT * FROM documents WHERE id=? AND tenant_id=?", (doc_id, DEFAULT_TENANT_ID)).fetchone()
        if not doc:
            conn.close()
            return self.send_json({"error": "מסמך לא נמצא"}, status=404)

        ts = now_iso()
        conn.execute(
            "UPDATE documents SET status='approved', approved_by=?, approved_at=?, updated_at=? WHERE id=?",
            (user["full_name"], ts, ts, doc_id),
        )
        add_audit_log(
            conn,
            "document",
            doc_id,
            "approved",
            f"מסמך {doc['doc_number']} אושר סופית ומוכן לייצוא/קליטה בנשר",
            {"total": doc["calculated_total"]},
            user_name=user["full_name"],
        )
        conn.commit()
        conn.close()
        self.send_json({"ok": True, "status": "approved", "approved_at": ts})

    def handle_export_csv(self, doc_id: str, encoding: str = "utf-8-bom") -> None:
        conn = get_conn()
        doc = conn.execute("SELECT * FROM documents WHERE id=? AND tenant_id=?", (doc_id, DEFAULT_TENANT_ID)).fetchone()
        if not doc:
            conn.close()
            return self.send_json({"error": "מסמך לא נמצא"}, status=404)

        filename, csv_bytes, content_type = export_document_csv(conn, doc_id, encoding=encoding)
        if doc["status"] == "approved":
            conn.execute(
                "UPDATE documents SET status='exported', updated_at=? WHERE id=?",
                (now_iso(), doc_id),
            )
            add_audit_log(
                conn,
                "document",
                doc_id,
                "exported",
                f"יוצא קובץ Excel/CSV לנשר ({filename})",
                {"filename": filename, "encoding": encoding},
            )
            conn.commit()
        conn.close()

        self.send_bytes(
            csv_bytes,
            content_type,
            extra_headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    def handle_export_approved_batch(self, encoding: str = "utf-8-bom") -> None:
        conn = get_conn()
        filename, csv_bytes, content_type, exported_ids = export_approved_batch_csv(conn, encoding=encoding)
        if not exported_ids:
            conn.close()
            return self.send_json({"error": "אין תעודות מאושרות הממתינות לייצוא"}, status=400)
        ts = now_iso()
        for doc_id in exported_ids:
            conn.execute("UPDATE documents SET status='exported', updated_at=? WHERE id=?", (ts, doc_id))
            add_audit_log(
                conn,
                "document",
                doc_id,
                "exported",
                f"יוצא בקובץ מרוכז לנשר ({filename})",
                {"filename": filename, "encoding": encoding},
            )
        conn.commit()
        conn.close()
        self.send_bytes(
            csv_bytes,
            content_type,
            extra_headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    def handle_preview_orders_file(self) -> None:
        body = self.read_json_body()
        filename = body.get("filename") or "orders.csv"
        raw_bytes = base64.b64decode(body.get("file_base64") or "")
        headers, rows = parse_spreadsheet_bytes(raw_bytes, filename)
        mapping = detect_order_columns(headers)
        self.send_json(
            {
                "filename": filename,
                "headers": headers,
                "detected_mapping": mapping,
                "preview_rows": rows[:5],
                "total_rows": len(rows),
            }
        )

    def handle_commit_orders_file(self) -> None:
        conn = get_conn()
        user = self.require_perm(conn, "can_export_nesher", "ייבוא קובץ הזמנות מנשר")
        if not user:
            conn.close()
            return
        body = self.read_json_body()
        filename = body.get("filename") or "orders.csv"
        raw_bytes = base64.b64decode(body.get("file_base64") or "")
        mapping = body.get("mapping") or {}
        headers, rows = parse_spreadsheet_bytes(raw_bytes, filename)
        if not mapping:
            mapping = detect_order_columns(headers)
        res = import_orders_with_mapping(conn, rows, mapping, filename)
        conn.close()
        self.send_json(res, status=201)

    def handle_sync_v2_demo(self, doc_id: str) -> None:
        conn = get_conn()
        doc = conn.execute("SELECT * FROM documents WHERE id=? AND tenant_id=?", (doc_id, DEFAULT_TENANT_ID)).fetchone()
        if not doc:
            conn.close()
            return self.send_json({"error": "מסמך לא נמצא"}, status=404)

        nesher_ref = doc["nesher_ref_id"] or f"NSH-API-{uuid.uuid4().hex[:6].upper()}"
        conn.execute(
            "UPDATE documents SET status='synced_to_nesher', nesher_ref_id=?, updated_at=? WHERE id=?",
            (nesher_ref, now_iso(), doc_id),
        )
        add_audit_log(
            conn,
            "document",
            doc_id,
            "synced_v2",
            f"הדמיית V2: נשלח ישירות ל-API של נשר (מזהה קליטה {nesher_ref}, Idempotency: {doc['idempotency_key'][:8]})",
            {"nesher_ref_id": nesher_ref, "idempotency_key": doc["idempotency_key"]},
        )
        conn.commit()
        conn.close()
        self.send_json({"ok": True, "nesher_ref_id": nesher_ref, "status": "synced_to_nesher"})

    def handle_list_orders(self) -> None:
        conn = get_conn()
        orders = [
            dict(r)
            for r in conn.execute(
                """
                SELECT o.*, s.name AS supplier_name
                FROM orders o
                LEFT JOIN suppliers s ON s.id = o.supplier_id
                WHERE o.tenant_id=?
                ORDER BY o.order_date DESC, o.order_number DESC
                """,
                (DEFAULT_TENANT_ID,),
            ).fetchall()
        ]
        for o in orders:
            o["lines"] = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM order_lines WHERE order_id=? ORDER BY line_number ASC",
                    (o["id"],),
                ).fetchall()
            ]
        conn.close()
        self.send_json({"orders": orders})

    def handle_import_orders_csv(self) -> None:
        body = self.read_json_body()
        csv_b64 = body.get("csv_base64") or ""
        raw_bytes = base64.b64decode(csv_b64)
        conn = get_conn()
        res = import_orders_csv(conn, raw_bytes)
        conn.close()
        self.send_json(res, status=201)

    def handle_get_settings(self) -> None:
        conn = get_conn()
        suppliers = [dict(r) for r in conn.execute("SELECT * FROM suppliers WHERE tenant_id=?", (DEFAULT_TENANT_ID,)).fetchall()]
        rules = [
            dict(r)
            for r in conn.execute(
                """
                SELECT pr.*, s.name AS supplier_name
                FROM pricing_rules pr
                LEFT JOIN suppliers s ON s.id = pr.supplier_id
                WHERE pr.tenant_id=?
                ORDER BY pr.priority ASC
                """,
                (DEFAULT_TENANT_ID,),
            ).fetchall()
        ]
        mappings = [
            dict(r)
            for r in conn.execute(
                """
                SELECT m.*, s.name AS supplier_name
                FROM supplier_sku_mappings m
                JOIN suppliers s ON s.id = m.supplier_id
                WHERE m.tenant_id=?
                ORDER BY m.usage_count DESC, m.updated_at DESC
                """,
                (DEFAULT_TENANT_ID,),
            ).fetchall()
        ]
        audits = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM audit_logs WHERE tenant_id=? ORDER BY created_at DESC LIMIT 40",
                (DEFAULT_TENANT_ID,),
            ).fetchall()
        ]
        current_user = self.get_active_user(conn)
        users_list = self.list_users_clean(conn)
        conn.close()
        self.send_json(
            {
                "current_user": current_user,
                "users": users_list,
                "role_defaults": ROLE_DEFAULT_PERMISSIONS,
                "suppliers": suppliers,
                "pricing_rules": rules,
                "sku_mappings": mappings,
                "audit_logs": audits,
                "ai_mode": "gemini_live" if GEMINI_API_KEY else "demo_ready",
                "model": GEMINI_MODEL,
            }
        )

    def handle_update_pricing_rule(self) -> None:
        conn = get_conn()
        user = self.require_perm(conn, "can_edit_pricing", "שינוי כללי תמחור")
        if not user:
            conn.close()
            return
        body = self.read_json_body()
        rule_id = body.get("id")
        if not rule_id:
            conn.close()
            return self.send_json({"error": "חסר מזהה כלל"}, status=400)
        conn.execute(
            """
            UPDATE pricing_rules
            SET markup_pct=?, rounding_step=?, preserve_catalog_price=?, apply_vat_to_sale=?
            WHERE id=? AND tenant_id=?
            """,
            (
                float(body.get("markup_pct", 45)),
                float(body.get("rounding_step", 5)),
                1 if body.get("preserve_catalog_price", True) else 0,
                1 if body.get("apply_vat_to_sale", True) else 0,
                rule_id,
                DEFAULT_TENANT_ID,
            ),
        )
        add_audit_log(conn, "pricing_rule", rule_id, "updated", f"עודכן כלל תמחור (+{body.get('markup_pct')}%)", body, user_name=user["full_name"])
        conn.commit()
        conn.close()
        self.send_json({"ok": True})

    def handle_list_users(self) -> None:
        conn = get_conn()
        current_user = self.get_active_user(conn)
        users_list = self.list_users_clean(conn)
        conn.close()
        self.send_json({"current_user": current_user, "users": users_list, "role_defaults": ROLE_DEFAULT_PERMISSIONS})

    def handle_create_user(self) -> None:
        conn = get_conn()
        actor = self.require_perm(conn, "can_manage_users", "הוספת עובדים והרשאות")
        if not actor:
            conn.close()
            return
        body = self.read_json_body()
        full_name = str(body.get("full_name") or "").strip()
        email = str(body.get("email") or "").strip()
        role = str(body.get("role") or "staff").strip()
        if role not in ROLE_DEFAULT_PERMISSIONS:
            role = "staff"
        if not full_name:
            conn.close()
            return self.send_json({"error": "חובה להזין שם מלא"}, status=400)
        perms = default_permissions_for_role(role)
        if isinstance(body.get("permissions"), dict):
            for k in perms:
                if k in body["permissions"]:
                    perms[k] = bool(body["permissions"][k])
        uid = f"user-{uuid.uuid4().hex[:8]}"
        conn.execute(
            "INSERT INTO users (id, tenant_id, full_name, email, role, permissions_json, is_active, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (uid, DEFAULT_TENANT_ID, full_name, email or f"{uid}@garage.local", role, json.dumps(perms), 1, now_iso()),
        )
        add_audit_log(conn, "user", uid, "created", f"נוסף עובד חדש: {full_name} ({role})", {"role": role, "permissions": perms}, user_name=actor["full_name"])
        conn.commit()
        conn.close()
        self.send_json({"ok": True, "id": uid}, status=201)

    def handle_update_user(self, target_uid: str) -> None:
        conn = get_conn()
        actor = self.require_perm(conn, "can_manage_users", "עדכון הרשאות עובדים")
        if not actor:
            conn.close()
            return
        target = conn.execute("SELECT * FROM users WHERE id=? AND tenant_id=?", (target_uid, DEFAULT_TENANT_ID)).fetchone()
        if not target:
            conn.close()
            return self.send_json({"error": "משתמש לא נמצא"}, status=404)

        body = self.read_json_body()
        new_role = str(body.get("role") or target["role"])
        if new_role not in ROLE_DEFAULT_PERMISSIONS:
            new_role = target["role"]

        perms = default_permissions_for_role(new_role)
        try:
            existing_perms = json.loads(target["permissions_json"] or "{}")
            if "role" not in body and isinstance(existing_perms, dict):
                perms.update({k: bool(v) for k, v in existing_perms.items()})
        except Exception:
            pass
        if isinstance(body.get("permissions"), dict):
            for k in perms:
                if k in body["permissions"]:
                    perms[k] = bool(body["permissions"][k])

        is_active = 1 if body.get("is_active", bool(target["is_active"])) else 0

        # Protect against locking out the primary admin
        if target_uid == DEFAULT_USER_ID:
            is_active = 1
            perms["can_manage_users"] = True

        conn.execute(
            "UPDATE users SET role=?, permissions_json=?, is_active=? WHERE id=? AND tenant_id=?",
            (new_role, json.dumps(perms), is_active, target_uid, DEFAULT_TENANT_ID),
        )
        add_audit_log(
            conn,
            "user",
            target_uid,
            "permissions_updated",
            f"עודכנו הרשאות עבור {target['full_name']}",
            {"role": new_role, "permissions": perms, "is_active": bool(is_active)},
            user_name=actor["full_name"],
        )
        conn.commit()
        conn.close()
        self.send_json({"ok": True})

    def handle_delete_user(self, target_uid: str) -> None:
        conn = get_conn()
        actor = self.require_perm(conn, "can_manage_users", "מחיקת משתמשים")
        if not actor:
            conn.close()
            return
        if target_uid == DEFAULT_USER_ID or target_uid == actor["id"]:
            conn.close()
            return self.send_json({"error": "לא ניתן למחוק את מנהל המערכת הראשי או את עצמך"}, status=400)
        target = conn.execute("SELECT full_name FROM users WHERE id=? AND tenant_id=?", (target_uid, DEFAULT_TENANT_ID)).fetchone()
        conn.execute("DELETE FROM users WHERE id=? AND tenant_id=?", (target_uid, DEFAULT_TENANT_ID))
        if target:
            add_audit_log(conn, "user", target_uid, "deleted", f"הוסר עובד מהמערכת: {target['full_name']}", user_name=actor["full_name"])
        conn.commit()
        conn.close()
        self.send_json({"ok": True})

    def serve_static(self, path: str) -> None:
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        safe_path = os.path.normpath(os.path.join(STATIC_DIR, rel))
        if not safe_path.startswith(STATIC_DIR) or not os.path.isfile(safe_path):
            safe_path = os.path.join(STATIC_DIR, "index.html")
        mime, _ = mimetypes.guess_type(safe_path)
        with open(safe_path, "rb") as f:
            data = f.read()
        self.send_bytes(data, f"{mime or 'application/octet-stream'}; charset=utf-8" if (mime or "").startswith("text/") or mime in ("application/javascript", "application/json") else (mime or "application/octet-stream"))


def main() -> None:
    init_db()
    server = ThreadingHTTPServer(("0.0.0.0", PORT), MotoScanHandler)
    mode = f"LIVE Gemini ({GEMINI_MODEL})" if GEMINI_API_KEY else "DEMO MODE (הגדר GEMINI_API_KEY לחילוץ חי)"
    print(f"MotoScan AI MVP running at http://localhost:{PORT} | Mode: {mode}")
    sys.stdout.flush()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
