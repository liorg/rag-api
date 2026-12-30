-- תור של push-ים למדריך. Supabase תמיד למעלה, ה-VM לא — ה-push נרשם כאן, וה-indexer מטפל כשהוא עולה.
create table if not exists rag.guide_pushes (
  id          bigserial primary key,
  commit      text not null,
  ref         text not null default 'main',
  pushed_at   timestamptz not null default now(),
  pushed_by   text,
  status      text not null default 'pending' check (status in ('pending','running','done','superseded','error')),
  started_at  timestamptz,
  finished_at timestamptz,
  run_id      bigint references rag.guide_index_runs(id),
  error       text
);
create index if not exists guide_pushes_pending_idx on rag.guide_pushes(pushed_at) where status = 'pending';
alter table rag.guide_pushes enable row level security;

-- GitHub Action מתחבר כ-guide_push: יכול רק להכניס שורה. שום קריאה, שום דבר אחר.
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'guide_push') then create role guide_push login; end if;
end $$;
grant usage on schema rag to guide_push;
grant insert (commit, ref, pushed_by) on rag.guide_pushes to guide_push;
grant usage on sequence rag.guide_pushes_id_seq to guide_push;
drop policy if exists guide_push_insert on rag.guide_pushes;
create policy guide_push_insert on rag.guide_pushes for insert to guide_push with check (status = 'pending');

grant select, insert, update on rag.guide_pushes to rag_service;
grant usage on sequence rag.guide_pushes_id_seq to rag_service;
drop policy if exists rag_service_all on rag.guide_pushes;
create policy rag_service_all on rag.guide_pushes for all to rag_service using (true) with check (true);
-- הסיסמה פעם אחת:  alter role guide_push password '...';
