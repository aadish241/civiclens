-- Apply after 004_admin_review.sql. Preserve existing tickets and assignments.
begin;
alter table public.wards add column if not exists area_officer_id uuid references public.officials(id) on delete set null;
alter table public.complaints add column if not exists field_worker text;
alter table public.complaints add column if not exists duplicate_of uuid references public.complaints(id);
alter table public.complaints add column if not exists screened_at timestamptz;
alter table public.abuse_clusters add column if not exists kind text not null default 'manual';
alter table public.abuse_clusters add column if not exists detection_key text;
create unique index if not exists abuse_cluster_detection_key on public.abuse_clusters(detection_key);
create index if not exists complaints_screening_queue on public.complaints(created_at) where screened_at is null;

-- Keep the citizen's ticket and the canonical link visible after admin approval.
create or replace function public.record_duplicate_target()
returns trigger language plpgsql set search_path=pg_catalog,public as $$
begin
  update complaints set duplicate_of=new.canonical_id,sla_deadline=null where id=new.duplicate_id;
  return new;
end $$;
drop trigger if exists record_duplicate_target on public.complaint_duplicates;
create trigger record_duplicate_target after insert on public.complaint_duplicates
for each row execute function public.record_duplicate_target();
update public.complaints c set duplicate_of=d.canonical_id,sla_deadline=null
from public.complaint_duplicates d where d.duplicate_id=c.id and c.duplicate_of is null;

-- Ward ownership takes precedence over the existing departmental assignment rule.
create or replace function public.find_official_for_complaint(p_ward_id uuid, p_department_id uuid)
returns uuid language sql stable set search_path = pg_catalog, public as $$
  select coalesce(
    (select o.id from wards w join officials o on o.id=w.area_officer_id
     where w.id=p_ward_id and o.role='official' and o.is_active),
    (select o.id from officials o join official_wards ow on ow.official_id=o.id
     where ow.ward_id=p_ward_id and o.department_id=p_department_id and o.role='official' and o.is_active
     order by (select count(*) from complaints c where c.assigned_to=o.id and c.status in ('Assigned','In Progress')),o.id limit 1)
  )
$$;

update public.complaints set ward_id=public.find_ward_for_point(latitude, longitude)
where ward_id is null and status='Low-Confidence' and latitude is not null and longitude is not null;

create or replace function public.officer_ticket_action(p_actor uuid, p_ticket uuid, p_action text,
  p_worker text, p_category text, p_severity text, p_notes text, p_proof text)
returns text language plpgsql set search_path = pg_catalog, public as $$
declare
  c complaints%rowtype;
  next_status text;
  dept uuid;
  detail text;
begin
  select * into c from complaints where id=p_ticket for update;
  if not found or not exists (
      select 1 from wards w join officials o on o.id=w.area_officer_id
      where w.id=c.ward_id and o.id=p_actor and o.is_active and o.role='official' for share of w,o
  ) then raise exception 'Ticket outside assigned ward' using errcode='42501'; end if;

  if p_action='review' and c.status='Low-Confidence' then
    if p_category is null or p_category not in ('pothole','garbage','water_leak','streetlight','other')
       or p_severity is null or p_severity not in ('low','medium','high') then
      raise exception 'Choose category and severity' using errcode='22023'; end if;
    select department_id into dept from category_routing where category=p_category
      and (ward_id=c.ward_id or ward_id is null) order by ward_id nulls last limit 1;
    if dept is null then raise exception 'No routing rule for category'; end if;
    next_status := 'Assigned';
    update complaints set status=next_status, category=p_category, severity=p_severity, department_id=dept,
      sla_deadline=compute_sla_deadline(p_category,p_severity), assigned_to=p_actor where id=c.id;
    detail := 'Reviewed classification: '||p_category||', '||p_severity||'.';
  elsif p_action='dismiss' and c.status='Low-Confidence' then
    if nullif(trim(p_notes),'') is null then raise exception 'A reason is required' using errcode='22023'; end if;
    next_status := 'Closed';
    update complaints set status=next_status,closed_at=now(),sla_deadline=null,assigned_to=p_actor where id=c.id;
    detail := trim(p_notes);
  elsif p_action='start' and c.status in ('Assigned','Reopened','Escalated')
        and (c.status<>'Escalated' or c.field_worker is null) then
    if nullif(trim(p_worker),'') is null then raise exception 'A field worker is required' using errcode='22023'; end if;
    next_status := case when c.status='Escalated' then 'Escalated' else 'In Progress' end;
    update complaints set status=next_status, field_worker=trim(p_worker), assigned_to=p_actor where id=c.id;
    detail := 'Field worker: '||trim(p_worker);
  elsif p_action='resolve' and c.status in ('In Progress','Escalated') then
    if nullif(trim(p_notes),'') is null or nullif(trim(p_proof),'') is null then
      raise exception 'A proof photo and notes are required' using errcode='22023'; end if;
    next_status := 'Resolved';
    update complaints set status=next_status, assigned_to=p_actor, resolved_at=now(),
      resolution_notes=trim(p_notes),resolution_photo_url=p_proof where id=c.id;
    detail := trim(p_notes);
  else raise exception 'Ticket changed or action is unavailable'; end if;

  insert into audit_logs(complaint_id,actor_id,actor_role,action,old_value,new_value,notes)
  values(c.id,p_actor,'official','officer_'||p_action,c.status,next_status,detail);
  return next_status;
end $$;
revoke all on function public.officer_ticket_action(uuid,uuid,text,text,text,text,text,text) from public,anon,authenticated;
grant execute on function public.officer_ticket_action(uuid,uuid,text,text,text,text,text,text) to service_role;

-- Screen each intake once. Serialize candidate matching so concurrent near-identical
-- photos can see the first committed fingerprint and create only one review item.
create or replace function public.screen_civic_report(p_report uuid,p_hash text)
returns void language plpgsql set search_path=pg_catalog,public,extensions as $$
declare
  c complaints%rowtype;
  other_id uuid;
  nearby uuid[];
  involved integer;
  existing abuse_clusters%rowtype;
begin
  perform pg_advisory_xact_lock(188319,52);
  select * into c from complaints where id=p_report for update;
  if not found or c.screened_at is not null then return; end if;
  if p_hash is not null and p_hash !~ '^[01]{64}$' then raise exception 'Invalid image fingerprint'; end if;
  update complaints set perceptual_hash=p_hash, screened_at=now() where id=c.id;
  if c.latitude is null or c.longitude is null then return; end if;

  if p_hash is not null and c.status not in ('Closed','Resolved') and c.duplicate_of is null then
    for other_id in select t.id from complaints t
      where t.id<>c.id and t.status not in ('Closed','Resolved') and t.duplicate_of is null
        and t.perceptual_hash is not null and t.latitude is not null and t.longitude is not null
        and t.created_at between c.created_at-interval '30 days' and c.created_at+interval '30 days'
        and st_dwithin(st_setsrid(st_makepoint(t.longitude,t.latitude),4326)::geography,
                       st_setsrid(st_makepoint(c.longitude,c.latitude),4326)::geography,50)
        and case when t.perceptual_hash ~ '^[01]{64}$'
            then bit_count(t.perceptual_hash::bit(64) # p_hash::bit(64))<=5 else false end
    loop
      insert into abuse_clusters(kind,detection_key,description,complaint_ids)
      values('duplicate', 'duplicate:'||least(c.id,other_id)||':'||greatest(c.id,other_id),
        'Similar photos reported within 50 metres.',array[least(c.id,other_id),greatest(c.id,other_id)])
      on conflict(detection_key) do nothing;
    end loop;
  end if;

  select array_agg(t.id order by t.created_at,t.id),count(distinct t.user_id) into nearby,involved
    from complaints t where t.created_at between c.created_at-interval '10 minutes' and c.created_at
      and t.user_id is not null and t.latitude is not null and t.longitude is not null
      and st_dwithin(st_setsrid(st_makepoint(t.longitude,t.latitude),4326)::geography,
           st_setsrid(st_makepoint(c.longitude,c.latitude),4326)::geography,100);
  if c.user_id is not null and cardinality(nearby)>=5 and involved>=3 then
    select * into existing from abuse_clusters where kind='burst' and complaint_ids && nearby
      order by created_at desc,id limit 1 for update;
    if not found then
      insert into abuse_clusters(kind,detection_key,description,complaint_ids)
      values('burst','burst:'||c.id,'Multiple accounts reporting within 100 metres in 10 minutes.',nearby)
      on conflict(detection_key) do nothing;
    elsif existing.status='flagged' then
      update abuse_clusters set complaint_ids=array(select distinct x from unnest(existing.complaint_ids||nearby) x order by x)
      where id=existing.id;
    end if;
  end if;
end $$;
revoke all on function public.screen_civic_report(uuid,text) from public,anon,authenticated;
grant execute on function public.screen_civic_report(uuid,text) to service_role;
-- All officer state changes now go through the scoped workflow and its audit write.
create or replace function public.stamp_mobile_intake()
returns trigger language plpgsql set search_path='' as $$
begin
  if current_user in ('authenticated','anon') then new.created_at=now(); new.updated_at=now(); end if;
  return new;
end $$;
drop trigger if exists stamp_mobile_intake on public.complaints;
create trigger stamp_mobile_intake before insert on public.complaints for each row execute function public.stamp_mobile_intake();

create or replace function public.log_mobile_intake()
returns trigger language plpgsql security definer set search_path='' as $$
begin
  if auth.uid() = new.user_id then
    insert into public.audit_logs(complaint_id, actor_id, actor_role, action, new_value, notes)
    values(new.id,new.user_id,'citizen','complaint_submitted','Submitted','Report submitted with photo and location.');
  end if;
  return new;
end $$;
drop trigger if exists log_mobile_intake on public.complaints;
create trigger log_mobile_intake after insert on public.complaints for each row execute function public.log_mobile_intake();
drop policy if exists "Officials can update assigned complaints" on public.complaints;
-- Protect worker metadata and municipal status on direct mobile submissions.
drop policy if exists "Citizen intake fields" on public.complaints;
create policy "Citizen intake fields" on public.complaints as restrictive for insert to anon,authenticated
with check (auth.uid() is not null and user_id=auth.uid() and status='Submitted' and category='pending'
  and screened_at is null and perceptual_hash is null and duplicate_of is null and assigned_to is null and field_worker is null
  and department_id is null and ward_id is null and sla_deadline is null and not is_verified
  and resolved_at is null and closed_at is null and resolution_photo_url is null and resolution_notes is null);
-- Link the provisioned W-01 area officer automatically if unassigned.
update public.wards w
set area_officer_id = o.id
from public.officials o
where w.code = 'W-01'
  and w.area_officer_id is null
  and o.display_name = 'Thapar Ward Officer'
  and o.role = 'official'
  and o.is_active = true;

notify pgrst,'reload schema';
commit;
