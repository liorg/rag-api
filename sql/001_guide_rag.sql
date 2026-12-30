-- Guide RAG in Supabase. Run once (SQL editor or psql). Schema "rag" is NOT exposed through
-- the REST API (PostgREST serves "public" only), so the browser and anon keys cannot reach it.
create extension if not exists vector with schema extensions;
create schema if not exists rag;

-- one row per source unit: an .md file (with its records), or operations.json
create table if not exists rag.guide_docs (
  path            text primary key,              -- '05-scenarios.md' | 'operations.json'
  unit_hash       text not null,                 -- sha256 of everything the unit's chunks are built from
  chunker_version text not null,
  embed_model     text not null,                 -- 'BAAI/bge-m3@<rev>'
  title           text,
  commit          text,                          -- guide commit when last (re)indexed
  chunk_count     int  not null default 0,
  indexed_at      timestamptz not null default now()
);

create table if not exists rag.guide_chunks (
  id               text primary key,             -- '05-scenarios.md::12::0' | 'record::new-scenario' | 'operation::scenario_delete'
  doc_path         text not null references rag.guide_docs(path) on delete cascade,
  ord              int  not null,                -- order inside the unit
  kind             text not null,                -- markdown | chapter | section | action | operation | ...
  heading          text,
  embedding_text   text not null,
  rerank_text      text not null,
  source_chunk_ids text[] not null,              -- expansion after rerank (section → its markdown chunks)
  meta             jsonb not null default '{}',  -- action: screen/target/type/api · operation: method/path
  content_hash     text not null,                -- sha256(embed_model + embedding_text): embedding reuse key
  embedding        extensions.vector(1024) not null,
  updated_at       timestamptz not null default now()
);
create index if not exists guide_chunks_doc_idx  on rag.guide_chunks(doc_path);
create index if not exists guide_chunks_hash_idx on rag.guide_chunks(content_hash);
create index if not exists guide_chunks_vec_idx  on rag.guide_chunks
  using hnsw (embedding extensions.vector_cosine_ops);

create table if not exists rag.guide_index_runs (
  id          bigserial primary key,
  started_at  timestamptz not null default now(),
  finished_at timestamptz,
  commit      text,
  added       text[] not null default '{}',
  changed     text[] not null default '{}',
  deleted     text[] not null default '{}',
  chunks_written int not null default 0,
  embedded    int not null default 0,            -- new embeddings computed (the rest were reused)
  error       text
);

-- Top-K by cosine. bge-m3 vectors are normalised, so 1 - distance = dot product.
create or replace function rag.match_guide_chunks(query_embedding extensions.vector(1024), match_count int default 20)
returns table (id text, kind text, doc_path text, embedding_text text, rerank_text text,
               source_chunk_ids text[], meta jsonb, similarity float)
language sql stable as $$
  select c.id, c.kind, c.doc_path, c.embedding_text, c.rerank_text, c.source_chunk_ids, c.meta,
         1 - (c.embedding operator(extensions.<=>) query_embedding)
  from rag.guide_chunks c
  order by c.embedding operator(extensions.<=>) query_embedding
  limit match_count
$$;

alter table rag.guide_docs       enable row level security;
alter table rag.guide_chunks     enable row level security;
alter table rag.guide_index_runs enable row level security;

-- the indexer and rag-api connect as this role (owner-free, no superuser). Set the password once:
--   alter role rag_service password '...';
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'rag_service') then
    create role rag_service login;
  end if;
end $$;
grant usage on schema rag, extensions to rag_service;
grant select, insert, update, delete on all tables in schema rag to rag_service;
grant usage on all sequences in schema rag to rag_service;
-- RLS is on with no policy for anon/authenticated: only rag_service (and postgres) see the rows
do $$ declare t text; begin
  foreach t in array array['guide_docs','guide_chunks','guide_index_runs'] loop
    execute format('drop policy if exists rag_service_all on rag.%I', t);
    execute format('create policy rag_service_all on rag.%I for all to rag_service using (true) with check (true)', t);
  end loop;
end $$;
grant execute on function rag.match_guide_chunks(extensions.vector, int) to rag_service;
