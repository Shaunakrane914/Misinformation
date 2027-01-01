-- Existing history stays immutable. Only the backend can access this table.
create table if not exists public.aegis_reports (
 id uuid primary key, report jsonb not null, created_at timestamptz not null default now(),
 constraint matching_report check ((report #>> '{_meta,investigation_id}') is not null
    and (report #>> '{_meta,investigation_id}') = id::text)
);
alter table public.aegis_reports enable row level security;
revoke all on public.aegis_reports from public, anon, authenticated;
grant select,insert on public.aegis_reports to service_role;
