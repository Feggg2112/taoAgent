-- 应用账号的权限。账号在这里只建成不能登录的角色，密码由部署步骤 set_runtime_passwords 设置。
DO $$
DECLARE r text;
BEGIN
  FOREACH r IN ARRAY ARRAY['tao_web', 'tao_worker'] LOOP
    BEGIN
      EXECUTE format('CREATE ROLE %I NOLOGIN', r);
    EXCEPTION WHEN duplicate_object OR unique_violation THEN
      NULL;  -- 角色属于整个实例，多个测试库会先后建立
    END;
  END LOOP;
END $$;

GRANT USAGE ON SCHEMA public TO tao_web, tao_worker;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO tao_web, tao_worker;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO tao_web, tao_worker;

-- 正式版本不可变；审计、口径确认和交接记录只追加
REVOKE UPDATE, DELETE, TRUNCATE ON board_version, audit_log, caliber_confirmation, asset_handover
  FROM tao_web, tao_worker;
REVOKE ALL ON django_migrations FROM tao_web, tao_worker;
GRANT SELECT ON django_migrations TO tao_web, tao_worker;

-- 应用账号不能删审计，满 365 天的清理只能经过这个函数，期限写死在库里
CREATE FUNCTION purge_audit_log(batch integer) RETURNS integer
LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp AS $$
  WITH gone AS (
    DELETE FROM audit_log
    WHERE id IN (
      SELECT id FROM audit_log WHERE occurred_at < now() - interval '365 days'
      ORDER BY id LIMIT least(batch, 1000)
    )
    RETURNING 1
  )
  SELECT count(*)::integer FROM gone;
$$;
REVOKE ALL ON FUNCTION purge_audit_log(integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION purge_audit_log(integer) TO tao_worker;
