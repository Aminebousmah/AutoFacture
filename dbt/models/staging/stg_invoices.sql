-- One row per document received. The IBAN stays out of the analytics schema on purpose.
select
    invoice_id,
    status,
    created_at,
    model,
    prompt_version,
    payload ->> 'supplier_name' as supplier_name,
    payload ->> 'supplier_siret' as supplier_siret,
    payload ->> 'invoice_number' as invoice_number,
    (payload ->> 'invoice_date')::date as invoice_date,
    (payload ->> 'due_date')::date as due_date,
    (payload ->> 'total_ht')::numeric(14, 2) as total_ht,
    (payload ->> 'total_tva')::numeric(14, 2) as total_tva,
    (payload ->> 'total_ttc')::numeric(14, 2) as total_ttc
from {{ source('autofacture', 'invoices') }}
