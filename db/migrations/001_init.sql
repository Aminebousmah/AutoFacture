create table if not exists suppliers (
    siret      char(14) primary key,
    name       text not null,
    created_at timestamptz not null default now()
);

create table if not exists invoices (
    invoice_id     text primary key,
    file_hash      char(64) not null unique,
    status         text not null,
    payload        jsonb,
    prompt_version text not null default '',
    model          text not null default '',
    supplier_key   text not null default '',
    number_key     text not null default '',
    created_at     timestamptz not null default now(),
    updated_at     timestamptz not null default now()
);

-- A duplicate keeps an empty number_key, so only the first invoice claims supplier + number.
create unique index if not exists invoices_supplier_number
    on invoices (supplier_key, number_key)
    where number_key <> '';

create table if not exists invoice_events (
    id         bigserial primary key,
    invoice_id text not null references invoices (invoice_id),
    event      text not null,
    actor      text not null default 'system',
    detail     jsonb not null default '{}',
    at         timestamptz not null default now()
);

create index if not exists invoice_events_invoice on invoice_events (invoice_id, id);
