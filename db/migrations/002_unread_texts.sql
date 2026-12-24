-- Text of every document read, to recognise the copy of one that nobody has validated yet.
-- IBANs are masked before they get here.
create extension if not exists vector;

create table if not exists invoice_texts (
    invoice_id text primary key references invoices (invoice_id),
    body       text not null,
    embedding  vector(256) not null
);

-- No approximate index: only the pending documents are compared, and none may be missed.
