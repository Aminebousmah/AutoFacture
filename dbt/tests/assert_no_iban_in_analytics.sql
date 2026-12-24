-- The analytics schema is read by more people than the application: no bank details there.
select table_name, column_name
from information_schema.columns
where table_schema = '{{ target.schema }}' and column_name ilike '%iban%'
