-- Security fixes for 001_cynobot_cloud.sql. Safe to run more than once.
--
--   1. Only a Master can register robots or rotate sync tokens.
--   2. Other staff can no longer write a robot's token hash straight into the table.
--   3. Invites can only be claimed by someone who has confirmed the email address.
--   4. Audit log entries must carry the writer's own name and role.
--   5. Commands a robot never collected expire, and any API key inside them is wiped.
--
-- Run it in the Supabase dashboard: SQL Editor > New query > paste > Run.

begin;

-- 1. Robot registration and token rotation -----------------------------------------------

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
    if v_role is distinct from 'master' then   -- an account with no role is NULL, and NULL <> 'master' is not true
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
            insert into public.kb_entries (robot_id, id, title, keywords, answer, source, verified, icon, image, link, sort_order, updated_by, deleted)
            select p_id, id, title, keywords, answer, source, verified, icon, image, link, sort_order, coalesce(v_email, 'master'), false
            from public.kb_entries
            where robot_id = p_clone_from and deleted = false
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

-- 2. Robots table: staff may edit the name, organisation and version, nothing else ---------

revoke insert, update on public.robots from anon, authenticated;
grant update (name, organization, version) on public.robots to authenticated;

-- 3. Claiming an invite ------------------------------------------------------------------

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

    -- An invite belongs to whoever owns the mailbox, so the address must be confirmed first.
    if not exists (select 1 from auth.users u where u.id = v_uid and u.email_confirmed_at is not null) then
        return jsonb_build_object(
            'authorized', false,
            'email', v_email,
            'reason', 'Confirm your email address first, using the link we sent you, then sign in again.'
        );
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

-- 4. Audit log ---------------------------------------------------------------------------

drop policy if exists audit_insert on public.audit_log;
create policy audit_insert on public.audit_log
for insert to authenticated
with check (
    public.has_robot_access(robot_id)
    and actor_role = public.current_admin_role()
    and actor_email = (select a.email from public.admin_users a where a.user_id = (select auth.uid()))
);

-- 5. Commands that were never collected --------------------------------------------------

-- Old live controls must not fire when a robot comes back. New keys may wait a day for it.
create or replace function public.command_lifetime(p_action text)
returns interval
language sql
immutable
set search_path = public
as $$
    select case when p_action = 'add_backup_keys' then interval '24 hours' else interval '10 minutes' end;
$$;

create or replace function public.expire_robot_commands()
returns void
language sql
security definer
set search_path = public, extensions
as $$
    update public.robot_commands
    set status = 'failed',
        result = '{"error": "expired before the robot collected it"}'::jsonb,
        payload = case when action = 'add_backup_keys' then '{"scrubbed": true}'::jsonb else payload end,
        completed_at = now()
    where status = 'pending'
      and created_at <= now() - public.command_lifetime(action);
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
    where robot_id = p_robot_id and status = 'pending' and created_at > now() - public.command_lifetime(action);

    return jsonb_build_object('revision', v_rev, 'pending_commands', v_pending);
end;
$$;

create or replace function public.robot_pull_bundle(p_robot_id text, p_token text)
returns jsonb
language plpgsql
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

    perform public.expire_robot_commands();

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
    where e.robot_id = p_robot_id and e.deleted = false;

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

    perform public.expire_robot_commands();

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

    perform public.expire_robot_commands();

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

revoke execute on function public.expire_robot_commands() from public, anon, authenticated;
revoke execute on function public.command_lifetime(text) from public, anon, authenticated;

select public.expire_robot_commands();

commit;

-- After running, look for token rotations and new robots you don't recognise:
--   select created_at, actor_email, action, entity_id from public.audit_log
--   where action in ('rotate_token', 'create_robot') order by created_at desc;
-- An entry with an empty actor_email was made by an account that is not staff.
