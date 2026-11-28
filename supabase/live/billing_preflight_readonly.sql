select 'new_object' as kind, c.relname as name, null::text as detail from pg_class c join pg_namespace n on n.oid=c.relnamespace
where n.nspname='public' and c.relname like 'moadoom_billing_%'
union all select 'dependency',p.proname,pg_get_function_identity_arguments(p.oid) from pg_proc p join pg_namespace n on n.oid=p.pronamespace
where n.nspname='public' and p.proname in ('moadoom_require_role','moadoom_my_entitlement','moadoom_cleanup_deleted_account')
union all select 'schema',table_name,column_name||':'||data_type from information_schema.columns
where table_schema='public' and table_name in ('moadoom_subscriptions','moadoom_member_roles') order by kind,name,detail;
