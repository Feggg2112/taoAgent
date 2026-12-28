# /// script
# requires-python = "==3.13.*"
# dependencies = ["nodejs-wheel==24.19.0", "psutil==7.2.2", "psycopg[binary]==3.3.11"]
# ///
"""当前工作区专用的本地开发环境。仅在用户目录保存运行状态和凭据。"""

import argparse
import base64
import hashlib
import json
import os
import platform
import secrets
import shutil
import socket
import subprocess
import time
import tomllib
import urllib.request
from contextlib import ExitStack, contextmanager
from pathlib import Path

import nodejs_wheel
import psutil
import psycopg
from psycopg import sql

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "apps/server"
STUDIO = ROOT / "apps/studio"
HOME = Path.home() / ".tao-dev"
DATA = HOME / hashlib.sha256(os.fsencode(ROOT)).hexdigest()[:12]
DB = DATA / "pgdata"
STATE = DATA / "state.json"
WIN = os.name == "nt"
EXT = ".exe" if WIN else ""
UV = HOME / "bin" / ("uv" + EXT)
NODE_ROOT = Path(nodejs_wheel.__file__).resolve().parent
NODE = NODE_ROOT / ("node.exe" if WIN else "bin/node")
PY = SERVER / ".venv" / ("Scripts/python.exe" if WIN else "bin/python")
ARCH = (
    "windows-x64"
    if WIN
    else "darwin-" + ("arm64" if platform.machine() == "arm64" else "x64")
)
TOOLS = HOME / "tools"
MODULES = TOOLS / "node_modules"
PG = MODULES / "@embedded-postgres" / ARCH / "native/bin"
CTL = PG / ("pg_ctl" + EXT)
HOST = "127.0.0.1"
HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def remote_config():
    """仅显式配置才使用独立开发库。配置错误时不回退到内置库。"""
    path = ROOT / "dev.local.toml"
    if not path.exists():
        return None
    try:
        cfg = tomllib.loads(path.read_text(encoding="utf-8-sig"))["postgres"]
    except (KeyError, ValueError) as exc:
        raise SystemExit("请按 dev.example.toml 检查 dev.local.toml") from exc
    if not isinstance(cfg, dict) or type(cfg.get("enabled")) is not bool:
        raise SystemExit("请显式设置 postgres.enabled = true 或 false")
    if not cfg["enabled"]:
        return None
    host, port = cfg.get("host"), cfg.get("port")
    if host != HOST:
        raise SystemExit("请通过 SSH 隧道连接，host 应为 127.0.0.1")
    if type(port) is not int or not 1 <= port <= 65535:
        raise SystemExit("PostgreSQL 端口须为 1～65535")
    return {"host": host, "port": port}


def remote_data(remote):
    """按集群标识隔离文件与密钥，防止误接已有库或覆盖其他开发机的密码。"""
    owner = Path.home() / ".tao-remote/db_owner"
    if not owner.is_file():
        raise SystemExit("请将独立开发库的 db_owner 密码文件放在 ~/.tao-remote/")
    with psycopg.connect(
        **remote,
        dbname="tao",
        user="tao_owner",
        password=owner.read_text(encoding="utf-8").rstrip("\r\n"),
        connect_timeout=5,
    ) as conn:
        if conn.info.server_version // 10000 != 18:
            raise SystemExit("独立开发库需要 PostgreSQL 18")
        # 同一实例只允许一台开发机完成首次绑定。角色和库标记在同一事务提交。
        conn.execute("SELECT pg_advisory_xact_lock(84723019)")
        cluster, marker = conn.execute(
            "SELECT system_identifier, shobj_description(d.oid, 'pg_database') "
            "FROM pg_control_system(), pg_database d WHERE datname=current_database()"
        ).fetchone()
        data = Path.home() / ".tao-remote" / str(int(cluster))
        bound = data / "initialized"
        if marker == "tao-dev-bound-v1" and bound.is_file():
            credentials(data, remote=True)
            for role in ("web", "worker"):
                with psycopg.connect(
                    **remote,
                    dbname="tao",
                    user="tao_" + role,
                    connect_timeout=5,
                    password=(data / ("db_" + role)).read_text(),
                ):
                    pass
            return data
        if (
            marker != "tao-dev-empty-v1"
            or conn.execute(
                "SELECT EXISTS (SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
                "WHERE n.nspname NOT LIKE 'pg_%' AND n.nspname <> 'information_schema') "
                "OR EXISTS (SELECT FROM pg_roles WHERE rolname IN ('tao_web','tao_worker'))"
            ).fetchone()[0]
        ):
            raise SystemExit(
                "目标不是未绑定的专用开发库。请检查隧道或恢复 .tao-remote 备份"
            )
        data.mkdir(parents=True, exist_ok=True)
        credentials(data, remote=True)
        bound.touch()
        for role in ("web", "worker"):
            conn.execute(
                sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier("tao_" + role),
                    sql.Literal((data / ("db_" + role)).read_text()),
                )
            )
        conn.execute("COMMENT ON DATABASE tao IS 'tao-dev-bound-v1'")
    return data


def install(remote=False):
    """按锁文件同步，避免使用或修改系统 PostgreSQL。"""
    tools = HOME / "bin/remote" if remote else TOOLS
    pnpm = tools / "node_modules/pnpm/bin/pnpm.mjs"
    if not pnpm.exists() or (not remote and not CTL.exists()):
        npm = NODE_ROOT / "lib/node_modules/npm/bin/npm-cli.js"
        tools.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                NODE,
                npm,
                "install",
                "--prefix",
                tools,
                "--ignore-scripts",
                "--no-audit",
                "--no-fund",
                *([] if remote else [f"@embedded-postgres/{ARCH}@18.7.0-beta.19"]),
                "pnpm@12.3.4",
            ],
            cwd=tools,
            check=True,
        )
    subprocess.run(
        [
            UV,
            "sync",
            "--frozen",
            "--group",
            "worker",
            "--group",
            "dev",
            "--python",
            "3.13",
        ],
        cwd=SERVER,
        check=True,
    )
    subprocess.run([NODE, pnpm, "install", "--frozen-lockfile"], cwd=ROOT, check=True)


def ports(remote=False):
    """同时占住候选端口，避免几项服务分到相同端口。"""
    sockets = []
    try:
        for preferred in (5181, 8180) if remote else (5181, 8180, 55432):
            sock = socket.socket()
            sockets.append(sock)
            try:
                sock.bind((HOST, preferred))
            except OSError:
                sock.bind((HOST, 0))
        return [s.getsockname()[1] for s in sockets]
    finally:
        for s in sockets:
            s.close()


def credentials(data=DATA, *, remote=False):
    """已有集群缺失密钥时停止，防止覆盖旧凭据。"""
    for name in (
        "db_owner",
        "db_web",
        "db_worker",
        "secret_key",
        "master_keys",
        "admin",
    ):
        if remote and name == "db_owner":
            continue
        path = data / name
        if path.is_file() and path.stat().st_size:
            continue
        if (data / "initialized" if remote else DB).exists():
            raise RuntimeError(f"请先从备份恢复 {path}")
        value = "T9" + secrets.token_urlsafe(36)
        if name == "master_keys":
            key = base64.b64encode(secrets.token_bytes(32)).decode()
            value = json.dumps({"current": "k1", "keys": {"k1": key}})
        with path.open("x") as f:
            f.write(value)
    for name in ("files", "staging"):
        (data / name).mkdir(exist_ok=True)


def save(state):
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state))
    tmp.replace(STATE)


def database(port):
    if not DB.exists():
        subprocess.run(
            [
                PG / ("initdb" + EXT),
                "-D",
                DB,
                "-U",
                "tao_owner",
                "--auth=scram-sha-256",
                "--encoding=UTF8",
                "--locale=C",
                f"--pwfile={DATA / 'db_owner'}",
            ],
            check=True,
        )
    opts = f"-h {HOST} -p {port} -c max_connections=200 -c unix_socket_directories="
    subprocess.run(
        [CTL, "-D", DB, "-l", DATA / "postgres.log", "-o", opts, "-w", "start"],
        check=True,
    )
    with psycopg.connect(
        host=HOST,
        port=port,
        user="tao_owner",
        dbname="postgres",
        password=(DATA / "db_owner").read_text(),
        autocommit=True,
    ) as conn:
        if not Path(conn.execute("show data_directory").fetchone()[0]).samefile(DB):
            raise RuntimeError("数据库路径不一致")
        if not conn.execute("select 1 from pg_database where datname='tao'").fetchone():
            conn.execute("CREATE DATABASE tao")


def environment(role, state):
    data = Path(state.get("resources", DATA))
    remote = state.get("remote")
    return dict(
        os.environ,
        DJANGO_SETTINGS_MODULE="tao.settings."
        + {"owner": "migrate", "web": "local"}.get(role, role),
        TAO_DB_USER="tao_" + role,
        TAO_DB_HOST=remote["host"] if remote else HOST,
        TAO_DB_PORT=str(state["db"]),
        TAO_DB_NAME="tao",
        TAO_DB_PASSWORD_FILE=str(
            Path.home() / ".tao-remote/db_owner"
            if remote and role == "owner"
            else data / ("db_" + role)
        ),
        TAO_SECRET_KEY_FILE=str(data / "secret_key"),
        TAO_MASTER_KEYS_FILE=str(data / "master_keys"),
        TAO_STAGING_DIR=str(data / "staging"),
        TAO_FILES_DIR=str(data / "files"),
        TAO_PUBLIC_URL=state["url"],
        TAO_ENV="local",
        TAO_ALLOWED_HOSTS=HOST,
        TAO_COOKIE_SECURE="0",
        PYTHONUTF8="1",
        PYTHONUNBUFFERED="1",
    )


def prepare(state):
    data = Path(state.get("resources", DATA))
    owner = environment("owner", state)
    owner.update(
        TAO_WEB_PASSWORD_FILE=str(data / "db_web"),
        TAO_WORKER_PASSWORD_FILE=str(data / "db_worker"),
    )
    commands = [["migrate", "--noinput"]]
    if not state.get("remote"):
        commands.append(["set_runtime_passwords"])
    for args in commands:
        subprocess.run([PY, "manage.py", *args], cwd=SERVER, env=owner, check=True)
    if state.get("remote"):
        # 新库部署时尚无业务表，迁移后再按列授权。旧部署未创建账号时保持兼容。
        with psycopg.connect(
            host=owner["TAO_DB_HOST"],
            port=state["db"],
            dbname="tao",
            user="tao_owner",
            password=Path(owner["TAO_DB_PASSWORD_FILE"]).read_text().rstrip("\r\n"),
            connect_timeout=5,
        ) as conn:
            if conn.execute(
                "SELECT 1 FROM pg_roles WHERE rolname='tao_readonly'"
            ).fetchone():
                conn.execute(
                    (ROOT / "deploy/postgres/readonly.sql").read_text(encoding="utf-8")
                )
    subprocess.run(
        [
            PY,
            "manage.py",
            "create_admin",
            "--login-name",
            "admin",
            "--display-name",
            "本机管理员",
        ],
        cwd=SERVER,
        env=dict(
            environment("web", state), TAO_ADMIN_PASSWORD_FILE=str(data / "admin")
        ),
        check=True,
    )


def launch(state, name, args, env, cwd=SERVER):
    if WIN and name in ("api", "worker"):
        marker = DATA / (name + ".stop")
        marker.unlink(missing_ok=True)
        args = [PY, ROOT / "tools/dev_windows.py", marker, *args[2:]]
    flags = (
        subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP if WIN else 0
    )
    with (DATA / (name + ".log")).open("wb") as log:
        child = subprocess.Popen(
            args,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=not WIN,
            creationflags=flags,
        )
    state["processes"][name] = [child.pid, psutil.Process(child.pid).create_time()]
    save(state)


def process(identity):
    """核对进程创建时间，PID 被重用时绝不发信号。"""
    pid, started = identity
    try:
        p = psutil.Process(pid)
        if p.create_time() == started and p.status() != psutil.STATUS_ZOMBIE:
            return p
    except psutil.NoSuchProcess:
        pass
    return None


def stop(state, data=DATA):
    db = data / "pgdata"
    for name, identity in reversed(state.get("processes", {}).items()):
        if p := process(identity):
            try:
                if WIN and name in ("api", "worker"):
                    # Windows 的 terminate 会直接杀死虚拟环境启动器，改由进程自行收尾。
                    (data / (name + ".stop")).touch()
                else:
                    p.terminate()
                p.wait(30)
            except psutil.NoSuchProcess:
                pass
    if state.get("remote"):
        (data / "state.json").unlink(missing_ok=True)
        return
    if (db / "postmaster.pid").exists() and subprocess.run(
        [CTL, "-D", db, "status"], check=False, stdout=subprocess.DEVNULL
    ).returncode == 0:
        subprocess.run([CTL, "-D", db, "-m", "fast", "-w", "stop"], check=True)
    if (db / "postmaster.pid").exists():
        raise SystemExit(f"无法确认数据库已停止，请检查 {db}")
    (data / "state.json").unlink(missing_ok=True)


@contextmanager
def workspace_lock(data):
    with (data / "lock").open("a+b") as lock:
        if WIN:
            import msvcrt

            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def clean():
    """清理所有工作区共用的本机环境，不触碰系统服务或 Docker 卷。"""
    if (
        HOME.is_symlink()
        or HOME.is_junction()
        or HOME.resolve() != Path.home().resolve() / ".tao-dev"
    ):
        raise SystemExit("拒绝清理重定向的本机目录")
    if not HOME.exists():
        print("本机环境已清理")
        return
    workspaces = []
    for entry in HOME.iterdir():
        if entry.is_symlink() or entry.is_junction():
            raise SystemExit(f"请先检查目录链接 {entry}")
        if entry.is_dir() and entry.name not in {"bin", "tools"}:
            if len(entry.name) != 12 or any(
                c not in "0123456789abcdef" for c in entry.name
            ):
                raise SystemExit(f"发现未知工作区，请先检查 {entry}")
            for path in (entry / "pgdata", entry / "lock", entry / "state.json"):
                if path.is_symlink() or path.is_junction():
                    raise SystemExit(f"请先检查链接 {path}")
            workspaces.append(entry)
    print(
        f"即将永久删除 {HOME}，包括所有工作区的数据库、上传文件、密钥、日志和内置工具。"
    )
    for data in workspaces:
        print("工作区", data.name)
    try:
        confirmed = input("输入 CLEAN 确认，其他输入取消：") == "CLEAN"
    except EOFError:
        confirmed = False
    if not confirmed:
        raise SystemExit("已取消清理")
    with ExitStack() as locks:
        for data in workspaces:
            locks.enter_context(workspace_lock(data))
        for data in workspaces:
            state = data / "state.json"
            current = json.loads(state.read_text()) if state.exists() else {}
            if current.get("remote") and (data / "pgdata/postmaster.pid").exists():
                raise SystemExit("检测到独立运行的本机数据库，请先检查 " + str(data))
            stop(current, data)
    shutil.rmtree(HOME)
    print("已卸载本机开发环境", HOME)


def ready(state):
    if len(state.get("processes", {})) != 3 or not all(
        map(process, state["processes"].values())
    ):
        return False
    try:
        with HTTP.open(state["api"] + "/healthz", timeout=2) as r:
            if r.status != 200:
                return False
        with (DATA / "worker.log").open("rb") as log:
            worker_id = next(
                (
                    row["worker_id"]
                    for line in log.readlines(65536)
                    if line.startswith(b"{")
                    and (row := json.loads(line)).get("message") == "worker_started"
                ),
                None,
            )
        if not worker_id:
            return False
        with psycopg.connect(
            host=(state.get("remote") or {}).get("host", HOST),
            port=state["db"],
            dbname="tao",
            user="tao_web",
            password=(Path(state.get("resources", DATA)) / "db_web").read_text(),
            connect_timeout=2,
        ) as conn:
            if not conn.execute(
                "SELECT 1 FROM worker_heartbeat WHERE worker_id=%s "
                "AND last_seen_at > now() - interval '30 seconds'",
                (worker_id,),
            ).fetchone():
                return False
        with HTTP.open(state["url"] + "/api/v1/session", timeout=2) as r:
            return bool(json.load(r)["csrf_token"])
    except (OSError, ValueError, KeyError, psycopg.Error):
        return False


def start(remote=None):
    if remote:
        data = remote_data(remote)
        web, api = ports(remote=True)
        db = remote["port"]
    else:
        data = DATA
        credentials()
        web, api, db = ports()
    install(remote=bool(remote))
    state = {
        "url": f"http://{HOST}:{web}",
        "api": f"http://{HOST}:{api}",
        "db": db,
        "remote": remote,
        "resources": str(data),
        "processes": {},
    }
    save(state)
    try:
        if not remote:
            database(db)
        prepare(state)
        launch(
            state,
            "api",
            [
                PY,
                "-m",
                "uvicorn",
                "tao.asgi:application",
                "--no-proxy-headers",
                "--host",
                HOST,
                "--port",
                str(api),
            ],
            environment("web", state),
        )
        launch(state, "worker", [PY, "-m", "tao.worker"], environment("worker", state))
        launch(
            state,
            "vite",
            [
                NODE,
                STUDIO / "node_modules/vite/bin/vite.js",
                "--bypass-lock",
                "--port",
                str(web),
            ],
            dict(
                os.environ,
                VITE_API_TARGET=state["api"],
                VITE_MOCK="0",
                TAO_LOCAL_VITE="1",
            ),
            STUDIO,
        )
        # 冷启动时 Worker 导入模型依赖和建立隧道连接可能超过半分钟。
        for _ in range(600 if remote else 100):
            if ready(state):
                return state
            if not all(map(process, state["processes"].values())):
                break
            time.sleep(0.3)
        raise RuntimeError(f"启动失败，检查 {DATA} 下的日志")
    except BaseException:
        stop(state)
        raise


def devtools_flag():
    """本机默认开启，只从根目录 .env 读取此开关，环境变量优先。"""
    value = os.environ.get("TAO_DEVTOOLS")
    path = ROOT / ".env"
    if value is None and path.is_file():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            key, sep, raw = line.partition("=")
            if sep and key.strip() == "TAO_DEVTOOLS":
                value = raw.split("#", 1)[0].strip().strip("'\"")
    return "1" if value in (None, "1") else "0"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action",
        nargs="?",
        default="start",
        choices=["start", "stop", "restart", "status", "clean"],
    )
    args = parser.parse_args()
    action = args.action
    os.umask(0o077)
    os.environ["PATH"] = str(NODE.parent) + os.pathsep + os.environ["PATH"]
    for key in list(os.environ):
        if key.startswith(
            ("TAO_DB_", "PG", "UV_PROJECT_ENVIRONMENT", "VIRTUAL_ENV", "PYTHONPATH")
        ):
            del os.environ[key]
    if action == "clean":
        clean()
        return
    os.environ["TAO_DEVTOOLS"] = devtools_flag()
    DATA.mkdir(parents=True, exist_ok=True)
    print("本机目录", DATA, flush=True)
    with workspace_lock(DATA):
        state = json.loads(STATE.read_text()) if STATE.exists() else {}
        remote = remote_config() if action in ("start", "restart") else None
        if action == "start" and state and state.get("remote") != remote:
            raise SystemExit("数据库配置已更改，请执行 restart 切换")
        if action in ("status", "start") and ready(state):
            print(state["url"])
            return
        if action == "status":
            raise SystemExit("未运行或未就绪")
        if state or not remote:
            stop(state)
        if action != "stop":
            started = start(remote)
            print(
                started["url"],
                "账号 admin，初始密码文件",
                Path(started["resources"]) / "admin",
            )


if __name__ == "__main__":
    main()
