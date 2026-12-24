-- How each document went through: read, extracted, decided, and by whom.
with steps as (
    select
        invoice_id,
        min(at) filter (where event = 'received') as received_at,
        min(at) filter (where event in ('approved', 'needs_review', 'duplicate', 'failed'))
            as routed_at,
        max(at) filter (where event like 'human\_%') as decided_by_human_at,
        max(detail ->> 'method') filter (where event = 'text_read') as reading_method,
        coalesce(sum((detail ->> 'cost_usd')::numeric) filter (where event = 'extracted'), 0)
            as extraction_cost_usd
    from {{ source('autofacture', 'invoice_events') }}
    group by invoice_id
)

select
    i.invoice_id,
    i.supplier_siret,
    i.supplier_name,
    i.invoice_date,
    i.total_ttc,
    i.status,
    s.reading_method,
    s.received_at,
    extract(epoch from s.routed_at - s.received_at) as seconds_to_route,
    s.decided_by_human_at is not null as touched_by_human,
    i.status = 'approved' and s.decided_by_human_at is null as straight_through,
    s.extraction_cost_usd
from {{ ref('stg_invoices') }} as i
inner join steps as s on i.invoice_id = s.invoice_id
