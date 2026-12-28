#!/usr/bin/env bash
# 只管理独立开发库，不加载项目根目录的全栈 Compose 配置。
set -euo pipefail
cd -- "$(dirname -- "$0")/deploy/postgres"
fail() { echo "错误：$*" >&2; exit 1; }
compose() { docker compose -p tao-dev-postgres -f compose.yaml "$@"; }

docker compose version >/dev/null || fail "请安装 Docker 和支持 --wait 的 Compose v2"
docker info >/dev/null || fail "请启动 Docker 并确认当前用户有访问权限"
compose config --quiet
[[ -f init.sql && -f readonly.sql && ! -L db_owner ]] || fail "请检查 init.sql 和 db_owner 文件"
umask 077
# Compose 以只读文件挂载密码，限制宿主机目录访问，同时允许容器内 postgres 读取。
chmod 700 .
chmod 644 init.sql
generate_password() {
    # 在同一文件系统原子创建，避免并发部署覆盖密码。
    tmp=$(mktemp .env.db_owner.XXXXXXXX)
    trap 'rm -f -- "$tmp"' EXIT
    openssl rand -hex 32 > "$tmp" || fail "请检查 OpenSSL 是否可用"
    ln "$tmp" "$1"
    rm -f -- "$tmp"
    trap - EXIT
}
if [[ ! -e db_owner ]]; then
    volumes=$(docker volume ls --format '{{.Name}}')
    if grep -Fxq tao-dev-postgres_data <<< "$volumes"; then
        fail "已有数据卷但缺少 db_owner，请先从备份恢复原密码文件"
    fi
    generate_password db_owner
fi
[[ -f db_owner && -s db_owner ]] || fail "密码文件异常，请恢复 db_owner"
chmod 444 db_owner
compose up -d --wait db
# 通过 TCP 验证密码和专用库标记，避免仅凭容器健康状态判定成功。
marker=$(compose exec -T db sh -ec '
    export PGPASSWORD="$(cat /run/secrets/db_owner)"
    exec psql -XAtw -h 127.0.0.1 -U tao_owner -d tao -v ON_ERROR_STOP=1
' <<'SQL'
SELECT shobj_description(oid,'pg_database') FROM pg_database WHERE datname=current_database();
SQL
)
case "$marker" in
    tao-dev-empty-v1) echo "专用空库已就绪，等待开发机首次连接" ;;
    tao-dev-bound-v1) echo "已绑定的开发库已就绪" ;;
    *) fail "未识别到专用开发库标记，请核对数据卷" ;;
esac
# 密码由宿主机保管，通过标准输入传给容器，不放在命令行或镜像中。
owner_sql() {
    compose exec -T db sh -ec '
        export PGPASSWORD="$(cat /run/secrets/db_owner)"
        exec psql -XAtw -h 127.0.0.1 -U tao_owner -d tao -v ON_ERROR_STOP=1 "$@"
    ' sh "$@"
}
exists=$(owner_sql <<< "SELECT count(*) FROM pg_roles WHERE rolname='tao_readonly'")
[[ ! -L db_readonly ]] || fail "拒绝使用链接形式的 db_readonly"
if [[ "$exists" == 0 ]]; then
    if [[ ! -e db_readonly ]]; then
        generate_password db_readonly
    fi
    [[ -f db_readonly && -s db_readonly ]] || fail "请检查 db_readonly"
    # SQL 用 -c 传入，标准输入只供 psql 两次读取密码，防止密码被当作 SQL。
    password=$(<db_readonly)
    [[ "$password" =~ ^[0-9a-f]{64}$ ]] || fail "只读密码文件格式异常"
    printf '%s\n' "$password" "$password" | owner_sql -1 \
        -c "CREATE ROLE tao_readonly LOGIN" \
        -c "COMMENT ON ROLE tao_readonly IS 'tao-dev-readonly-v1'" \
        -c "$(cat readonly.sql)" -c '\password tao_readonly'
    unset password
else
    [[ -f db_readonly && -s db_readonly ]] || fail "已有只读账号，请恢复原 db_readonly"
    owner_sql < readonly.sql
fi
chmod 600 db_readonly
compose exec -T db sh -ec '
    read -r PGPASSWORD
    export PGPASSWORD
    exec psql -XAtw -h 127.0.0.1 -U tao_readonly -d tao -c "SHOW transaction_read_only"
' < db_readonly | grep -qx on || fail "只读账号验证失败，请检查原密码文件与角色权限"
# 两个账号都验证成功后才显示连接信息。
echo "数据库已就绪。以下为明文密码，请勿分享终端记录。"
echo "服务器监听：127.0.0.1:55433"
echo "数据库：tao"
printf '主账号：tao_owner\n主账号密码：%s\n' "$(<db_owner)"
printf '只读账号：tao_readonly\n只读账号密码：%s\n' "$(<db_readonly)"
echo "开发机请通过 scp 复制主账号密码文件：$PWD/db_owner"
