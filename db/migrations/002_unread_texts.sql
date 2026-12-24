-- Text of every document read, to recognise the copy of one whose extraction failed.
-- IBANs are masked before they get here.
create extension if not exists vector;

create table if not exists invoice_texts (
    invoice_id text primary key references invoices (invoice_id),
    body       text not null,
    embedding  vector(256) not null
);

create index if not exists invoice_texts_embedding
    on invoice_texts using hnsw (embedding vector_cosine_ops);
