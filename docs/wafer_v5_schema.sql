-- ============================================================
--  WAFER v5  |  Production Database Schema (PostgreSQL)
--  Designed for multi-household SaaS deployment
-- ============================================================

CREATE EXTENSION IF NOT EXISTS "pgcrypto";

-- ---------- 1. USERS & HOUSEHOLDS ----------
CREATE TABLE users (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email           VARCHAR(255) UNIQUE NOT NULL,
    password_hash   VARCHAR(255) NOT NULL,
    full_name       VARCHAR(150),
    phone           VARCHAR(20),
    role            VARCHAR(20) NOT NULL DEFAULT 'user',   -- user | admin
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE households (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name            VARCHAR(120) NOT NULL,
    city            VARCHAR(80)  DEFAULT 'Jeddah',
    district        VARCHAR(120),
    owner_id        UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE household_members (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    household_id    UUID NOT NULL REFERENCES households(id) ON DELETE CASCADE,
    user_id         UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    member_role     VARCHAR(20) NOT NULL DEFAULT 'member',  -- owner | member
    joined_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (household_id, user_id)
);

-- ---------- 2. STORES & LOCATIONS ----------
CREATE TABLE stores (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name            VARCHAR(120) NOT NULL,       -- Panda, Danube, Othaim...
    slug            VARCHAR(80) UNIQUE NOT NULL,
    logo_url        TEXT,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE store_branches (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    store_id        UUID NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    branch_name     VARCHAR(150) NOT NULL,
    city            VARCHAR(80) NOT NULL,
    district        VARCHAR(120),
    latitude        NUMERIC(10,7),
    longitude       NUMERIC(10,7),
    is_active       BOOLEAN NOT NULL DEFAULT TRUE
);

-- ---------- 3. PRODUCT CATALOG ----------
CREATE TABLE categories (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name            VARCHAR(100) NOT NULL,
    parent_id       UUID REFERENCES categories(id) ON DELETE SET NULL
);

CREATE TABLE products (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name            VARCHAR(200) NOT NULL,
    brand           VARCHAR(120),
    category_id     UUID REFERENCES categories(id) ON DELETE SET NULL,
    unit            VARCHAR(40),                 -- kg, L, piece
    barcode         VARCHAR(60) UNIQUE,
    -- health layer (simple traffic-light scoring)
    health_score    SMALLINT CHECK (health_score BETWEEN 1 AND 5),
    health_label    VARCHAR(10),                 -- green | yellow | red
    sugar_100g      NUMERIC(6,2),
    fat_100g        NUMERIC(6,2),
    sodium_100g     NUMERIC(7,2),
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_products_category ON products(category_id);
CREATE INDEX idx_products_barcode  ON products(barcode);

-- ---------- 4. PRICES (history + source tracking) ----------
CREATE TABLE product_prices (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    product_id      UUID NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    store_id        UUID NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    price           NUMERIC(10,2) NOT NULL CHECK (price >= 0),
    currency        VARCHAR(3) NOT NULL DEFAULT 'SAR',
    source          VARCHAR(20) NOT NULL DEFAULT 'seed', -- seed|csv|scraper|community
    submitted_by    UUID REFERENCES users(id) ON DELETE SET NULL,
    status          VARCHAR(20) NOT NULL DEFAULT 'approved', -- pending|approved|rejected
    recorded_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_prices_product_store ON product_prices(product_id, store_id, recorded_at DESC);
CREATE INDEX idx_prices_status        ON product_prices(status);

-- ---------- 5. WEEKLY / MONTHLY PLANS ----------
CREATE TABLE plans (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    household_id    UUID NOT NULL REFERENCES households(id) ON DELETE CASCADE,
    plan_type       VARCHAR(20) NOT NULL DEFAULT 'monthly', -- monthly|weekly
    start_date      DATE NOT NULL,
    end_date        DATE NOT NULL,
    status          VARCHAR(20) NOT NULL DEFAULT 'draft',   -- draft|active|archived
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE plan_weeks (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    plan_id         UUID NOT NULL REFERENCES plans(id) ON DELETE CASCADE,
    week_number     SMALLINT NOT NULL CHECK (week_number BETWEEN 1 AND 5),
    label           VARCHAR(120)
);

CREATE TABLE plan_items (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    week_id         UUID NOT NULL REFERENCES plan_weeks(id) ON DELETE CASCADE,
    product_id      UUID NOT NULL REFERENCES products(id),
    store_id        UUID REFERENCES stores(id),
    quantity        NUMERIC(10,2) NOT NULL DEFAULT 1,
    unit_price      NUMERIC(10,2),
    is_staple       BOOLEAN NOT NULL DEFAULT FALSE   -- monthly staple vs weekly fresh
);
CREATE INDEX idx_plan_items_week ON plan_items(week_id);

-- ---------- 6. BUDGETS ----------
CREATE TABLE budgets (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    household_id    UUID NOT NULL REFERENCES households(id) ON DELETE CASCADE,
    period_month    DATE NOT NULL,                  -- first day of month
    total_amount    NUMERIC(12,2) NOT NULL CHECK (total_amount >= 0),
    currency        VARCHAR(3) NOT NULL DEFAULT 'SAR',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (household_id, period_month)
);

CREATE TABLE budget_categories (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    budget_id       UUID NOT NULL REFERENCES budgets(id) ON DELETE CASCADE,
    category_id     UUID NOT NULL REFERENCES categories(id),
    limit_amount    NUMERIC(12,2) NOT NULL CHECK (limit_amount >= 0)
);

-- ---------- 7. INVENTORY & PURCHASES ----------
CREATE TABLE inventory_items (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    household_id    UUID NOT NULL REFERENCES households(id) ON DELETE CASCADE,
    product_id      UUID NOT NULL REFERENCES products(id),
    quantity_on_hand NUMERIC(10,2) NOT NULL DEFAULT 0,
    unit            VARCHAR(40),
    expiry_date     DATE,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (household_id, product_id)
);

CREATE TABLE purchases (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    household_id    UUID NOT NULL REFERENCES households(id) ON DELETE CASCADE,
    store_id        UUID REFERENCES stores(id),
    member_id       UUID REFERENCES users(id) ON DELETE SET NULL,
    total_amount    NUMERIC(12,2),
    purchased_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    receipt_url     TEXT
);

CREATE TABLE purchase_items (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    purchase_id     UUID NOT NULL REFERENCES purchases(id) ON DELETE CASCADE,
    product_id      UUID NOT NULL REFERENCES products(id),
    quantity        NUMERIC(10,2) NOT NULL DEFAULT 1,
    unit_price      NUMERIC(10,2) NOT NULL
);

-- ---------- 8. COMMUNITY CONTRIBUTIONS & LOYALTY ----------
CREATE TABLE price_submissions (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    product_id      UUID NOT NULL REFERENCES products(id),
    store_id        UUID NOT NULL REFERENCES stores(id),
    submitted_by    UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    reported_price  NUMERIC(10,2) NOT NULL,
    photo_url       TEXT,
    status          VARCHAR(20) NOT NULL DEFAULT 'pending', -- pending|approved|rejected
    reviewer_id     UUID REFERENCES users(id) ON DELETE SET NULL,
    review_note     TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_submissions_status ON price_submissions(status);

CREATE TABLE loyalty_points (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    points          INTEGER NOT NULL DEFAULT 0,
    reason          VARCHAR(120),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------- 9. AUTO-UPDATE TIMESTAMPS ----------
CREATE OR REPLACE FUNCTION set_updated_at() RETURNS TRIGGER AS $$
BEGIN NEW.updated_at = now(); RETURN NEW; END; $$ LANGUAGE plpgsql;

CREATE TRIGGER trg_users_upd BEFORE UPDATE ON users
FOR EACH ROW EXECUTE FUNCTION set_updated_at();
