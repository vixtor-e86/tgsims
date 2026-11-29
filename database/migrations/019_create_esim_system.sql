-- ============================================================================
-- MIGRATION 019: CREATE TRAVEL & GLOBAL DATA eSIM SYSTEM
-- ============================================================================
-- Run this script in your Supabase SQL Editor to create the eSIM catalog,
-- user eSIM orders/profiles table, and Admin eSIM pricing/visibility settings.
-- ============================================================================

-- 1. Add eSIM Settings Columns to platform_settings
ALTER TABLE public.platform_settings
    ADD COLUMN IF NOT EXISTS esim_markup_percent NUMERIC(6, 2) NOT NULL DEFAULT 35.00,
    ADD COLUMN IF NOT EXISTS esim_min_profit_usd NUMERIC(10, 4) NOT NULL DEFAULT 1.5000,
    ADD COLUMN IF NOT EXISTS esim_enabled BOOLEAN NOT NULL DEFAULT FALSE;

UPDATE public.platform_settings
SET
    esim_markup_percent = COALESCE(esim_markup_percent, 35.00),
    esim_min_profit_usd = COALESCE(esim_min_profit_usd, 1.5000),
    esim_enabled = COALESCE(esim_enabled, FALSE)
WHERE id = 1;


-- 2. Create esim_packages Table (Admin Price Control & Catalog Cache)
CREATE TABLE IF NOT EXISTS public.esim_packages (
    plan_reference      TEXT PRIMARY KEY,
    plan_name           TEXT NOT NULL,
    region_code         TEXT NOT NULL DEFAULT 'GLOBAL',
    region_name         TEXT NOT NULL DEFAULT 'Global (130+ Countries)',
    data_mb             INTEGER NOT NULL DEFAULT 1024,
    data_gb             NUMERIC(10, 2) NOT NULL DEFAULT 1.00,
    validity_days       INTEGER NOT NULL DEFAULT 30,
    speed_kbps          INTEGER NOT NULL DEFAULT 100000,
    wholesale_price_usd NUMERIC(10, 4) NOT NULL DEFAULT 3.2000,
    custom_price_usd    NUMERIC(10, 4) DEFAULT NULL,
    custom_price_ngn    NUMERIC(14, 2) DEFAULT NULL,
    badge               TEXT NOT NULL DEFAULT '4G/5G Data',
    is_active           BOOLEAN NOT NULL DEFAULT TRUE,
    country_codes       JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_esim_packages_active_data
    ON public.esim_packages (is_active, data_mb);


-- 3. Create esim_orders Table (Provisioned eSIM Profiles & Data Plans)
CREATE TABLE IF NOT EXISTS public.esim_orders (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id                 UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    esim_reference          TEXT UNIQUE NOT NULL,
    provider_profile_ref    TEXT,
    provider_esim_ref       TEXT,
    provider_package_ref    TEXT,
    plan_reference          TEXT NOT NULL,
    plan_label              TEXT NOT NULL,
    country_code            TEXT NOT NULL DEFAULT 'GLOBAL',
    country_name            TEXT NOT NULL DEFAULT 'Global (130+ Countries)',
    flag                    TEXT NOT NULL DEFAULT '🌍',
    iccid                   TEXT,
    lpa_string              TEXT,
    smdp_address            TEXT,
    activation_code         TEXT,
    pin1                    TEXT,
    puk1                    TEXT,
    pin2                    TEXT,
    puk2                    TEXT,
    msisdn                  TEXT,
    esim_variant            TEXT NOT NULL DEFAULT 'standard',
    data_total_mb           INTEGER NOT NULL DEFAULT 1024,
    data_used_mb            NUMERIC(12, 2) NOT NULL DEFAULT 0.00,
    data_remaining_mb       NUMERIC(12, 2) NOT NULL DEFAULT 1024.00,
    duration_days           INTEGER NOT NULL DEFAULT 30,
    networks                TEXT NOT NULL DEFAULT '4G LTE / 5G Global Partner Network',
    provider_cost           NUMERIC(10, 4) NOT NULL DEFAULT 0.0000,
    user_cost               NUMERIC(10, 4) NOT NULL DEFAULT 0.0000,
    user_cost_ngn           NUMERIC(14, 2) NOT NULL DEFAULT 0.00,
    profit_margin           NUMERIC(10, 4) NOT NULL DEFAULT 0.0000,
    currency                TEXT NOT NULL DEFAULT 'USD',
    status                  TEXT NOT NULL DEFAULT 'active'
                            CHECK (status IN ('pending', 'active', 'suspended', 'expired', 'terminated', 'refunded', 'cancelled', 'failed')),
    lifecycle_status        TEXT NOT NULL DEFAULT 'active',
    activated_at            TIMESTAMPTZ DEFAULT NOW(),
    expires_at              TIMESTAMPTZ,
    is_sandbox              BOOLEAN NOT NULL DEFAULT FALSE,
    notes                   TEXT,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_esim_orders_user_created
    ON public.esim_orders (user_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_esim_orders_status
    ON public.esim_orders (status, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_esim_orders_provider_refs
    ON public.esim_orders (provider_profile_ref, provider_esim_ref);


-- 4. Optional link in wallet_transactions for eSIM purchases/refunds
ALTER TABLE public.wallet_transactions
    ADD COLUMN IF NOT EXISTS esim_order_id UUID REFERENCES public.esim_orders(id) ON DELETE SET NULL;


-- 5. Strict Row Level Security (RLS) — Users can only read their own eSIM orders;
--    All writes and package administration require the backend service_role key.
ALTER TABLE public.esim_packages ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.esim_orders ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "Public read active esim packages" ON public.esim_packages;
DROP POLICY IF EXISTS "Users can view own esim orders" ON public.esim_orders;
CREATE POLICY "Users can view own esim orders"
    ON public.esim_orders
    FOR SELECT
    USING (auth.uid() = user_id);


-- 6. Seed Default Packages from the Connected eSIM Carrier Catalog
INSERT INTO public.esim_packages (
    plan_reference, plan_name, region_code, region_name,
    data_mb, data_gb, validity_days, speed_kbps,
    wholesale_price_usd, custom_price_usd, custom_price_ngn,
    badge, is_active
)
VALUES
    ('SG001GB030DGLN', '1 GB • 30 Days',  'GLOBAL', 'Global (130+ Countries)', 1024,  1.00,  30, 100000,  3.2000, NULL, NULL, 'Starter',    TRUE),
    ('SG003GB030DGLN', '3 GB • 30 Days',  'GLOBAL', 'Global (130+ Countries)', 3072,  3.00,  30, 100000,  8.9000, NULL, NULL, 'Popular',    TRUE),
    ('SG010GB030DGLN', '10 GB • 30 Days', 'GLOBAL', 'Global (130+ Countries)', 10240, 10.00, 30, 100000, 22.0000, NULL, NULL, 'Best Value', TRUE),
    ('SG050GB030DGLN', '50 GB • 30 Days', 'GLOBAL', 'Global (130+ Countries)', 51200, 50.00, 30, 100000, 48.0000, NULL, NULL, 'Max Data',   TRUE)
ON CONFLICT (plan_reference) DO UPDATE SET
    plan_name     = EXCLUDED.plan_name,
    data_mb       = EXCLUDED.data_mb,
    data_gb       = EXCLUDED.data_gb,
    validity_days = EXCLUDED.validity_days,
    updated_at    = NOW();
