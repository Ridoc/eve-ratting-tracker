import os
import secrets
import hashlib
import shutil
import socket
import shutil as shell_shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for_server(url, timeout=12):
    import httpx
    deadline = time.time() + timeout
    last = None
    with httpx.Client(timeout=1, trust_env=False) as client:
        while time.time() < deadline:
            try:
                r = client.get(url)
                if r.status_code == 200:
                    return
            except Exception as e:
                last = e
            time.sleep(0.15)
    raise RuntimeError(f"Test server did not start: {last}")


@pytest.fixture(scope="session")
def test_app(tmp_path_factory):
    work = tmp_path_factory.mktemp("eve_ratting_tracker")
    for name in ["app.py", "accounts.py", "static", "templates"]:
        src = PROJECT_ROOT / name
        dst = work / name
        if src.is_dir():
            shutil.copytree(src, dst)
        else:
            shutil.copy2(src, dst)

    port = free_port()
    env = os.environ.copy()
    env.update({
        "TRACKER_HOST": "127.0.0.1",
        "TRACKER_DB_PATH": str(work / "ratting_tracker.db"),
        "DATABASE_URL": "",
        "APP_ACCESS_KEY": "",
        "TRACKER_PORT": str(port),
        "EVE_CLIENT_ID": "test-client-id",
        "EVE_CLIENT_SECRET": "",
        "EVE_CALLBACK_URL": f"http://127.0.0.1:{port}/callback",
        "PYTHONUNBUFFERED": "1",
        "ESI_AUTO_SYNC_INITIAL_DELAY_SECONDS": "3600",
        "ESI_AUTO_SYNC_SECONDS": "1800",
        # BATCH_2 (plan-spec-eve-ratting-ship-corp-sharing.yaml EDIT 6): no real ESI
        # traffic from the subprocess test server's ship-detect path.
        "ESI_SHIP_DETECT": "0",
        # BATCH_5 EDIT 6: no real ESI traffic from the subprocess test server's
        # corp-sharing opt-in affiliation check either.
        "CORP_OPTIN_AFFILIATION": "0",
    })

    # Never leave the app server writing to an undrained PIPE. The regression
    # suite generates enough request logging that the OS pipe buffer can fill,
    # which blocks the server process and makes later browser navigations time out.
    # A real file keeps diagnostics without introducing backpressure.
    log_path = work / "test-app.log"
    log_handle = log_path.open("w+", encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, "app.py"],
        cwd=work,
        env=env,
        stdout=log_handle,
        stderr=subprocess.STDOUT,
        text=True,
    )
    base_url = f"http://127.0.0.1:{port}"
    try:
        try:
            wait_for_server(base_url+"/health")
        except Exception as exc:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)
            log_handle.flush()
            log_handle.seek(0)
            output = log_handle.read()
            raise RuntimeError(f"{exc}\n--- app.py output ---\n{output}") from exc
        db = work / "ratting_tracker.db"
        now = "2026-09-05T12:00:00+00:00"
        raw,csrf=secrets.token_urlsafe(48),secrets.token_urlsafe(32)
        with sqlite3.connect(db) as c:
            c.execute("INSERT INTO users(id,created_at,primary_character_id) VALUES(1,?,90000001)",(int(time.time()),))
            c.execute("INSERT INTO account_sync_state(user_id) VALUES(1)")
            c.execute("INSERT INTO auth_sessions(token_hash,user_id,csrf_token,expires_at) VALUES(?,1,?,?)",(hashlib.sha256(raw.encode()).hexdigest(),csrf,int(time.time())+86400))
            c.execute(
                """INSERT INTO characters(user_id,
                    character_id,name,access_token,refresh_token,expires_at,connected_at,
                    cache_system_name,cache_ship_name,last_esi_sync
                ) VALUES(1,?,?,?,?,?,?,?,?,?)""",
                (90000001, "Playwright Pilot", "fake-token", "fake-refresh", 4102444800, now,
                 "W-16DY", "Praxis", now),
            )
            # DESIGN.TEST_ESI_SEED (plan-spec-eve-ratting-ship-corp-sharing.yaml):
            # lets the subprocess test server and browser-qa resolve these ship
            # names with zero network. IDs/groups ESI-verified 2026-12-18.
            far_future = "2099-01-01T00:00:00+00:00"
            c.execute("INSERT OR REPLACE INTO type_names(type_id,name) VALUES(47466,'Praxis')")
            c.execute("INSERT OR REPLACE INTO type_names(type_id,name) VALUES(17715,'Gila')")
            for key, payload in (
                ('public:/universe/types/47466/?{}', '{"type_id":47466,"name":"Praxis","group_id":27}'),
                ('public:/universe/types/17715/?{}', '{"type_id":17715,"name":"Gila","group_id":26}'),
                ('public:/universe/groups/27/?{}', '{"group_id":27,"category_id":6}'),
                ('public:/universe/groups/26/?{}', '{"group_id":26,"category_id":6}'),
            ):
                c.execute(
                    "INSERT INTO esi_cache(cache_key,payload_json,expires_at,updated_at) VALUES(?,?,?,?)",
                    (key, payload, far_future, now),
                )
        yield {"base_url": base_url, "work": work, "process": proc,"cookies":{"tracker_session":raw},"headers":{"X-CSRF-Token":csrf}}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3)
        log_handle.close()


@pytest.fixture(scope="session")
def browser():
    with sync_playwright() as p:
        executable = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE")
        if not executable:
            executable = shell_shutil.which("chromium") or shell_shutil.which("google-chrome") or shell_shutil.which("msedge")
        if not executable:
            for candidate in [
                "/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome",
                r"C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
                r"C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
            ]:
                if Path(candidate).exists():
                    executable = candidate
                    break
        kwargs = {"headless": True, "args": ["--no-proxy-server", "--proxy-bypass-list=<-loopback>"]}
        if executable:
            kwargs["executable_path"] = executable
        b = p.chromium.launch(**kwargs)
        yield b
        b.close()


@pytest.fixture()
def page(browser, test_app):
    context = browser.new_context()
    context.add_cookies([{"name":"tracker_session","value":test_app["cookies"]["tracker_session"],"url":test_app["base_url"]}])
    # Remote EVE images are visual-only for regression purposes and should not
    # make CI navigation depend on external image-service latency.
    context.route("https://images.evetech.net/**", lambda route: route.abort())
    page = context.new_page()
    page.set_default_timeout(5000)
    page.set_default_navigation_timeout(15000)
    page.goto(test_app["base_url"] + "/tracker", wait_until="domcontentloaded")
    yield page
    context.close()


@pytest.fixture(autouse=True)
def clean_runtime_data(test_app):
    db = test_app["work"] / "ratting_tracker.db"
    with sqlite3.connect(db) as c:
        c.execute("DELETE FROM ess_events")
        c.execute("DELETE FROM runs")
        c.execute("DELETE FROM sessions")
        # Tracker preferences are intentionally persistent in production, but
        # regression scenarios must start from a known account preference state.
        c.execute("UPDATE users SET favorite_sites_json=NULL,last_site=NULL,last_participants_json=NULL,site_variants_json=NULL")
        # BATCH_2 EDIT 6: ship-override/detect tests mutate the fixture
        # character's cached ship and remembered fits; restore the legacy-shaped
        # cache (tests/conftest.py seed comment above) so later tests in the
        # same session see the same starting state as a fresh fixture.
        c.execute("UPDATE characters SET remembered_fits_json=NULL,cache_ship_name='Praxis',cache_ship_type_id=NULL WHERE character_id=90000001")
        # BATCH_5 EDIT 6: corp-sharing toggle tests opt the fixture character in/out
        # and set a resolved corporation_id; restore the untouched starting state.
        c.execute("UPDATE characters SET share_corp_stats=0,share_corp_fits=0,share_corp_fits_version=0,corporation_id=NULL,last_esi_sync=? WHERE character_id=90000001",("2026-09-05T12:00:00+00:00",))
    yield

