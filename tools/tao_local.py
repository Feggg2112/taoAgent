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
import socket
import subprocess
import time
import urllib.request
from pathlib import Path

import nodejs_wheel
import psutil
import psycopg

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
PNPM = MODULES / "pnpm/bin/pnpm.mjs"
HOST = "127.0.0.1"
HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def install():
    """按锁文件同步，避免使用或修改系统 PostgreSQL。"""
    if not CTL.exists() or not PNPM.exists():
        npm = NODE_ROOT / "lib/node_modules/npm/bin/npm-cli.js"
        TOOLS.mkdir(exist_ok=True)
        subprocess.run(
            [
                NODE,
                npm,
                "install",
                "--prefix",
                TOOLS,
                "--ignore-scripts",
                "--no-audit",
                "--no-fund",
                f"@embedded-postgres/{ARCH}@18.7.0-beta.19",
                "pnpm@12.3.4",
            ],
            cwd=TOOLS,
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
    subprocess.run([NODE, PNPM, "install", "--frozen-lockfile"], cwd=ROOT, check=True)


def ports():
    """同时占住候选端口，避免几项服务分到相同端口。"""
    sockets = []
    try:
        for preferred in (5181, 8180, 55432):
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


def credentials():
    """已有集群缺失密钥时停止，防止覆盖旧凭据。"""
    for name in (
        "db_owner",
        "db_web",
        "db_worker",
        "secret_key",
        "master_keys",
        "admin",
    ):
        path = DATA / name
        if path.is_file() and path.stat().st_size:
            continue
        if DB.exists():
            raise RuntimeError(f"请先从备份恢复 {path}")
        value = "T9" + secrets.token_urlsafe(36)
        if name == "master_keys":
            key = base64.b64encode(secrets.token_bytes(32)).decode()
            value = json.dumps({"current": "k1", "keys": {"k1": key}})
        with path.open("x") as f:
            f.write(value)
    for name in ("files", "staging"):
        (DATA / name).mkdir(exist_ok=True)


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
    return dict(
        os.environ,
        DJANGO_SETTINGS_MODULE="tao.settings."
        + {"owner": "migrate", "web": "local"}.get(role, role),
        TAO_DB_USER="tao_" + role,
        TAO_DB_HOST=HOST,
        TAO_DB_PORT=str(state["db"]),
        TAO_DB_NAME="tao",
        TAO_DB_PASSWORD_FILE=str(DATA / ("db_" + role)),
        TAO_SECRET_KEY_FILE=str(DATA / "secret_key"),
        TAO_MASTER_KEYS_FILE=str(DATA / "master_keys"),
        TAO_STAGING_DIR=str(DATA / "staging"),
        TAO_FILES_DIR=str(DATA / "files"),
        TAO_PUBLIC_URL=state["url"],
        TAO_LOCAL_GRANT=str(DATA / "devtools-browser"),
        TAO_ALLOWED_HOSTS=HOST,
        TAO_COOKIE_SECURE="0",
        PYTHONUTF8="1",
        PYTHONUNBUFFERED="1",
    )


def prepare(state):
    owner = environment("owner", state)
    owner.update(
        TAO_WEB_PASSWORD_FILE=str(DATA / "db_web"),
        TAO_WORKER_PASSWORD_FILE=str(DATA / "db_worker"),
    )
    for args in (["migrate", "--noinput"], ["set_runtime_passwords"]):
        subprocess.run([PY, "manage.py", *args], cwd=SERVER, env=owner, check=True)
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
            environment("web", state), TAO_ADMIN_PASSWORD_FILE=str(DATA / "admin")
        ),
        check=True,
    )


def launch(state, name, args, env, cwd=SERVER):
    if WIN and name in ("api", "worker"):
        marker = DATA / (name + ".stop")
        marker.unlink(missing_ok=True)
        args = [PY, ROOT / "tools/tao_windows_service.py", marker, *args[2:]]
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


def stop(state):
    for name, identity in reversed(state.get("processes", {}).items()):
        if p := process(identity):
            try:
                if WIN and name in ("api", "worker"):
                    # Windows 的 terminate 会直接杀死虚拟环境启动器，改由进程自行收尾。
                    (DATA / (name + ".stop")).touch()
                else:
                    p.terminate()
                p.wait(30)
            except psutil.NoSuchProcess:
                pass
    if (DB / "postmaster.pid").exists() and subprocess.run(
        [CTL, "-D", DB, "status"], check=False, stdout=subprocess.DEVNULL
    ).returncode == 0:
        subprocess.run([CTL, "-D", DB, "-m", "fast", "-w", "stop"], check=True)
    STATE.unlink(missing_ok=True)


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
            host=HOST,
            port=state["db"],
            dbname="tao",
            user="tao_web",
            password=(DATA / "db_web").read_text(),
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


def start():
    install()
    credentials()
    web, api, db = ports()
    state = {
        "url": f"http://{HOST}:{web}",
        "api": f"http://{HOST}:{api}",
        "db": db,
        "processes": {},
    }
    save(state)
    try:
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
        for _ in range(100):
            if ready(state):
                return state
            if not all(map(process, state["processes"].values())):
                break
            time.sleep(0.3)
        raise RuntimeError(f"启动失败，检查 {DATA} 下的日志")
    except BaseException:
        stop(state)
        raise


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action",
        nargs="?",
        default="start",
        choices=["start", "stop", "restart", "status", "allow", "revoke"],
    )
    parser.add_argument("browser", nargs="?")
    args = parser.parse_args()
    action = args.action
    if action != "allow" and args.browser:
        parser.error("仅 allow 接受浏览器编号")
    os.umask(0o077)
    DATA.mkdir(parents=True, exist_ok=True)
    print("本机目录", DATA, flush=True)
    os.environ["PATH"] = str(NODE.parent) + os.pathsep + os.environ["PATH"]
    for key in list(os.environ):
        if key.startswith(
            ("TAO_DB_", "PG", "UV_PROJECT_ENVIRONMENT", "VIRTUAL_ENV", "PYTHONPATH")
        ):
            del os.environ[key]
    with (DATA / "lock").open("a+b") as lock:
        if WIN:
            import msvcrt

            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        state = json.loads(STATE.read_text()) if STATE.exists() else {}
        # 只有本机系统账号能写入授权文件，编号本身不能代替浏览器凭据。
        grant = DATA / "devtools-browser"
        if action == "revoke":
            grant.unlink(missing_ok=True)
            print("已撤销本机快切权限，已有业务登录保持不变")
            return
        if action == "allow":
            code = args.browser or ""
            if len(code) != 20 or any(c not in "0123456789abcdef" for c in code):
                parser.error("请使用本机面板显示的浏览器编号")
            if not ready(state):
                raise SystemExit("本机服务未就绪")
            temp = grant.with_suffix(".tmp")
            temp.write_text(code, encoding="ascii")
            temp.replace(grant)
            print("已授权该浏览器，最多 8 小时。请返回面板刷新")
            return
        if action in ("status", "start") and ready(state):
            print(state["url"])
            return
        if action == "status":
            raise SystemExit("未运行或未就绪")
        stop(state)
        if action != "stop":
            print(start()["url"], "账号 admin，初始密码文件", DATA / "admin")


if __name__ == "__main__":
    main()
