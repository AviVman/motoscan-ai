# MotoScan AI | תכנון ארכיטקטורה וסטאק טכנולוגי

מסמך זה מפרט את הארכיטקטורה המומלצת, בחירת הסטאק הטכנולוגי, זרימת עיבוד המסמכים ושכבת האינטגרציה לנשר, בהתאמה ל-[motoscan-ai-spec-v2.md](./motoscan-ai-spec-v2.md).

---

## 1. תרשים ארכיטקטורה כללי

```mermaid
flowchart TB
    subgraph Client["לקוח – PWA (נייד במוסך + דסקטופ במשרד)"]
        UI["Next.js App Router (RTL / Hebrew)"]
        CAM["מצלמה + צילום רב-עמודים + חיתוך"]
        OFFLINE["IndexedDB Offline Queue (Dexie.js)"]
    end

    subgraph Backend["שרת אפליקציה (TypeScript / Node.js)"]
        API["REST / Server Actions API + RBAC"]
        QUEUE["תור עבודות אסינכרוני (pg-boss)"]
        OCR["מנוע חילוץ AI\n(ExtractionProvider Interface)"]
        MATCH["מנוע התאמה ותמחור\n(SKU Normalize + Mapping + Reconciliation)"]
        ADAPTER["שכבת חיבור לנשר\n(NesherAdapter Interface)"]
    end

    subgraph External["שירותים חיצוניים"]
        LLM["Vision LLM API\n(Gemini 2.5 Flash – Zero Retention)"]
        V1FILE["V1: FileAdapter\nייבוא/ייצוא Excel/CSV + עוזר הזנה"]
        V2API["V2: NesherApiAdapter\nAPI ישיר לתבל תוכנה"]
    end

    subgraph Storage["אחסון ונתונים"]
        PG[("PostgreSQL 16+\n(נתונים + pg_trgm + pg-boss)")]
        S3[("Object Storage – R2 / S3\n(ארכיון מסמכים מקוריים מוצפן)")]
    end

    CAM --> OFFLINE --> UI
    UI <--> API
    API <--> PG
    API <--> S3
    API --> QUEUE
    QUEUE --> OCR --> LLM
    OCR --> MATCH --> PG
    API --> ADAPTER
    ADAPTER -.-> V1FILE
    ADAPTER -.-> V2API
```

---

## 2. סטאק טכנולוגי מומלץ

הבחירה מתמקדת ב-**TypeScript מקצה לקצה** כדי לחלוק סכמות ולידציה (`Zod`) בין הממשק, השרת ופלט ה-AI, לצמצם מורכבות תפעולית ב-V1, ולהשאיר נתיב צמיחה נקי ל-V2 ולריבוי מוסכים.

| שכבה | טכנולוגיה מומלצת | למה דווקא זה? |
|---|---|---|
| **Frontend & PWA** | **Next.js (App Router) + React + TypeScript** | מהיר לפיתוח, מצוין לנייד ולדסקטופ, קל לאריזה עתידית ל-APK (TWA/Capacitor). |
| **עיצוב ו-RTL** | **Tailwind CSS + shadcn/ui** | שימוש ב-Logical Properties (`ms-*`, `me-*`, `ps-*`, `pe-*`) עם `dir="rtl"` ושדות `dir="ltr"` למק"טים ומספרים. |
| **אופליין בנייד** | **Serwist (Service Worker) + Dexie.js (IndexedDB)** | שמירת צילומים מקומית כשהקליטה במוסך חלשה והעלאה אוטומטית כשהחיבור חוזר. |
| **Backend & Validation** | **Node.js (TypeScript) + Zod** | אותה סכמת Zod משמשת לאימות API, טפסים ו-Structured Output של ה-AI. |
| **תור משימות אסינכרוני** | **pg-boss** (מעל PostgreSQL) | מריץ חילוץ AI וניסיונות חוזרים ל-V2 בלי להוסיף שרת Redis נפרד ב-V1. |
| **בסיס נתונים** | **PostgreSQL 16+ + Drizzle ORM** | תמיכה מלאה ב-ACID, `JSONB` ל-OCR גולמי ו-Audit, חיפוש מטושטש (`pg_trgm`) בעברית ומק"טים, ו-RLS עתידי ל-Multi-tenant. |
| **אחסון קבצים (ארכיון)** | **Cloudflare R2 או AWS S3** | אחסון פרטי ומוצפן (Immutable) עם Presigned URLs זמניים לצפייה במסמך המקורי. |
| **מנוע חילוץ AI** | **Gemini 2.5 Flash** (מאחורי `ExtractionProvider`) | חזק מאוד בטבלאות בעברית + PDF רב-עמודים, תומך ב-Structured JSON Output, מהיר וזול במיוחד (ללא צורך בתבניות OCR לכל ספק). |
| **Excel / CSV (ישראל)** | **exceljs + iconv-lite** | תמיכה בקריאה וכתיבה של Excel וגם קבצי CSV בקידוד **Windows-1255** או **UTF-8 with BOM** (נפוץ מאוד בתוכנות ישראליות כמו נשר). |
| **אימות והרשאות** | **Better Auth / Supabase Auth** | אימות משתמשים מאובטח + RBAC (`admin`, `staff`, `viewer`) משויך ל-`tenant_id`. |

---

## 3. זרימת עיבוד מסמך (Pipeline)

### שלב א': צילום והעלאה
1. העובד מצלם עמוד אחד או יותר (או מעלה PDF).
2. בצד הלקוח: דחיסה קלה (שמירה על קריאות טקסט קטן), חישוב `SHA-256` לזיהוי קובץ כפול, ושמירה ב-Offline Queue אם אין קליטה.
3. השרת מעלה את הקבצים ל-S3/R2, יוצר רשומת `documents` בסטטוס `queued` ודוחף משימה ל-`pg-boss`.

### שלב ב': חילוץ AI מובנה (Extraction Worker)
1. ה-Worker שולח את כל עמודי המסמך ל-Vision LLM עם **JSON Schema קשיח** שמחלץ:
   * פרטי כותרת: סוג מסמך, שם ספק, ח.פ., מספר מסמך, תאריך, מטבע, מע"מ, הנחה כללית, סכום ביניים, סה"כ מע"מ, סה"כ לתשלום.
   * מערך שורות: מק"ט גולמי, תיאור, כמות, מחיר יחידה, הנחת שורה %, סכום שורה, ו-`confidence` (`0.0–1.0`) לכל שורה.
2. **בדיקות אוטומטיות מיד לאחר החילוץ:**
   * **כפילות מסמך:** בדיקה אם קיים `(tenant_id, supplier_tax_id, doc_type, doc_number)`.
   * **בדיקת איזון (Reconciliation):** השוואת סכום השורות המחושב ל-`extracted_total` (התרעה אם הפער גדול מ-₪0.50).
   * **זיהוי ספק:** התאמה לפי ח.פ. (עדיפות ראשונה) או שם ספק/כינויים (`suppliers.aliases`).

### שלב ג': מנוע ההתאמה והתמחור (Matching & Pricing Engine)
לכל שורה במסמך מתבצע נרמול מק"ט (`UPPER`, הסרת רווחים/מקפים/תווים מיוחדים) ואז התאמה מדורגת:
1. **מיפוי נלמד (`supplier_sku_mappings`):** האם מק"ט הספק הזה כבר מופה בעבר למק"ט פנימי בנשר?
2. **התאמה מדויקת להזמנה פתוחה:** חיפוש מק"ט מנורמל מול `order_lines` פתוחות של אותו ספק.
3. **התאמה מטושטשת (`pg_trgm`):** הצעת מועמדים קרובים לפי מק"ט/תיאור כאשר אין התאמה מדויקת (מסומן לבדיקת משתמש).
4. **הצעת מחיר מכירה:** לפי סדר עדיפות ב-`pricing_rules` (שימור מחיר קטלוג נשר → מכפיל לפי ספק → ברירת מחדל + עיגול).

### שלב ד': סקירה, אישור ולמידה
* העובד עובר על המסך המאוחד, מתקן רק חריגות (אדום/צהוב) ומאשר.
* כל תיקון מק"ט שומר/מעדכן אוטומטית את `supplier_sku_mappings` למסמכים הבאים.
* כל שינוי נרשם ב-`audit_logs` עם `before_json` ו-`after_json`.

---

## 4. שכבת החיבור לנשר (`NesherAdapter`)

כדי שמעבר מ-V1 ל-V2 לא ידרוש שינוי בליבת המערכת, כל התקשורת מול נשר עוברת דרך ממשק אחד:

```ts
export interface NesherAdapter {
  // שליפת הזמנות פתוחות וקטלוג פריטים
  fetchOpenOrders(tenantId: string): Promise<ExternalOrder[]>;
  fetchCatalogItems(tenantId: string): Promise<ExternalCatalogItem[]>;

  // החזרת מסמך מאושר לנשר
  submitApprovedDocument(
    documentId: string,
    idempotencyKey: string
  ): Promise<SubmissionResult>;
}
```

* **מימוש V1 (`FileNesherAdapter`):** קורא קבצי Excel/CSV שהועלו (לפי `excel_mapping_profiles`), ומייצר קובץ ייצוא מותאם לתבנית נשר או מפעיל את מצב **עוזר ההזנה המבוקר**.
* **מימוש V2 (`ApiNesherAdapter`):** מתממשק ל-API של תבל תוכנה עם אימות, מפתח Idempotency, מנגנון Retry ב-`pg-boss` ושמירת מזהה הקליטה (`nesher_ref_id`).

---

## 5. אבטחה, פרטיות ומוכנות לריבוי מוסכים

* **הפרדת מוסכים (Multi-tenant Ready):** כל טבלה תפעולית מכילה `tenant_id`. ב-V1 יש מוסך ברירת מחדל אחד; במעבר ל-SaaS מפעילים PostgreSQL Row-Level Security (RLS) על בסיס `tenant_id` מהסשן.
* **פרטיות מול AI:** עבודה בחשבון API עסקי בתשלום עם מדיניות **ללא שמירת מידע וללא אימון על נתוני הלקוח**.
* **ארכיון בלתי ניתן לשינוי:** הקבצים המקוריים נשמרים ב-S3/R2 ללא דריסה; תיקוני המשתמש נשמרים רק בבסיס הנתונים.
* **הרשאות:** רק משתמש עם תפקיד `admin` או `staff` מורשה לאשר מסמך; שינוי כללי תמחור ומיפויי Excel מוגבל ל-`admin`.

---

## 6. הערכת עלויות תשתית חודשית (V1 – כ-500 מסמכים בחודש)

* **Vision LLM (Gemini 2.5 Flash):** כ-\$1–\$5 לחודש (תלוי במספר עמודים ממוצע למסמך).
* **אירוח אפליקציה + PostgreSQL + R2 Storage:** כ-\$15–\$40 לחודש (למשל Railway / Render / Fly.io + Managed Postgres + Cloudflare R2).
* **סה"כ תפעול שוטף משוער ב-V1:** כ-\$20–\$45 לחודש למוסך.

---

## 7. סכמת בסיס הנתונים

סכמת ה-SQL המלאה ל-PostgreSQL נמצאת בקובץ [schema.sql](../db/schema.sql).
