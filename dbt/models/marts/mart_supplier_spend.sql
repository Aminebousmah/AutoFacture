-- Spend per supplier and month. Only what was approved is money owed.
select
    supplier_siret,
    max(supplier_name) as supplier_name,
    date_trunc('month', invoice_date)::date as month,
    count(*) as invoices,
    sum(total_ht) as total_ht,
    sum(total_tva) as total_tva,
    sum(total_ttc) as total_ttc
from {{ ref('stg_invoices') }}
where status = 'approved'
group by supplier_siret, date_trunc('month', invoice_date)
