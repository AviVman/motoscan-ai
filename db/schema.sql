-- ============================================================================
-- MotoScan AI - PostgreSQL Database Schema (v2.0)
-- Multi-tenant ready (single default tenant in V1)
-- ============================================================================

CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- ============================================================================
-- ENUM TYPES
-- ============================================================================

CREATE TYPE user_role AS ENUM ('admin', 'staff', 'viewer');

CREATE TYPE document_type AS ENUM (
    'delivery_note',    -- תעודת משלוח
    'invoice',          -- חשבונית מס
    'receipt_invoice',  -- חשבונית מס/קבלה
    'credit_note'       -- תעודת זיכוי
);

CREATE TYPE document_status AS ENUM (
    'queued',               -- ממתין לפענוח AI
    'processing',           -- בתהליך פענוח
    'needs_review',         -- פוענח, ממתין לסקירה ואישור
    'has_exceptions',       -- יש חריגות (איזון/כפילות/מק"ט/מחיר)
    'approved',             -- אושר ע"י עובד, ממתין לייצוא/שליחה
    'exported',             -- יוצא לקובץ או הוזן ידנית (V1)
    'synced_to_nesher',     -- נקלט בהצלחה בנשר (V2)
    'failed',               -- כשל בפענוח או בשליחה
    'archived_duplicate'    -- נדחה ככפילות
);

CREATE TYPE line_match_status AS ENUM (
    'matched',              -- התאמה מלאה
    'partial_qty',          -- כמות חלקית
    'qty_mismatch',         -- חריגת כמות (מעבר להזמנה)
    'price_mismatch',       -- חריגת מחיר קנייה
    'unmatched_sku',        -- מק"ט לא מוכר / לא נמצא בהזמנה
    'no_order',             -- פריט ללא הזמנה
    'non_inventory'         -- דמי משלוח / שירות / לא למלאי
);

CREATE TYPE match_method AS ENUM (
    'exact_sku',
    'sku_mapping',
    'fuzzy_suggestion',
    'manual'
);

CREATE TYPE order_source AS ENUM ('file_import', 'nesher_api');

CREATE TYPE order_status AS ENUM ('open', 'partially_received', 'closed', 'cancelled');

CREATE TYPE sync_job_status AS ENUM ('pending', 'in_progress', 'succeeded', 'failed');

-- ============================================================================
-- HELPER FUNCTION: auto-update updated_at
-- ============================================================================

CREATE OR REPLACE FUNCTION set_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- ============================================================================
-- 1. TENANTS & USERS
-- ============================================================================

CREATE TABLE tenants (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name            TEXT NOT NULL,
    business_id     TEXT,                           -- ח.פ. / ע.מ. של המוסך
    default_vat_pct NUMERIC(5,2) NOT NULL DEFAULT 18.00,
    settings_json   JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TRIGGER trg_tenants_updated_at
    BEFORE UPDATE ON tenants FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE users (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    full_name       TEXT NOT NULL,
    email           TEXT NOT NULL,
    password_hash   TEXT,
    role            user_role NOT NULL DEFAULT 'staff',
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (tenant_id, email)
);

CREATE TRIGGER trg_users_updated_at
    BEFORE UPDATE ON users FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- ============================================================================
-- 2. SUPPLIERS & SKU MAPPINGS
-- ============================================================================

CREATE TABLE suppliers (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id               UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    name                    TEXT NOT NULL,
    tax_id                  TEXT,                   -- ח.פ. / עוסק מורשה של הספק
    nesher_supplier_code    TEXT,                   -- קוד ספק בנשר
    aliases                 TEXT[] NOT NULL DEFAULT '{}',
    default_prices_incl_vat BOOLEAN NOT NULL DEFAULT FALSE,
    default_currency        CHAR(3) NOT NULL DEFAULT 'ILS',
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (tenant_id, tax_id)
);

CREATE INDEX idx_suppliers_tenant_name ON suppliers (tenant_id, name);
CREATE INDEX idx_suppliers_name_trgm ON suppliers USING GIN (name gin_trgm_ops);

CREATE TRIGGER trg_suppliers_updated_at
    BEFORE UPDATE ON suppliers FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- טבלת מיפוי מק"טים לומדת: מק"ט ספק <-> מק"ט פנימי בנשר
CREATE TABLE supplier_sku_mappings (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id               UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    supplier_id             UUID NOT NULL REFERENCES suppliers(id) ON DELETE CASCADE,
    supplier_sku_raw        TEXT NOT NULL,
    supplier_sku_normalized TEXT NOT NULL,
    internal_sku            TEXT NOT NULL,
    internal_description    TEXT,
    usage_count             INTEGER NOT NULL DEFAULT 1,
    updated_by              UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (tenant_id, supplier_id, supplier_sku_normalized)
);

CREATE INDEX idx_sku_map_internal ON supplier_sku_mappings (tenant_id, internal_sku);

CREATE TRIGGER trg_sku_map_updated_at
    BEFORE UPDATE ON supplier_sku_mappings FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- ============================================================================
-- 3. PRICING RULES & EXCEL MAPPING PROFILES (V1)
-- ============================================================================

CREATE TABLE pricing_rules (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id               UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    supplier_id             UUID REFERENCES suppliers(id) ON DELETE CASCADE, -- NULL = כלל ברירת מחדל
    name                    TEXT NOT NULL,
    priority                INTEGER NOT NULL DEFAULT 100,                    -- מספר נמוך = עדיפות גבוהה
    preserve_catalog_price  BOOLEAN NOT NULL DEFAULT TRUE,
    markup_pct              NUMERIC(6,2) NOT NULL DEFAULT 50.00,
    apply_vat_to_sale       BOOLEAN NOT NULL DEFAULT TRUE,
    rounding_step           NUMERIC(6,2) NOT NULL DEFAULT 1.00,              -- למשל 1.00 או 5.00 ₪
    is_active               BOOLEAN NOT NULL DEFAULT TRUE,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_pricing_rules_lookup ON pricing_rules (tenant_id, is_active, priority);

CREATE TRIGGER trg_pricing_rules_updated_at
    BEFORE UPDATE ON pricing_rules FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE excel_mapping_profiles (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    profile_type    TEXT NOT NULL CHECK (profile_type IN ('orders_import', 'catalog_import', 'receipts_export')),
    name            TEXT NOT NULL,
    file_encoding   TEXT NOT NULL DEFAULT 'utf-8-bom', -- תמיכה גם ב-'windows-1255' לנשר
    delimiter       TEXT NOT NULL DEFAULT ',',
    column_map_json JSONB NOT NULL,                    -- מיפוי שם עמודה בקובץ -> שדה במערכת
    is_default      BOOLEAN NOT NULL DEFAULT FALSE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TRIGGER trg_excel_profiles_updated_at
    BEFORE UPDATE ON excel_mapping_profiles FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- ============================================================================
-- 4. ORDERS & ORDER LINES (Imported from Nesher in V1 / Synced in V2)
-- ============================================================================

CREATE TABLE order_import_batches (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    uploaded_by     UUID REFERENCES users(id) ON DELETE SET NULL,
    original_name   TEXT NOT NULL,
    storage_key     TEXT,
    rows_imported   INTEGER NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE orders (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    supplier_id     UUID REFERENCES suppliers(id) ON DELETE SET NULL,
    order_number    TEXT NOT NULL,
    order_date      DATE,
    status          order_status NOT NULL DEFAULT 'open',
    source          order_source NOT NULL DEFAULT 'file_import',
    nesher_order_id TEXT,
    import_batch_id UUID REFERENCES order_import_batches(id) ON DELETE SET NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (tenant_id, order_number)
);

CREATE INDEX idx_orders_tenant_status ON orders (tenant_id, status);
CREATE INDEX idx_orders_supplier ON orders (tenant_id, supplier_id);

CREATE TRIGGER trg_orders_updated_at
    BEFORE UPDATE ON orders FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE order_lines (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id               UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    order_id                UUID NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    line_number             INTEGER,
    internal_sku            TEXT NOT NULL,
    internal_sku_normalized TEXT NOT NULL,
    supplier_sku_normalized TEXT,
    description             TEXT,
    ordered_qty             NUMERIC(12,3) NOT NULL,
    previously_received_qty NUMERIC(12,3) NOT NULL DEFAULT 0,
    expected_purchase_price NUMERIC(12,2),
    catalog_sale_price      NUMERIC(12,2),
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_order_lines_order ON order_lines (order_id);
CREATE INDEX idx_order_lines_sku ON order_lines (tenant_id, internal_sku_normalized);
CREATE INDEX idx_order_lines_supplier_sku ON order_lines (tenant_id, supplier_sku_normalized);

CREATE TRIGGER trg_order_lines_updated_at
    BEFORE UPDATE ON order_lines FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- ============================================================================
-- 5. SUPPLIER DOCUMENTS, PAGES & LINES
-- ============================================================================

CREATE TABLE documents (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id               UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    supplier_id             UUID REFERENCES suppliers(id) ON DELETE SET NULL,
    doc_type                document_type NOT NULL DEFAULT 'delivery_note',
    extracted_supplier_name TEXT,
    extracted_supplier_tax  TEXT,
    doc_number              TEXT,
    doc_date                DATE,
    currency                CHAR(3) NOT NULL DEFAULT 'ILS',
    vat_rate                NUMERIC(5,2) NOT NULL DEFAULT 18.00,
    prices_include_vat      BOOLEAN NOT NULL DEFAULT FALSE,
    doc_discount_pct        NUMERIC(5,2) NOT NULL DEFAULT 0,
    doc_discount_amount     NUMERIC(12,2) NOT NULL DEFAULT 0,
    extracted_subtotal      NUMERIC(12,2),
    extracted_vat           NUMERIC(12,2),
    extracted_total         NUMERIC(12,2),
    calculated_total        NUMERIC(12,2),
    reconciliation_diff     NUMERIC(12,2) GENERATED ALWAYS AS
                                (COALESCE(extracted_total, 0) - COALESCE(calculated_total, 0)) STORED,
    status                  document_status NOT NULL DEFAULT 'queued',
    file_hash               TEXT NOT NULL,          -- SHA-256 של הקובץ/סט העמודים לזיהוי כפילות
    ocr_model               TEXT,
    ocr_cost_usd            NUMERIC(10,6),
    raw_ocr_json            JSONB,
    nesher_ref_id           TEXT,                   -- מזהה קליטה מנשר (V2)
    idempotency_key         UUID NOT NULL DEFAULT gen_random_uuid(),
    uploaded_by             UUID REFERENCES users(id) ON DELETE SET NULL,
    approved_by             UUID REFERENCES users(id) ON DELETE SET NULL,
    approved_at             TIMESTAMPTZ,
    notes                   TEXT,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- מניעת כפילות ברמת מסמך (כאשר יש ספק ומספר מסמך והמסמך לא נדחה ככפילות)
CREATE UNIQUE INDEX uq_documents_supplier_docnum
    ON documents (tenant_id, supplier_id, doc_type, doc_number)
    WHERE supplier_id IS NOT NULL
      AND doc_number IS NOT NULL
      AND status <> 'archived_duplicate';

CREATE INDEX idx_documents_tenant_status ON documents (tenant_id, status, created_at DESC);
CREATE INDEX idx_documents_file_hash ON documents (tenant_id, file_hash);
CREATE INDEX idx_documents_doc_number ON documents (tenant_id, doc_number);

CREATE TRIGGER trg_documents_updated_at
    BEFORE UPDATE ON documents FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- עמודי המסמך המקורי (תמיכה במסמכים רב-עמודים ושמירת המקור ללא שינוי)
CREATE TABLE document_pages (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id       UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page_number       INTEGER NOT NULL,
    storage_key       TEXT NOT NULL,                -- נתיב ב-S3/R2
    mime_type         TEXT NOT NULL,
    original_filename TEXT,
    file_size_bytes   BIGINT,
    sha256_hash       TEXT NOT NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (document_id, page_number)
);

-- קישור בין מסמכים (למשל: חשבונית מס מרכזת <-> תעודות משלוח שכבר נקלטו, או זיכוי)
CREATE TABLE document_links (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    source_document_id  UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    target_document_id  UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    link_type           TEXT NOT NULL CHECK (link_type IN ('invoice_for_delivery', 'credit_for_invoice', 'related')),
    created_by          UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (source_document_id, target_document_id, link_type),
    CHECK (source_document_id <> target_document_id)
);

-- שורות פריטים שפוענחו ואושרו במסמך
CREATE TABLE document_lines (
    id                    UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id             UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    document_id           UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    line_number           INTEGER NOT NULL,
    raw_sku               TEXT,
    normalized_sku        TEXT,
    matched_internal_sku  TEXT,
    description           TEXT,
    received_qty          NUMERIC(12,3) NOT NULL DEFAULT 0,
    unit_purchase_price   NUMERIC(12,2),
    line_discount_pct     NUMERIC(5,2) NOT NULL DEFAULT 0,
    line_total            NUMERIC(12,2),
    suggested_sale_price  NUMERIC(12,2),
    approved_sale_price   NUMERIC(12,2),
    ocr_confidence        NUMERIC(4,3),             -- 0.000 - 1.000
    raw_line_json         JSONB,
    match_status          line_match_status NOT NULL DEFAULT 'unmatched_sku',
    is_non_inventory      BOOLEAN NOT NULL DEFAULT FALSE,
    manual_entered_v1     BOOLEAN NOT NULL DEFAULT FALSE, -- סימון שורה במצב "עוזר הזנה" ב-V1
    created_at            TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at            TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (document_id, line_number)
);

CREATE INDEX idx_doc_lines_document ON document_lines (document_id);
CREATE INDEX idx_doc_lines_sku ON document_lines (tenant_id, matched_internal_sku);
CREATE INDEX idx_doc_lines_desc_trgm ON document_lines USING GIN (description gin_trgm_ops);

CREATE TRIGGER trg_doc_lines_updated_at
    BEFORE UPDATE ON document_lines FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- ============================================================================
-- 6. LINE MATCHES (N:M between Document Lines and Order Lines)
-- ============================================================================

CREATE TABLE line_matches (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id         UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    document_line_id  UUID NOT NULL REFERENCES document_lines(id) ON DELETE CASCADE,
    order_line_id     UUID NOT NULL REFERENCES order_lines(id) ON DELETE CASCADE,
    matched_qty       NUMERIC(12,3) NOT NULL,
    qty_diff          NUMERIC(12,3) NOT NULL DEFAULT 0,
    price_diff        NUMERIC(12,2) NOT NULL DEFAULT 0,
    match_method      match_method NOT NULL,
    created_by        UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (document_line_id, order_line_id)
);

CREATE INDEX idx_line_matches_order_line ON line_matches (order_line_id);

-- ============================================================================
-- 7. NESHER SYNC / EXPORT JOBS & AUDIT LOG
-- ============================================================================

CREATE TABLE nesher_sync_jobs (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id         UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    document_id       UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    adapter_mode      TEXT NOT NULL CHECK (adapter_mode IN ('v1_file_export', 'v1_manual_assist', 'v2_api')),
    idempotency_key   UUID NOT NULL,
    status            sync_job_status NOT NULL DEFAULT 'pending',
    attempt_count     INTEGER NOT NULL DEFAULT 0,
    request_payload   JSONB,
    response_payload  JSONB,
    export_file_key   TEXT,                         -- נתיב לקובץ Excel/CSV שנוצר ב-V1
    error_message     TEXT,
    triggered_by      UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (tenant_id, idempotency_key)
);

CREATE TRIGGER trg_sync_jobs_updated_at
    BEFORE UPDATE ON nesher_sync_jobs FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE audit_logs (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id   UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    entity_type TEXT NOT NULL,                      -- 'document', 'document_line', 'sku_mapping', 'pricing_rule'
    entity_id   UUID NOT NULL,
    action      TEXT NOT NULL,                      -- 'created', 'updated', 'approved', 'exported', 'synced'
    user_id     UUID REFERENCES users(id) ON DELETE SET NULL,
    before_json JSONB,
    after_json  JSONB,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_audit_logs_entity ON audit_logs (tenant_id, entity_type, entity_id, created_at DESC);
