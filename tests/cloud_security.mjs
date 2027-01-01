/* Runs the Supabase migrations in a throwaway in-memory Postgres and tries to break in.

     npm install --no-save @electric-sql/pglite@0.6.4
     node tests/cloud_security.mjs

   Nothing here touches the real project. Every account below is invented. */
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { pathToFileURL } from 'node:url';

const need = createRequire(pathToFileURL(`${process.env.PGLITE_DIR || process.cwd()}/x.js`));
const { PGlite } = await import(pathToFileURL(need.resolve('@electric-sql/pglite')));
const { pgcrypto } = await import(pathToFileURL(need.resolve('@electric-sql/pglite/contrib/pgcrypto')));
const sql = (n) => readFileSync(new URL(`../supabase/migrations/${n}`, import.meta.url), 'utf8');

const ID = { master: 1, iit: 2, operator: 3, stranger: 4, unconfirmed: 5 };
const uid = (who) => `00000000-0000-0000-0000-00000000000${ID[who]}`;

async function fresh(...migrations) {
  const db = new PGlite({ extensions: { pgcrypto } });
  // The parts of Supabase the migrations rely on, including its broad default grants.
  await db.exec(`
    create role anon; create role authenticated; create role service_role;
    create schema extensions; create schema auth; create schema storage;
    grant usage on schema public, extensions, auth, storage to anon, authenticated, service_role;
    create table auth.users (id uuid primary key, email text, email_confirmed_at timestamptz);
    create function auth.uid() returns uuid language sql stable as $$ select nullif(current_setting('request.uid', true), '')::uuid $$;
    create table storage.buckets (id text primary key, name text, public boolean, file_size_limit bigint, allowed_mime_types text[]);
    create table storage.objects (id bigserial primary key, bucket_id text, name text);
    alter table storage.objects enable row level security;
    alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
    alter default privileges in schema public grant all on sequences to anon, authenticated, service_role;
    alter default privileges in schema public grant execute on functions to anon, authenticated, service_role;`);
  for (const [who, n] of Object.entries(ID)) await db.query('insert into auth.users values ($1, $2, $3)', [uid(who), `${who}@example.test`, who === 'unconfirmed' ? null : new Date()]);
  await db.exec(sql('001_cynobot_cloud.sql'));
  const as = async (who, text, args = []) => {
    await db.exec(`set role ${who === 'robot' ? 'anon' : 'authenticated'}; select set_config('request.uid', '${ID[who] ? uid(who) : ''}', false);`);
    try { return { rows: (await db.query(text, args)).rows }; } catch (e) { return { error: e.message }; } finally { await db.exec('reset role;'); }
  };
  await as('master', 'select ensure_my_profile()');      // the first account becomes Master
  const token = (await as('master', "select register_or_rotate_robot('bot-a', 'Bot A') r")).rows[0].r.sync_token;
  await as('master', "select register_or_rotate_robot('bot-b', 'Bot B')");
  for (const [who, role] of [['iit', 'client_admin'], ['operator', 'operator'], ['unconfirmed', 'client_admin']]) {
    await as('master', "insert into admin_users (email, role, allowed_robots) values ($1, $2, '{bot-a}')", [`${who}@example.test`, role]);
    if (who !== 'unconfirmed') await as(who, 'select ensure_my_profile()');
  }
  for (const m of migrations) await db.exec(sql(m));
  return { db, as, token };
}

let failed = 0;
const check = (name, ok, extra = '') => { console.log(`${ok ? 'ok  ' : 'FAIL'} ${name}${ok ? '' : ` ${JSON.stringify(extra)}`}`); if (!ok) failed++; };
const rotate = "select register_or_rotate_robot('bot-a', 'x', p_rotate_token => true) r";

// Before the fix: proves the test can see the problem.
{
  const { as } = await fresh();
  const r = await as('stranger', rotate);
  check('without 002, a stranger can take over a robot (the bug)', Boolean(r.rows?.[0].r.sync_token), r);
}

const { db, as, token } = await fresh('002_security_fixes.sql', '002_security_fixes.sql');   // twice: it must be repeatable
const hash = async () => (await db.query("select sync_token_hash h from robots where id = 'bot-a'")).rows[0].h;
const before = await hash();

for (const who of ['stranger', 'iit', 'operator']) {
  check(`${who} cannot rotate a token`, /Only a Master/.test((await as(who, rotate)).error || ''));
  check(`${who} cannot add a robot`, /Only a Master/.test((await as(who, "select register_or_rotate_robot('evil', 'Evil')")).error || ''));
}
check('signed-out visitors cannot rotate a token', /permission denied/.test((await as('robot', rotate)).error || ''));
check('a robot admin cannot write the token hash directly', /permission denied/.test((await as('iit', "update robots set sync_token_hash = 'x' where id = 'bot-a'")).error || ''));
check('the token is unchanged after all that', before === (await hash()));
check('a robot admin can still rename their robot', !(await as('iit', "update robots set name = 'Lobby' where id = 'bot-a'")).error);
check('the Master can still rotate a token', Boolean((await as('master', "select register_or_rotate_robot('bot-b', 'Bot B', p_rotate_token => true) r")).rows?.[0].r.sync_token));
check('a stranger sees no robots, facts or staff', (await as('stranger', 'select (select count(*) from robots) + (select count(*) from kb_entries) + (select count(*) from admin_users) n')).rows[0].n == 0);

const claim = (await as('unconfirmed', 'select ensure_my_profile() r')).rows[0].r;
check('an invite needs a confirmed email', claim.authorized === false && /Confirm/.test(claim.reason), claim);
await db.query('update auth.users set email_confirmed_at = now() where id = $1', [uid('unconfirmed')]);
check('the invite works once confirmed', (await as('unconfirmed', 'select ensure_my_profile() r')).rows[0].r.authorized === true);

const log = "insert into audit_log (robot_id, actor_email, actor_role, action, entity) values ('bot-a', $1, $2, 'save', 'kb')";
check('staff can write their own audit entry', !(await as('iit', log, ['iit@example.test', 'client_admin'])).error);
check('staff cannot sign an entry as someone else', /row-level security/.test((await as('iit', log, ['master@example.test', 'master'])).error || ''));

const send = (who, action, payload) => as(who, 'select enqueue_robot_command($1, $2, $3) r', ['bot-a', action, payload]);
const pull = async () => (await as('robot', "select robot_pull_bundle('bot-a', $1) r", [token])).rows[0].r.commands.map((c) => c.action).sort();
const pending = async () => (await as('robot', "select robot_check_revision('bot-a', $1) r", [token])).rows[0].r.pending_commands;
await send('iit', 'add_backup_keys', { keys: 'not-a-real-key' }); await send('operator', 'open_kiosk', {});
check('fresh commands reach the robot', (await pending()) === 2 && (await pull()).join() === 'add_backup_keys,open_kiosk');
await db.exec("update robot_commands set created_at = now() - interval '1 hour'");
check('an hour later only the key is still waiting', (await pending()) === 1 && (await pull()).join() === 'add_backup_keys');
await db.exec("update robot_commands set created_at = now() - interval '2 days'");
check('after a day nothing is left to run', (await pending()) === 0 && (await pull()).length === 0);
check('the uncollected key is wiped', !JSON.stringify((await db.query('select * from robot_commands')).rows).includes('not-a-real-key'));
check('a robot with a wrong token gets nothing', /Invalid robot/.test((await as('robot', "select robot_pull_bundle('bot-a', 'wrong-token-wrong-token')")).error || ''));
check('the heartbeat still works', !(await as('robot', "select robot_heartbeat('bot-a', $1)", [token])).error);

console.log(failed ? `${failed} failed` : 'All cloud security checks passed');
process.exit(failed ? 1 : 0);
