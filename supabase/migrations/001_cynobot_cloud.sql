-- Cynobot Cloud Control & Multi-Robot Knowledge Base Sync
-- Roles:
--   master        : Full access to all robots, users, KB, configs, keys, and deletions (Cynocor owner)
--   client_admin  : Full KB/config/key/delete access ONLY for assigned robot_id(s) (e.g. IIT Lead)
--   editor        : Add/edit KB, media, persona & games for assigned robot_id(s); CANNOT delete or touch keys/users
--   operator      : Live controls, kiosk unlock, telemetry & question tester ONLY for assigned robot_id(s); read-only KB

create extension if not exists pgcrypto with schema extensions;

-- 1. Admin Users & Pre-Authorized Invites
create table if not exists public.admin_users (
    email text primary key check (email = lower(email)),
    user_id uuid unique references auth.users(id) on delete set null,
    display_name text not null default '',
    role text not null check (role in ('master', 'client_admin', 'editor', 'operator')),
    allowed_robots text[] not null default '{}'::text[],
    active boolean not null default true,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

-- 2. Robot Fleet Registry
create table if not exists public.robots (
    id text primary key check (id ~ '^[a-z0-9][a-z0-9_-]{1,48}$'),
    name text not null,
    organization text not null default 'IIT',
    version text not null default '1.0',
    sync_token_hash text not null,
    sync_token_hint text not null default '',
    revision bigint not null default 1,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

-- 3. Per-Robot Knowledge Base Entries
create table if not exists public.kb_entries (
    robot_id text not null references public.robots(id) on delete cascade,
    id text not null,
    title text not null,
    keywords text[] not null default '{}'::text[],
    answer text not null,
    source text not null default '',
    verified boolean not null default true,
    icon text not null default '',
    image text not null default '',
    link text not null default '',
    sort_order integer not null default 0,
    deleted boolean not null default false,
    updated_by text not null default '',
    updated_at timestamptz not null default now(),
    primary key (robot_id, id)
);
create index if not exists idx_kb_entries_robot_sort on public.kb_entries(robot_id, sort_order, id);

-- 4. Per-Robot Configuration Sections (assistant, games, game_content, wake, display)
create table if not exists public.robot_config (
    robot_id text not null references public.robots(id) on delete cascade,
    section text not null check (section in ('assistant', 'games', 'game_content', 'wake', 'display')),
    payload jsonb not null default '{}'::jsonb,
    updated_by text not null default '',
    updated_at timestamptz not null default now(),
    primary key (robot_id, section)
);

-- 5. Per-Robot Media Manifest (card images & puzzle images in Supabase Storage)
create table if not exists public.robot_media (
    robot_id text not null references public.robots(id) on delete cascade,
    kind text not null check (kind in ('card', 'puzzle')),
    name text not null,
    storage_path text not null,
    sha256 text not null default '',
    size_bytes integer not null default 0,
    updated_at timestamptz not null default now(),
    primary key (robot_id, kind, name)
);

-- 6. Live Robot Telemetry Heartbeats
create table if not exists public.robot_telemetry (
    robot_id text primary key references public.robots(id) on delete cascade,
    online_at timestamptz not null default now(),
    state jsonb not null default '{}'::jsonb,
    stats jsonb not null default '{}'::jsonb,
    system jsonb not null default '{}'::jsonb,
    wake jsonb not null default '{}'::jsonb,
    keys_masked jsonb not null default '{}'::jsonb,
    local_revision bigint not null default 0
);

-- 7. Remote Command Queue (NAT-friendly Web Admin -> Robot execution)
create table if not exists public.robot_commands (
    id uuid primary key default gen_random_uuid(),
    robot_id text not null references public.robots(id) on delete cascade,
    action text not null,
    payload jsonb not null default '{}'::jsonb,
    status text not null default 'pending' check (status in ('pending', 'done', 'failed')),
    result jsonb not null default '{}'::jsonb,
    created_by text not null default '',
    created_at timestamptz not null default now(),
    completed_at timestamptz
);
create index if not exists idx_robot_commands_pending on public.robot_commands(robot_id, status, created_at);

-- 8. Audit Log
create table if not exists public.audit_log (
    id bigserial primary key,
    robot_id text not null default '',
    actor_email text not null default '',
    actor_role text not null default '',
    action text not null,
    entity text not null,
    entity_id text not null default '',
    summary text not null default '',
    created_at timestamptz not null default now()
);
create index if not exists idx_audit_log_robot_created on public.audit_log(robot_id, created_at desc);

-- ============================================================================
-- Helper Functions for RBAC & Revision Bumping
-- ============================================================================

create or replace function public.current_admin_role()
returns text
language sql
stable
security definer
set search_path = public, extensions
as $$
    select u.role
    from public.admin_users u
    where u.user_id = (select auth.uid())
      and u.active = true
    limit 1;
$$;

create or replace function public.has_robot_access(p_robot_id text, p_roles text[] default array['master','client_admin','editor','operator'])
returns boolean
language sql
stable
security definer
set search_path = public, extensions
as $$
    select exists (
        select 1
        from public.admin_users u
        where u.user_id = (select auth.uid())
          and u.active = true
          and u.role = any(p_roles)
          and (u.role = 'master' or '*' = any(u.allowed_robots) or p_robot_id = any(u.allowed_robots))
    );
$$;

create or replace function public.bump_robot_revision_fn()
returns trigger
language plpgsql
security definer
set search_path = public, extensions
as $$
declare
    v_robot_id text;
begin
    v_robot_id := coalesce(new.robot_id, old.robot_id);
    if v_robot_id is not null then
        update public.robots
        set revision = revision + 1,
            updated_at = now()
        where id = v_robot_id;
    end if;
    return coalesce(new, old);
end;
$$;

drop trigger if exists trg_kb_bump_revision on public.kb_entries;
create trigger trg_kb_bump_revision
after insert or update or delete on public.kb_entries
for each row execute function public.bump_robot_revision_fn();

drop trigger if exists trg_cfg_bump_revision on public.robot_config;
create trigger trg_cfg_bump_revision
after insert or update or delete on public.robot_config
for each row execute function public.bump_robot_revision_fn();

drop trigger if exists trg_media_bump_revision on public.robot_media;
create trigger trg_media_bump_revision
after insert or update or delete on public.robot_media
for each row execute function public.bump_robot_revision_fn();

-- ============================================================================
-- Row Level Security (RLS)
-- ============================================================================

alter table public.admin_users enable row level security;
alter table public.robots enable row level security;
alter table public.kb_entries enable row level security;
alter table public.robot_config enable row level security;
alter table public.robot_media enable row level security;
alter table public.robot_telemetry enable row level security;
alter table public.robot_commands enable row level security;
alter table public.audit_log enable row level security;

-- admin_users: every active user can read their own row; master can read/write/delete all
create policy admin_users_select on public.admin_users
for select to authenticated
using (user_id = (select auth.uid()) or public.current_admin_role() = 'master');

create policy admin_users_insert on public.admin_users
for insert to authenticated
with check (public.current_admin_role() = 'master');

create policy admin_users_update on public.admin_users
for update to authenticated
using (public.current_admin_role() = 'master')
with check (public.current_admin_role() = 'master');

create policy admin_users_delete on public.admin_users
for delete to authenticated
using (public.current_admin_role() = 'master');

-- robots: never expose sync_token_hash directly via table select? Actually sync_token_hash is an irreversible SHA-256 hash,
-- and robots are only visible to users assigned to that robot (or master). Only master can insert/delete robots.
create policy robots_select on public.robots
for select to authenticated
using (public.has_robot_access(id));

create policy robots_update on public.robots
for update to authenticated
using (public.has_robot_access(id, array['master', 'client_admin']))
with check (public.has_robot_access(id, array['master', 'client_admin']));

create policy robots_delete on public.robots
for delete to authenticated
using (public.current_admin_role() = 'master');

-- kb_entries:
--   select : master, client_admin, editor, operator (assigned robot)
--   insert : master, client_admin, editor
--   update : master, client_admin, editor
--   delete : master, client_admin ONLY (editor & operator CANNOT delete!)
create policy kb_select on public.kb_entries
for select to authenticated
using (public.has_robot_access(robot_id));

create policy kb_insert on public.kb_entries
for insert to authenticated
with check (public.has_robot_access(robot_id, array['master', 'client_admin', 'editor']));

create policy kb_update on public.kb_entries
for update to authenticated
using (public.has_robot_access(robot_id, array['master', 'client_admin', 'editor']))
with check (public.has_robot_access(robot_id, array['master', 'client_admin', 'editor']));

create policy kb_delete on public.kb_entries
for delete to authenticated
using (public.has_robot_access(robot_id, array['master', 'client_admin']));

-- robot_config:
--   select : all assigned roles
--   insert/update : master, client_admin, editor (plus operator ONLY for 'wake' / 'display' live tuning via RPC)
--   delete : master, client_admin
create policy cfg_select on public.robot_config
for select to authenticated
using (public.has_robot_access(robot_id));

create policy cfg_insert on public.robot_config
for insert to authenticated
with check (public.has_robot_access(robot_id, array['master', 'client_admin', 'editor']));

create policy cfg_update on public.robot_config
for update to authenticated
using (public.has_robot_access(robot_id, array['master', 'client_admin', 'editor']))
with check (public.has_robot_access(robot_id, array['master', 'client_admin', 'editor']));

create policy cfg_delete on public.robot_config
for delete to authenticated
using (public.has_robot_access(robot_id, array['master', 'client_admin']));

-- robot_media:
create policy media_select on public.robot_media
for select to authenticated
using (public.has_robot_access(robot_id));

create policy media_insert on public.robot_media
for insert to authenticated
with check (public.has_robot_access(robot_id, array['master', 'client_admin', 'editor']));

create policy media_update on public.robot_media
for update to authenticated
using (public.has_robot_access(robot_id, array['master', 'client_admin', 'editor']))
with check (public.has_robot_access(robot_id, array['master', 'client_admin', 'editor']));

create policy media_delete on public.robot_media
for delete to authenticated
using (public.has_robot_access(robot_id, array['master', 'client_admin']));

-- robot_telemetry: read-only for assigned staff (written by robot via SECURITY DEFINER RPC)
create policy telemetry_select on public.robot_telemetry
for select to authenticated
using (public.has_robot_access(robot_id));

-- robot_commands: readable by assigned staff EXCEPT pending add_backup_keys (protects raw key in transit!)
create policy commands_select on public.robot_commands
for select to authenticated
using (
    public.has_robot_access(robot_id)
    and (action <> 'add_backup_keys' or status <> 'pending')
);

create policy commands_delete on public.robot_commands
for delete to authenticated
using (public.current_admin_role() = 'master');

-- audit_log: readable by assigned staff; master can delete
create policy audit_select on public.audit_log
for select to authenticated
using (public.current_admin_role() = 'master' or public.has_robot_access(robot_id));

create policy audit_insert on public.audit_log
for insert to authenticated
with check (public.has_robot_access(robot_id));

create policy audit_delete on public.audit_log
for delete to authenticated
using (public.current_admin_role() = 'master');

-- ============================================================================
-- Storage Bucket & Policies ('cyno-media')
-- ============================================================================

insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values (
    'cyno-media',
    'cyno-media',
    true,
    12582912, -- 12 MB
    array['image/png', 'image/jpeg', 'image/webp', 'image/gif', 'image/svg+xml']
)
on conflict (id) do update
set public = excluded.public,
    file_size_limit = excluded.file_size_limit,
    allowed_mime_types = excluded.allowed_mime_types;

drop policy if exists cyno_media_public_read on storage.objects;
create policy cyno_media_public_read on storage.objects
for select to public
using (bucket_id = 'cyno-media');

drop policy if exists cyno_media_staff_insert on storage.objects;
create policy cyno_media_staff_insert on storage.objects
for insert to authenticated
with check (
    bucket_id = 'cyno-media'
    and public.has_robot_access(split_part(name, '/', 1), array['master', 'client_admin', 'editor'])
);

drop policy if exists cyno_media_staff_update on storage.objects;
create policy cyno_media_staff_update on storage.objects
for update to authenticated
using (
    bucket_id = 'cyno-media'
    and public.has_robot_access(split_part(name, '/', 1), array['master', 'client_admin', 'editor'])
);

drop policy if exists cyno_media_admin_delete on storage.objects;
create policy cyno_media_admin_delete on storage.objects
for delete to authenticated
using (
    bucket_id = 'cyno-media'
    and public.has_robot_access(split_part(name, '/', 1), array['master', 'client_admin'])
);

-- ============================================================================
-- Web Admin Auth, Robot Provisioning & Command RPCs
-- ============================================================================

create or replace function public.ensure_my_profile()
returns jsonb
language plpgsql
security definer
set search_path = public, extensions
as $$
declare
    v_uid uuid := auth.uid();
    v_email text;
    v_count bigint;
    v_rec public.admin_users%rowtype;
begin
    if v_uid is null then
        raise exception 'Not authenticated';
    end if;

    select lower(u.email) into v_email
    from auth.users u
    where u.id = v_uid;

    if v_email is null then
        raise exception 'Account has no email';
    end if;

    -- First user ever to sign in automatically bootstraps as Master Owner!
    select count(*) into v_count from public.admin_users;
    if v_count = 0 then
        insert into public.admin_users (email, user_id, display_name, role, allowed_robots, active)
        values (v_email, v_uid, split_part(v_email, '@', 1), 'master', array['*'], true)
        returning * into v_rec;

        insert into public.audit_log (robot_id, actor_email, actor_role, action, entity, entity_id, summary)
        values ('*', v_email, 'master', 'bootstrap_master', 'admin_users', v_email, 'Bootstrapped initial Master account');

        return jsonb_build_object(
            'authorized', true,
            'email', v_rec.email,
            'display_name', v_rec.display_name,
            'role', v_rec.role,
            'allowed_robots', v_rec.allowed_robots
        );
    end if;

    -- Link user_id if Master pre-invited this email
    update public.admin_users
    set user_id = v_uid,
        updated_at = now()
    where email = v_email
      and (user_id is null or user_id = v_uid)
    returning * into v_rec;

    if not found then
        select * into v_rec from public.admin_users where user_id = v_uid;
    end if;

    if v_rec.email is null or v_rec.active = false then
        return jsonb_build_object(
            'authorized', false,
            'email', v_email,
            'reason', 'Your account has not been granted access yet. Ask the Cynocor Master administrator to authorize ' || v_email || '.'
        );
    end if;

    return jsonb_build_object(
        'authorized', true,
        'email', v_rec.email,
        'display_name', v_rec.display_name,
        'role', v_rec.role,
        'allowed_robots', v_rec.allowed_robots
    );
end;
$$;

create or replace function public.register_or_rotate_robot(
    p_id text,
    p_name text,
    p_organization text default 'IIT',
    p_version text default '1.0',
    p_rotate_token boolean default false,
    p_clone_from text default null
)
returns jsonb
language plpgsql
security definer
set search_path = public, extensions
as $$
declare
    v_role text := public.current_admin_role();
    v_email text;
    v_raw_token text := null;
    v_hash text;
    v_hint text;
    v_exists boolean;
begin
    if v_role <> 'master' then
        raise exception 'Only a Master account can register robots or rotate sync tokens';
    end if;

    select email into v_email from public.admin_users where user_id = auth.uid();
    p_id := lower(trim(p_id));
    select exists(select 1 from public.robots where id = p_id) into v_exists;

    if not v_exists or p_rotate_token then
        v_raw_token := 'cyno_rt_' || encode(extensions.gen_random_bytes(24), 'hex');
        v_hash := encode(extensions.digest(v_raw_token, 'sha256'), 'hex');
        v_hint := '…' || right(v_raw_token, 4);
    end if;

    if not v_exists then
        insert into public.robots (id, name, organization, version, sync_token_hash, sync_token_hint)
        values (p_id, trim(p_name), trim(p_organization), trim(p_version), v_hash, v_hint);

        if p_clone_from is not null and p_clone_from <> '' then
            insert into public.kb_entries (robot_id, id, title, keywords, answer, source, verified, icon, image, link, sort_order, updated_by)
            select p_id, id, title, keywords, answer, source, verified, icon, image, link, sort_order, coalesce(v_email, 'master')
            from public.kb_entries
            where robot_id = p_clone_from
            on conflict do nothing;

            insert into public.robot_config (robot_id, section, payload, updated_by)
            select p_id, section, payload, coalesce(v_email, 'master')
            from public.robot_config
            where robot_id = p_clone_from
            on conflict do nothing;
        end if;

        insert into public.audit_log (robot_id, actor_email, actor_role, action, entity, entity_id, summary)
        values (p_id, coalesce(v_email, ''), 'master', 'create_robot', 'robots', p_id, 'Created robot ' || p_name);
    else
        update public.robots
        set name = coalesce(nullif(trim(p_name), ''), name),
            organization = coalesce(nullif(trim(p_organization), ''), organization),
            version = coalesce(nullif(trim(p_version), ''), version),
            sync_token_hash = coalesce(v_hash, sync_token_hash),
            sync_token_hint = coalesce(v_hint, sync_token_hint),
            updated_at = now()
        where id = p_id;

        insert into public.audit_log (robot_id, actor_email, actor_role, action, entity, entity_id, summary)
        values (p_id, coalesce(v_email, ''), 'master', case when p_rotate_token then 'rotate_token' else 'update_robot' end, 'robots', p_id, 'Updated robot ' || p_id);
    end if;

    return jsonb_build_object(
        'robot_id', p_id,
        'sync_token', v_raw_token,
        'sync_token_hint', coalesce(v_hint, (select sync_token_hint from public.robots where id = p_id))
    );
end;
$$;

create or replace function public.enqueue_robot_command(
    p_robot_id text,
    p_action text,
    p_payload jsonb default '{}'::jsonb
)
returns jsonb
language plpgsql
security definer
set search_path = public, extensions
as $$
declare
    v_user public.admin_users%rowtype;
    v_allowed_roles text[];
    v_cmd_id uuid;
begin
    select * into v_user
    from public.admin_users
    where user_id = auth.uid() and active = true;

    if v_user.email is null then
        raise exception 'Unauthorized';
    end if;

    -- Action-level RBAC matrix
    if p_action in ('add_backup_keys', 'remove_api_key', 'restart_server') then
        v_allowed_roles := array['master', 'client_admin'];
    elsif p_action in ('prepare_greeting') then
        v_allowed_roles := array['master', 'client_admin', 'editor'];
    elsif p_action in (
        'set_state', 'open_kiosk', 'close_kiosk', 'open_display', 'close_display',
        'force_sync', 'reset_api_keys', 'set_wake', 'set_chest_scene', 'set_face_life', 'set_face_frame'
    ) then
        v_allowed_roles := array['master', 'client_admin', 'editor', 'operator'];
    else
        raise exception 'Unknown command action: %', p_action;
    end if;

    if not public.has_robot_access(p_robot_id, v_allowed_roles) then
        raise exception 'Your role (%) does not have permission for % on %', v_user.role, p_action, p_robot_id;
    end if;

    insert into public.robot_commands (robot_id, action, payload, status, created_by)
    values (p_robot_id, p_action, coalesce(p_payload, '{}'::jsonb), 'pending', v_user.email)
    returning id into v_cmd_id;

    insert into public.audit_log (robot_id, actor_email, actor_role, action, entity, entity_id, summary)
    values (
        p_robot_id,
        v_user.email,
        v_user.role,
        'command:' || p_action,
        'robot_commands',
        v_cmd_id::text,
        case when p_action = 'add_backup_keys' then 'Queued new backup Gemini API key(s) (write-only)' else 'Queued ' || p_action end
    );

    return jsonb_build_object('ok', true, 'id', v_cmd_id);
end;
$$;

-- ============================================================================
-- Robot Sync Daemon RPCs (Token-Authenticated, Scoped Strictly to 1 Robot)
-- ============================================================================

create or replace function public.verify_robot_token(p_robot_id text, p_token text)
returns boolean
language sql
stable
security definer
set search_path = public, extensions
as $$
    select exists (
        select 1
        from public.robots r
        where r.id = p_robot_id
          and p_token is not null
          and length(p_token) >= 16
          and r.sync_token_hash = encode(extensions.digest(p_token, 'sha256'), 'hex')
    );
$$;

create or replace function public.robot_check_revision(p_robot_id text, p_token text)
returns jsonb
language plpgsql
stable
security definer
set search_path = public, extensions
as $$
declare
    v_rev bigint;
    v_pending integer;
begin
    if not public.verify_robot_token(p_robot_id, p_token) then
        raise exception 'Invalid robot credentials';
    end if;

    select revision into v_rev from public.robots where id = p_robot_id;
    select count(*)::integer into v_pending
    from public.robot_commands
    where robot_id = p_robot_id and status = 'pending';

    return jsonb_build_object('revision', v_rev, 'pending_commands', v_pending);
end;
$$;

create or replace function public.robot_pull_bundle(p_robot_id text, p_token text)
returns jsonb
language plpgsql
stable
security definer
set search_path = public, extensions
as $$
declare
    v_rev bigint;
    v_entries jsonb;
    v_configs jsonb;
    v_media jsonb;
    v_cmds jsonb;
begin
    if not public.verify_robot_token(p_robot_id, p_token) then
        raise exception 'Invalid robot credentials';
    end if;

    select revision into v_rev from public.robots where id = p_robot_id;

    select coalesce(jsonb_agg(
        jsonb_build_object(
            'id', e.id,
            'title', e.title,
            'keywords', e.keywords,
            'answer', e.answer,
            'source', e.source,
            'verified', e.verified,
            'icon', e.icon,
            'image', e.image,
            'link', e.link
        ) order by e.sort_order, e.id
    ), '[]'::jsonb)
    into v_entries
    from public.kb_entries e
    where e.robot_id = p_robot_id;

    select coalesce(jsonb_object_agg(c.section, c.payload), '{}'::jsonb)
    into v_configs
    from public.robot_config c
    where c.robot_id = p_robot_id;

    select coalesce(jsonb_agg(
        jsonb_build_object(
            'kind', m.kind,
            'name', m.name,
            'storage_path', m.storage_path,
            'sha256', m.sha256,
            'size_bytes', m.size_bytes
        ) order by m.kind, m.name
    ), '[]'::jsonb)
    into v_media
    from public.robot_media m
    where m.robot_id = p_robot_id;

    select coalesce(jsonb_agg(
        jsonb_build_object(
            'id', cmd.id,
            'action', cmd.action,
            'payload', cmd.payload,
            'created_at', cmd.created_at
        ) order by cmd.created_at asc
    ), '[]'::jsonb)
    into v_cmds
    from public.robot_commands cmd
    where cmd.robot_id = p_robot_id and cmd.status = 'pending';

    return jsonb_build_object(
        'robot_id', p_robot_id,
        'revision', v_rev,
        'entries', v_entries,
        'configs', v_configs,
        'media', v_media,
        'commands', v_cmds
    );
end;
$$;

create or replace function public.robot_push_bundle(
    p_robot_id text,
    p_token text,
    p_entries jsonb default null,
    p_configs jsonb default null,
    p_media jsonb default null,
    p_replace_entries boolean default false
)
returns jsonb
language plpgsql
security definer
set search_path = public, extensions
as $$
declare
    v_item jsonb;
    v_idx integer := 0;
    v_keep_ids text[] := '{}'::text[];
    v_sec text;
    v_val jsonb;
    v_rev bigint;
begin
    if not public.verify_robot_token(p_robot_id, p_token) then
        raise exception 'Invalid robot credentials';
    end if;

    if p_entries is not null and jsonb_typeof(p_entries) = 'array' then
        for v_item in select * from jsonb_array_elements(p_entries) loop
            v_idx := v_idx + 1;
            v_keep_ids := array_append(v_keep_ids, v_item->>'id');
            insert into public.kb_entries (
                robot_id, id, title, keywords, answer, source, verified, icon, image, link, sort_order, updated_by, updated_at
            ) values (
                p_robot_id,
                v_item->>'id',
                coalesce(v_item->>'title', ''),
                coalesce((select array_agg(x) from jsonb_array_elements_text(coalesce(v_item->'keywords', '[]'::jsonb)) as x), '{}'::text[]),
                coalesce(v_item->>'answer', ''),
                coalesce(v_item->>'source', 'Synced from robot'),
                coalesce((v_item->>'verified')::boolean, true),
                coalesce(v_item->>'icon', ''),
                coalesce(v_item->>'image', ''),
                coalesce(v_item->>'link', ''),
                v_idx,
                'robot:' || p_robot_id,
                now()
            )
            on conflict (robot_id, id) do update set
                title = excluded.title,
                keywords = excluded.keywords,
                answer = excluded.answer,
                source = excluded.source,
                verified = excluded.verified,
                icon = excluded.icon,
                image = excluded.image,
                link = excluded.link,
                sort_order = excluded.sort_order,
                updated_by = excluded.updated_by,
                updated_at = now();
        end loop;

        if p_replace_entries then
            delete from public.kb_entries
            where robot_id = p_robot_id
              and not (id = any(v_keep_ids));
        end if;
    end if;

    if p_configs is not null and jsonb_typeof(p_configs) = 'object' then
        for v_sec, v_val in select * from jsonb_each(p_configs) loop
            if v_sec in ('assistant', 'games', 'game_content', 'wake', 'display') then
                insert into public.robot_config (robot_id, section, payload, updated_by, updated_at)
                values (p_robot_id, v_sec, v_val, 'robot:' || p_robot_id, now())
                on conflict (robot_id, section) do update set
                    payload = excluded.payload,
                    updated_by = excluded.updated_by,
                    updated_at = now();
            end if;
        end loop;
    end if;

    if p_media is not null and jsonb_typeof(p_media) = 'array' then
        for v_item in select * from jsonb_array_elements(p_media) loop
            insert into public.robot_media (robot_id, kind, name, storage_path, sha256, size_bytes, updated_at)
            values (
                p_robot_id,
                coalesce(v_item->>'kind', 'card'),
                v_item->>'name',
                v_item->>'storage_path',
                coalesce(v_item->>'sha256', ''),
                coalesce((v_item->>'size_bytes')::integer, 0),
                now()
            )
            on conflict (robot_id, kind, name) do update set
                storage_path = excluded.storage_path,
                sha256 = excluded.sha256,
                size_bytes = excluded.size_bytes,
                updated_at = now();
        end loop;
    end if;

    select revision into v_rev from public.robots where id = p_robot_id;
    return jsonb_build_object('ok', true, 'revision', v_rev);
end;
$$;

create or replace function public.robot_heartbeat(
    p_robot_id text,
    p_token text,
    p_state jsonb default '{}'::jsonb,
    p_stats jsonb default '{}'::jsonb,
    p_system jsonb default '{}'::jsonb,
    p_wake jsonb default '{}'::jsonb,
    p_keys_masked jsonb default '{}'::jsonb,
    p_local_revision bigint default 0
)
returns jsonb
language plpgsql
security definer
set search_path = public, extensions
as $$
declare
    v_rev bigint;
    v_cmds jsonb;
begin
    if not public.verify_robot_token(p_robot_id, p_token) then
        raise exception 'Invalid robot credentials';
    end if;

    insert into public.robot_telemetry (
        robot_id, online_at, state, stats, system, wake, keys_masked, local_revision
    ) values (
        p_robot_id, now(),
        coalesce(p_state, '{}'::jsonb),
        coalesce(p_stats, '{}'::jsonb),
        coalesce(p_system, '{}'::jsonb),
        coalesce(p_wake, '{}'::jsonb),
        coalesce(p_keys_masked, '{}'::jsonb),
        coalesce(p_local_revision, 0)
    )
    on conflict (robot_id) do update set
        online_at = now(),
        state = excluded.state,
        stats = excluded.stats,
        system = excluded.system,
        wake = excluded.wake,
        keys_masked = excluded.keys_masked,
        local_revision = excluded.local_revision;

    select revision into v_rev from public.robots where id = p_robot_id;

    select coalesce(jsonb_agg(
        jsonb_build_object(
            'id', cmd.id,
            'action', cmd.action,
            'payload', cmd.payload,
            'created_at', cmd.created_at
        ) order by cmd.created_at asc
    ), '[]'::jsonb)
    into v_cmds
    from public.robot_commands cmd
    where cmd.robot_id = p_robot_id and cmd.status = 'pending';

    return jsonb_build_object(
        'ok', true,
        'remote_revision', v_rev,
        'commands', v_cmds
    );
end;
$$;

create or replace function public.robot_ack_command(
    p_robot_id text,
    p_token text,
    p_cmd_id uuid,
    p_status text,
    p_result jsonb default '{}'::jsonb
)
returns jsonb
language plpgsql
security definer
set search_path = public, extensions
as $$
begin
    if not public.verify_robot_token(p_robot_id, p_token) then
        raise exception 'Invalid robot credentials';
    end if;

    if p_status not in ('done', 'failed') then
        raise exception 'Invalid command status';
    end if;

    -- Scrub write-only backup API key payloads the instant the robot acknowledges them!
    update public.robot_commands
    set status = p_status,
        result = coalesce(p_result, '{}'::jsonb),
        payload = case when action = 'add_backup_keys' then '{"scrubbed": true}'::jsonb else payload end,
        completed_at = now()
    where id = p_cmd_id and robot_id = p_robot_id;

    return jsonb_build_object('ok', true);
end;
$$;

-- ============================================================================
-- Enable Supabase Realtime Publication for Instant Push (< 500 ms)
-- ============================================================================
do $$
begin
    if exists (select 1 from pg_publication where pubname = 'supabase_realtime') then
        begin alter publication supabase_realtime add table public.robots; exception when duplicate_object then null; end;
        begin alter publication supabase_realtime add table public.robot_telemetry; exception when duplicate_object then null; end;
        begin alter publication supabase_realtime add table public.robot_commands; exception when duplicate_object then null; end;
    end if;
end $$;

-- ============================================================================
-- Least-Privilege Function Execute Grants
-- ============================================================================
revoke execute on function public.bump_robot_revision_fn() from public, anon, authenticated;
revoke execute on function public.verify_robot_token(text, text) from public, anon, authenticated;
grant execute on function public.verify_robot_token(text, text) to service_role;

revoke execute on function public.ensure_my_profile() from public, anon;
grant execute on function public.ensure_my_profile() to authenticated;

revoke execute on function public.register_or_rotate_robot(text, text, text, text, boolean, text) from public, anon;
grant execute on function public.register_or_rotate_robot(text, text, text, text, boolean, text) to authenticated;

revoke execute on function public.enqueue_robot_command(text, text, jsonb) from public, anon;
grant execute on function public.enqueue_robot_command(text, text, jsonb) to authenticated;

revoke execute on function public.current_admin_role() from public, anon;
grant execute on function public.current_admin_role() to authenticated;

revoke execute on function public.has_robot_access(text, text[]) from public, anon;
grant execute on function public.has_robot_access(text, text[]) to authenticated;
