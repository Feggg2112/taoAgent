-- 部署已有库及开发机迁移后共用。只向本脚本创建的角色开放普通业务表。
DO $readonly$
DECLARE
    t record;
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_roles
        WHERE rolname = 'tao_readonly'
          AND shobj_description(oid, 'pg_authid') = 'tao-dev-readonly-v1'
          AND rolcanlogin AND NOT (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls)
          AND NOT EXISTS (SELECT FROM pg_auth_members WHERE member = pg_roles.oid)
    ) THEN
        RAISE EXCEPTION '只读角色来源或权限异常，请检查 tao_readonly';
    END IF;

    GRANT CONNECT ON DATABASE tao TO tao_readonly;
    GRANT USAGE ON SCHEMA public TO tao_readonly;
    ALTER ROLE tao_readonly SET default_transaction_read_only = on;
    -- 按列授权，避免后续新增敏感列自动继承访问权限。
    FOR t IN
        SELECT c.relname, string_agg(quote_ident(a.attname), ', ' ORDER BY a.attnum) AS cols
        FROM pg_class c
        JOIN pg_attribute a ON a.attrelid = c.oid
        WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p')
          AND c.relowner = 'tao_owner'::regrole AND c.relname <> 'django_session'
          AND a.attnum > 0 AND NOT a.attisdropped
          AND a.attname !~ '(password|secret|ciphertext|nonce|session_key)'
        GROUP BY c.relname
    LOOP
        EXECUTE format('GRANT SELECT (%s) ON public.%I TO tao_readonly', t.cols, t.relname);
    END LOOP;
END
$readonly$;
