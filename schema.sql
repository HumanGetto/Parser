CREATE TABLE IF NOT EXISTS parse_runs (
    id uuid PRIMARY KEY,
    source_url text NOT NULL,
    started_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    status text NOT NULL DEFAULT 'running',
    total_urls integer NOT NULL DEFAULT 0,
    success_count integer NOT NULL DEFAULT 0,
    error_count integer NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS products (
    uid text PRIMARY KEY,
    url text NOT NULL UNIQUE,
    title text NOT NULL,
    category_slug text,
    category_url text,
    price numeric(12, 2),
    currency text NOT NULL DEFAULT 'RUB',
    quantity integer,
    sku text,
    external_id text,
    short_description text,
    full_description text,
    main_image_url text,
    gallery jsonb NOT NULL DEFAULT '[]'::jsonb,
    characteristics jsonb NOT NULL DEFAULT '[]'::jsonb,
    editions jsonb NOT NULL DEFAULT '[]'::jsonb,
    properties jsonb NOT NULL DEFAULT '[]'::jsonb,
    raw jsonb NOT NULL,
    sitemap_lastmod timestamptz,
    first_seen_at timestamptz NOT NULL DEFAULT now(),
    last_seen_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS product_snapshots (
    snapshot_id bigserial PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES parse_runs(id) ON DELETE CASCADE,
    product_uid text NOT NULL REFERENCES products(uid) ON DELETE CASCADE,
    scraped_at timestamptz NOT NULL DEFAULT now(),
    price numeric(12, 2),
    quantity integer,
    raw jsonb NOT NULL,
    UNIQUE (run_id, product_uid)
);

CREATE TABLE IF NOT EXISTS stock_decrease_events (
    id bigserial PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES parse_runs(id) ON DELETE CASCADE,
    product_uid text NOT NULL REFERENCES products(uid) ON DELETE CASCADE,
    detected_at timestamptz NOT NULL DEFAULT now(),
    purchase_date timestamptz NOT NULL DEFAULT now(),
    title text NOT NULL,
    url text NOT NULL,
    category_slug text,
    price numeric(12, 2),
    previous_quantity integer NOT NULL,
    new_quantity integer NOT NULL,
    quantity_delta integer NOT NULL,
    event_type text NOT NULL DEFAULT 'quantity_decreased',
    UNIQUE (run_id, product_uid)
);

ALTER TABLE stock_decrease_events ADD COLUMN IF NOT EXISTS purchase_date timestamptz;
UPDATE stock_decrease_events SET purchase_date = detected_at WHERE purchase_date IS NULL;
ALTER TABLE stock_decrease_events ALTER COLUMN purchase_date SET DEFAULT now();
ALTER TABLE stock_decrease_events ALTER COLUMN purchase_date SET NOT NULL;

CREATE TABLE IF NOT EXISTS scrape_errors (
    id bigserial PRIMARY KEY,
    run_id uuid REFERENCES parse_runs(id) ON DELETE CASCADE,
    url text NOT NULL,
    error text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_products_category_slug ON products(category_slug);
CREATE INDEX IF NOT EXISTS idx_products_title ON products USING gin (to_tsvector('russian', title));
CREATE INDEX IF NOT EXISTS idx_products_quantity ON products(quantity);
CREATE INDEX IF NOT EXISTS idx_product_snapshots_product_uid ON product_snapshots(product_uid);
CREATE INDEX IF NOT EXISTS idx_stock_decrease_events_detected_at ON stock_decrease_events(detected_at DESC);
CREATE INDEX IF NOT EXISTS idx_stock_decrease_events_purchase_date ON stock_decrease_events(purchase_date DESC);
CREATE INDEX IF NOT EXISTS idx_stock_decrease_events_product_uid ON stock_decrease_events(product_uid);
