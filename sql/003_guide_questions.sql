-- Every question to the guide assistant: what was decided, from which sources, how long it took.
-- Run once, after 001_guide_rag.sql. Schema "rag" is not exposed through the REST API.
-- No user id is stored. A wizard step stores only which question was reached, not what was typed.
create table if not exists rag.guide_questions (
  id              bigserial primary key,
  asked_at        timestamptz not null default now(),
  question        text not null,
  question_en     text,                          -- the translation used for the search
  language        text,
  screen          text,
  page_only       boolean not null default false,
  choice          text,                          -- the chapter chosen after a clarify
  type            text,                          -- answer | clarify | no_info | json | wizard | recording (null = error)
  route           text,                          -- search | clarified | page | guard | not_on_page | json | wizard
  message_key     text,
  answer          text,
  top1            real,
  blocked         boolean,
  sources         text[] not null default '{}',
  options         text[] not null default '{}',
  actions         text[] not null default '{}',
  wizard_question text,                          -- qid, or 'done'
  json_errors     jsonb,
  ms              int,
  timings         jsonb,                         -- translate / retrieve / generate …
  guide_commit    text,
  error           text
);
create index if not exists guide_questions_asked_idx on rag.guide_questions(asked_at desc);

alter table rag.guide_questions enable row level security;
drop policy if exists rag_service_all on rag.guide_questions;
create policy rag_service_all on rag.guide_questions for all to rag_service using (true) with check (true);
grant select, insert on rag.guide_questions to rag_service;
grant usage on sequence rag.guide_questions_id_seq to rag_service;

-- rag-api reads the last finished push, to notice a change of clarify.json / index.json only
do $$ begin
  if to_regclass('rag.guide_pushes') is not null then
    execute 'grant select on rag.guide_pushes to rag_service';
  end if;
end $$;
