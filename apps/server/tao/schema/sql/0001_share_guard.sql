-- 分享的状态与保护，原文见《08 只读分享 · 数据》。
-- 归属、授权和链接在同一条语句里读取，避免正好跨过一次交接而误判为失权。
CREATE VIEW share_state AS
SELECT s.id AS share_id, s.board_id, s.version_id, b.owner_id,
  CASE
    WHEN s.revoked_at IS NOT NULL OR s.expires_at <= now() OR b.archived_at IS NOT NULL THEN 'ended'
    WHEN NOT (
      (d.scope = 'personal' AND d.owner_id = b.owner_id)
      OR (d.scope = 'platform' AND EXISTS (
        SELECT 1 FROM source_grant g
        WHERE g.source_id = d.id AND g.user_id = b.owner_id AND g.revoked_at IS NULL))
    ) THEN 'no_access'
    WHEN d.status <> 'active' THEN 'paused'
    WHEN n.state = 'detached' THEN 'detached'
    ELSE 'ok'
  END AS state
FROM share_link s
JOIN board b ON b.id = s.board_id
JOIN board_version v ON v.id = s.version_id
JOIN data_source d ON d.id = v.source_id
LEFT JOIN version_data_binding n ON n.version_id = v.id;

-- 已失效的链接拒绝任何修改；没失效的，看板、密钥、密码和有效期也不能改，因此不存在延期的途径。
CREATE FUNCTION share_link_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.revoked_at IS NOT NULL THEN
    RAISE EXCEPTION 'share_link % is ended', OLD.id;
  END IF;
  IF (NEW.board_id, NEW.secret_hash, NEW.password_hash, NEW.expires_at)
     IS DISTINCT FROM (OLD.board_id, OLD.secret_hash, OLD.password_hash, OLD.expires_at) THEN
    RAISE EXCEPTION 'share_link % is fixed after creation', OLD.id;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER share_link_guard BEFORE UPDATE ON share_link
FOR EACH ROW EXECUTE FUNCTION share_link_guard();
