select jsonb_build_object(
 'migration_columns',(select jsonb_agg(column_name) from information_schema.columns where table_schema='supabase_migrations' and table_name='schema_migrations'),
 'billing_table_count',(select count(*) from pg_tables where schemaname='public' and tablename like 'moadoom_billing_%'),
 'legacy_subscription_fingerprint',(select md5(coalesce(string_agg(to_jsonb(s)::text,',' order by user_id),'')) from public.moadoom_subscriptions s),
 'legacy_functions_fingerprint',(select md5(string_agg(pg_get_functiondef(p.oid),'' order by p.proname)) from pg_proc p join pg_namespace n on n.oid=p.pronamespace where n.nspname='public' and p.proname in ('moadoom_my_entitlement','moadoom_cleanup_deleted_account','moadoom_require_role'))
) as preflight;
