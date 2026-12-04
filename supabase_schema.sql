create table if not exists public.profiles (
    user_id uuid primary key references auth.users(id) on delete cascade,
    username text not null check (username ~ '^[A-Za-z0-9_-]{3,24}$'),
    watch_order text not null default 'timeline' check (watch_order in ('timeline', 'phase'))
);

create unique index if not exists profiles_username_lower_idx on public.profiles (lower(username));

create table if not exists public.library (
    user_id uuid not null references auth.users(id) on delete cascade,
    movie_id integer not null check (movie_id > 0),
    in_watchlist boolean not null default false,
    watched boolean not null default false,
    episode integer not null default 1 check (episode between 1 and 10000),
    position double precision not null default 0 check (position between 0 and 86400),
    duration double precision not null default 0 check (duration between 0 and 86400),
    progress_recorded boolean not null default false,
    updated_at timestamptz not null default now(),
    primary key (user_id, movie_id)
);

alter table public.profiles enable row level security;
alter table public.library enable row level security;

drop policy if exists "Read own profile" on public.profiles;
create policy "Read own profile" on public.profiles for select to authenticated using (auth.uid() = user_id);
drop policy if exists "Update own profile" on public.profiles;
create policy "Update own profile" on public.profiles for update to authenticated using (auth.uid() = user_id) with check (auth.uid() = user_id);
drop policy if exists "Manage own library" on public.library;
create policy "Manage own library" on public.library for all to authenticated using (auth.uid() = user_id) with check (auth.uid() = user_id);

revoke all on public.profiles, public.library from anon, authenticated;
grant select on public.profiles to authenticated;
grant update (watch_order) on public.profiles to authenticated;
grant select, insert, update, delete on public.library to authenticated;

create or replace function public.create_profile()
returns trigger language plpgsql security definer set search_path = '' as $$
begin
    insert into public.profiles (user_id, username)
    values (new.id, new.raw_user_meta_data ->> 'username');
    return new;
end;
$$;

drop trigger if exists create_profile_on_signup on auth.users;
create trigger create_profile_on_signup after insert on auth.users for each row execute function public.create_profile();
