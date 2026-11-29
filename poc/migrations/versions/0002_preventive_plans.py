"""CR-02 (Evaluación 4): planes preventivos, inspecciones y origen de las órdenes.

Adaptación de datos previos: ninguna fila existente se reescribe ni se borra. Todas las órdenes de la
Evaluación 3 nacieron de un triaje, así que quedan con `origin = 'REACTIVE'` por el valor por defecto y cumplen
la nueva restricción `ck_work_order_origin` tal como están (se verifica en T-CR02-06).

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-28
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

CATEGORIES = "('PLUMBING', 'ELECTRICAL', 'HVAC', 'GENERAL')"


def upgrade() -> None:
    op.execute(f"""
    CREATE SEQUENCE preventive_plan_number_seq START 501;
    CREATE SEQUENCE inspection_number_seq START 7001;

    -- CR-02-BR-01: plan recurrente sobre una ubicación y una categoría, con lista de chequeo.
    CREATE TABLE preventive_plan (
        plan_id text PRIMARY KEY,
        title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 200),
        location_id text NOT NULL REFERENCES location_projection (location_id),
        category text NOT NULL CHECK (category IN {CATEGORIES}),
        frequency_months integer NOT NULL CHECK (frequency_months IN (1, 3, 6, 12)),
        starts_on date NOT NULL CHECK (extract(day FROM starts_on) = 1),
        checklist jsonb NOT NULL CHECK (jsonb_typeof(checklist) = 'array' AND jsonb_array_length(checklist) > 0),
        status text NOT NULL CHECK (status IN ('ACTIVE', 'SUSPENDED')),
        -- CR-02-BR-05: la suspensión registra motivo y fecha; el historial completo está en audit_event.
        suspended_reason text CHECK (char_length(suspended_reason) <= 2000),
        suspended_at timestamptz,
        row_version integer NOT NULL DEFAULT 1,
        created_by text NOT NULL,
        created_at timestamptz NOT NULL,
        updated_at timestamptz NOT NULL,
        CONSTRAINT ck_plan_suspension CHECK (
            (status = 'SUSPENDED' AND suspended_reason IS NOT NULL AND suspended_at IS NOT NULL)
            OR status = 'ACTIVE')
    );

    -- E4-ADR-010: una orden puede nacer de un triaje, de un plan o de una inspección.
    ALTER TABLE work_order
        ALTER COLUMN request_id DROP NOT NULL,
        ALTER COLUMN triage_id DROP NOT NULL,
        ADD COLUMN origin text NOT NULL DEFAULT 'REACTIVE'
            CHECK (origin IN ('REACTIVE', 'PREVENTIVE', 'CORRECTIVE')),
        ADD COLUMN plan_id text REFERENCES preventive_plan (plan_id),
        ADD COLUMN period_key text CHECK (period_key ~ '^[0-9]{{4}}-[0-9]{{2}}$'),
        ADD COLUMN source_inspection_id text,
        ADD COLUMN checklist jsonb;

    ALTER TABLE work_order ADD CONSTRAINT ck_work_order_origin CHECK (
        (origin = 'REACTIVE' AND request_id IS NOT NULL AND triage_id IS NOT NULL
            AND plan_id IS NULL AND source_inspection_id IS NULL)
        OR (origin = 'PREVENTIVE' AND request_id IS NULL AND triage_id IS NULL
            AND plan_id IS NOT NULL AND period_key IS NOT NULL AND checklist IS NOT NULL
            AND source_inspection_id IS NULL)
        OR (origin = 'CORRECTIVE' AND request_id IS NULL AND triage_id IS NULL
            AND source_inspection_id IS NOT NULL)
    );

    -- CR-02-BR-02 / E4-ADR-011: plan + período producen como máximo una orden (también bajo concurrencia).
    CREATE UNIQUE INDEX uq_work_order_plan_period ON work_order (plan_id, period_key)
        WHERE origin = 'PREVENTIVE';
    CREATE INDEX ix_work_order_origin ON work_order (origin);

    -- CR-02-BR-03/07: una inspección por orden preventiva; no se reemplaza.
    CREATE TABLE inspection_record (
        inspection_id text PRIMARY KEY,
        work_order_id text NOT NULL REFERENCES work_order (work_order_id),
        plan_id text NOT NULL REFERENCES preventive_plan (plan_id),
        inspector_id text NOT NULL,
        result text NOT NULL CHECK (result IN ('PASSED', 'FAILED')),
        answers jsonb NOT NULL CHECK (jsonb_typeof(answers) = 'array' AND jsonb_array_length(answers) > 0),
        findings text CHECK (char_length(findings) <= 2000),
        recorded_at timestamptz NOT NULL,
        correlation_id text,
        CONSTRAINT uq_inspection_work_order UNIQUE (work_order_id),
        CONSTRAINT ck_inspection_findings CHECK (result = 'PASSED' OR findings IS NOT NULL)
    );

    -- CR-02-BR-04: el correctivo apunta a la inspección que lo originó; una inspección, un correctivo.
    ALTER TABLE work_order
        ADD CONSTRAINT fk_work_order_source_inspection
        FOREIGN KEY (source_inspection_id) REFERENCES inspection_record (inspection_id);
    CREATE UNIQUE INDEX uq_work_order_source_inspection ON work_order (source_inspection_id)
        WHERE source_inspection_id IS NOT NULL;

    -- CR-02-BR-07: la inspección es inmutable para los roles de la aplicación (igual que audit_event).
    CREATE FUNCTION inspection_record_immutable() RETURNS trigger AS $$
    BEGIN
        RAISE EXCEPTION 'inspection_record no se modifica ni se borra';
    END;
    $$ LANGUAGE plpgsql;
    CREATE TRIGGER trg_inspection_record_immutable
        BEFORE UPDATE OR DELETE ON inspection_record
        FOR EACH ROW EXECUTE FUNCTION inspection_record_immutable();
    """)


def downgrade() -> None:
    """Solo para desarrollo: revierte el esquema si todavía no hay órdenes preventivas ni correctivas."""
    op.execute("""
    DROP TRIGGER IF EXISTS trg_inspection_record_immutable ON inspection_record;
    DROP FUNCTION IF EXISTS inspection_record_immutable();
    ALTER TABLE work_order DROP CONSTRAINT IF EXISTS fk_work_order_source_inspection;
    DROP INDEX IF EXISTS uq_work_order_source_inspection, uq_work_order_plan_period, ix_work_order_origin;
    DROP TABLE IF EXISTS inspection_record;
    ALTER TABLE work_order DROP CONSTRAINT IF EXISTS ck_work_order_origin;
    ALTER TABLE work_order
        DROP COLUMN IF EXISTS checklist, DROP COLUMN IF EXISTS source_inspection_id,
        DROP COLUMN IF EXISTS period_key, DROP COLUMN IF EXISTS plan_id, DROP COLUMN IF EXISTS origin,
        ALTER COLUMN request_id SET NOT NULL, ALTER COLUMN triage_id SET NOT NULL;
    DROP TABLE IF EXISTS preventive_plan;
    DROP SEQUENCE IF EXISTS preventive_plan_number_seq, inspection_number_seq;
    """)
