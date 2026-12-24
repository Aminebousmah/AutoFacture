-- Approved invoices far from what the supplier usually bills.
-- Median and median deviation rather than mean and standard deviation: with a handful of invoices
-- per supplier, one large amount would hide itself by inflating the average.
with approved as (
    select * from {{ ref('stg_invoices') }} where status = 'approved' and total_ttc > 0
),

centre as (
    select
        supplier_siret,
        count(*) as invoices,
        percentile_cont(0.5) within group (order by ln(total_ttc)) as median_log
    from approved
    group by supplier_siret
),

spread as (
    select
        a.supplier_siret,
        percentile_cont(0.5) within group (order by abs(ln(a.total_ttc) - c.median_log)) as mad
    from approved as a
    inner join centre as c on a.supplier_siret = c.supplier_siret
    group by a.supplier_siret
)

select
    a.invoice_id,
    a.supplier_siret,
    a.supplier_name,
    a.invoice_number,
    a.total_ttc,
    round(exp(c.median_log)::numeric, 2) as usual_total_ttc,
    round((0.6745 * abs(ln(a.total_ttc) - c.median_log) / s.mad)::numeric, 2) as robust_z
from approved as a
inner join centre as c on a.supplier_siret = c.supplier_siret
inner join spread as s on a.supplier_siret = s.supplier_siret
where
    c.invoices >= 4
    and s.mad > 0
    and 0.6745 * abs(ln(a.total_ttc) - c.median_log) / s.mad > 3.5
