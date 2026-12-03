-- Apply after 003. This migration preserves existing reports and configuration.
begin;

create or replace function public.is_admin(user_id uuid default auth.uid())
returns boolean language sql stable security definer set search_path = '' as $$
  select exists (select 1 from public.officials
                 where id = user_id and role = 'admin' and is_active);
$$;

-- Profile owners may insert and edit their display name, but only administrators can change suspension or trust score.
create or replace function public.guard_citizen_suspension()
returns trigger language plpgsql set search_path = '' as $$
begin
  if current_user in ('anon', 'authenticated') and not public.is_admin() then
    if tg_op = 'INSERT' then
      if new.is_suspended then
        raise exception 'Administrative permission required' using errcode = '42501';
      end if;
      new.trust_score := 0.5;
    elsif tg_op = 'UPDATE' then
      if new.is_suspended is distinct from old.is_suspended
         or new.trust_score is distinct from old.trust_score then
        raise exception 'Administrative permission required' using errcode = '42501';
      end if;
    end if;
  end if;
  return new;
end;
$$;
drop trigger if exists guard_citizen_suspension on public.users;
create trigger guard_citizen_suspension before insert or update on public.users
for each row execute function public.guard_citizen_suspension();

drop policy if exists "Users can create own profile" on public.users;
create policy "Users can create own profile" on public.users
for insert to authenticated
with check (auth.uid() = id);

drop policy if exists "Suspended accounts cannot file reports" on public.complaints;
create policy "Suspended accounts cannot file reports" on public.complaints
as restrictive for insert to authenticated
with check (not exists (select 1 from public.users where id = auth.uid() and is_suspended));

drop policy if exists "Suspended accounts cannot upvote" on public.complaint_upvotes;
create policy "Suspended accounts cannot upvote" on public.complaint_upvotes
as restrictive for insert to authenticated
with check (not exists (select 1 from public.users where id = auth.uid() and is_suspended));

create or replace function public.admin_review_cluster(
  p_cluster uuid, p_actor uuid, p_action text, p_complaint uuid default null
) returns void language plpgsql set search_path = '' as $$
declare
  item public.abuse_clusters%rowtype;
  citizen uuid;
  next_status text;
begin
  if not public.is_admin(p_actor) then
    raise exception 'Active administrator required' using errcode = '42501';
  end if;
  select * into item from public.abuse_clusters where id = p_cluster for update;
  if not found or item.status <> 'flagged' then
    raise exception 'Cluster is no longer awaiting review';
  end if;
  if p_action in ('suspend', 'merge') and
     (p_complaint is null or not (p_complaint = any(item.complaint_ids))) then
    raise exception 'Select a report in this cluster';
  end if;

  case p_action
  when 'dismiss' then next_status := 'dismissed';
  when 'review' then next_status := 'reviewed';
  when 'suspend' then
    select user_id into citizen from public.complaints where id = p_complaint for update;
    if citizen is null or exists (select 1 from public.officials where id = citizen) then
      raise exception 'A citizen account linked to the report is required';
    end if;
    update public.users set is_suspended = true where id = citizen;
    insert into public.audit_logs(complaint_id, actor_id, actor_role, action, notes)
    values(p_complaint, p_actor, 'admin', 'account_suspended', 'Reporting and upvoting suspended after cluster review.');
    next_status := 'actioned';
  when 'merge' then
    perform id from public.complaints where id = any(item.complaint_ids) order by id for update;
    if cardinality(item.complaint_ids) < 2 or
       (select count(*) from public.complaints where id = any(item.complaint_ids)) <> cardinality(item.complaint_ids)
       or exists (select 1 from public.complaints where id = any(item.complaint_ids) and status in ('Processing', 'Submitted'))
       or exists (select 1 from public.complaint_duplicates where duplicate_id = any(item.complaint_ids)
                  or (canonical_id = any(item.complaint_ids) and canonical_id <> p_complaint)) then
      raise exception 'Reports must be processed, present and eligible to merge';
    end if;
    insert into public.complaint_duplicates(canonical_id, duplicate_id, match_reason)
    select p_complaint, id, 'admin_review' from public.complaints
    where id = any(item.complaint_ids) and id <> p_complaint;
    insert into public.audit_logs(complaint_id, actor_id, actor_role, action, old_value, new_value, notes)
    select id, p_actor, 'admin', 'duplicate_merged', status, 'Closed', 'Canonical report ' || p_complaint
    from public.complaints where id = any(item.complaint_ids) and id <> p_complaint;
    update public.complaints set status = 'Closed', closed_at = coalesce(closed_at, now())
    where id = any(item.complaint_ids) and id <> p_complaint;
    next_status := 'actioned';
  else
    raise exception 'Unknown review action';
  end case;
  update public.abuse_clusters set status = next_status, reviewed_at = now(), reviewed_by = p_actor where id = p_cluster;
end;
$$;
revoke all on function public.admin_review_cluster(uuid,uuid,text,uuid) from public, anon, authenticated;
grant execute on function public.admin_review_cluster(uuid,uuid,text,uuid) to service_role;
commit;
