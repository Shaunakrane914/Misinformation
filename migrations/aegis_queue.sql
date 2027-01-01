-- Invoker privileges only. Serialized admission, a single fenced worker,
-- and replayable append-only article checkpoints for the free web instance.
create table public.aegis_jobs (
 id uuid primary key default gen_random_uuid(), secret text unique not null,
 agent text not null, payload jsonb not null, state text not null default 'queued',
 created timestamptz default now(), until_at timestamptz default now(), owner text,
 attempts integer default 0, progress jsonb default '{}', reason text,
 extra jsonb
);
create index aegis_jobs_active on public.aegis_jobs(created) where state in ('queued','running');
create table public.aegis_cards (
 seq bigint generated always as identity primary key, job uuid references public.aegis_jobs(id),
 card jsonb not null
);
create unique index aegis_card_unique on public.aegis_cards(job,(card->>'id'));
create index aegis_card_cursor on public.aegis_cards(job,seq);
alter table public.aegis_jobs enable row level security;
alter table public.aegis_cards enable row level security;
revoke all on public.aegis_jobs,public.aegis_cards from public,anon,authenticated;
grant select,insert,update on public.aegis_jobs to service_role;
grant select,insert on public.aegis_cards to service_role;

create function public.aegis_queue(op text, args jsonb) returns jsonb
language plpgsql security invoker set search_path = '' as $$
declare
 j public.aegis_jobs;
 uid uuid := (args->>'id')::uuid;
 cursor_id bigint := coalesce((args->>'after')::bigint,0);
 cards jsonb;
begin
 if op='submit' or op='claim' then
  perform pg_advisory_xact_lock(421038125);
 end if;
 if op='submit' then
  select * into j from public.aegis_jobs where secret=args->>'secret';
  if found then
   if j.payload <> args->'payload' or j.agent <> args->>'agent' then return '"conflict"'; end if;
   return to_jsonb(j.id);
  end if;
  if (select count(*) from public.aegis_jobs where state in ('queued','running'))>=24 then return '"full"'; end if;
  insert into public.aegis_jobs(secret,agent,payload) values(args->>'secret',args->>'agent',args->'payload')
   returning id into uid;
  return to_jsonb(uid);
 elsif op='claim' then
  update public.aegis_jobs set state='failed',reason='Recovery limit reached'
   where state='running' and until_at < now() and attempts>=3;
  if exists(select 1 from public.aegis_jobs where state='running' and until_at>=now()) then return '[]'; end if;
  select * into j from public.aegis_jobs where state in ('queued','running') and until_at<=now()
   order by created limit 1 for update;
  if not found then return '[]'; end if;
  update public.aegis_jobs set state='running',owner=args->>'owner',until_at=now()+interval '90 seconds',
    attempts=attempts+1 where id=j.id;
  return jsonb_build_array(j.id,args->>'owner',j.agent,j.payload);
 elsif op='cancel' then
  update public.aegis_jobs set state='cancelled' where id=uid and secret=args->>'secret'
    and state in ('queued','running');
  return to_jsonb(found);
 elsif op='update' then
  update public.aegis_jobs set state=args->>'state',
   until_at=now()+case when args->>'state'='queued' then interval '3 seconds' else interval '90 seconds' end,
   progress=coalesce(args->'progress',progress),reason=args->>'reason',
   attempts=attempts-case when args->>'state'='queued' then 1 else 0 end,
   extra=args->'extra'
   where id=uid and state='running' and owner=args->>'owner';
  if not found then return 'false'; end if;
  if args ? 'card' then
   insert into public.aegis_cards(job,card) values(uid,args->'card') on conflict do nothing;
  end if;
  return 'true';
 elsif op='read' then
  select * into j from public.aegis_jobs where id=uid;
  if not found then return '{}'; end if;
  select coalesce(jsonb_agg(card order by seq),'[]'),coalesce(max(seq),cursor_id)
    into cards,cursor_id from public.aegis_cards where job=uid and seq>cursor_id;
  return jsonb_build_object('id',uid,'state',j.state,'progress',j.progress,'articles',cards,
   'cursor',cursor_id,'reason',j.reason,'elapsed_seconds',extract(epoch from now()-j.created)::integer,
   'result',j.extra);
 end if;
 raise exception 'Unknown operation';
end $$;
revoke all on function public.aegis_queue(text,jsonb) from public,anon,authenticated;
grant execute on function public.aegis_queue(text,jsonb) to service_role;
