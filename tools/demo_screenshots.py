#!/usr/bin/env python3
"""Regenerate docs/screenshots/*.webp from a throwaway server filled with fictional demo data.

    .venv/bin/python tools/demo_screenshots.py

Needs Playwright with Chromium (`pip install -r requirements-test.txt && playwright install chromium`).
Nothing here touches your real database: the app runs from a temp copy with its own SQLite file,
a made-up pilot and generated runs. The front end bundle (static/react/app.js) must be built first.
"""
import hashlib, json, random, secrets, shutil, socket, sqlite3, subprocess, sys, tempfile, time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "screenshots"
PILOT_ID, PILOT = 90000001, "Aria Voss"
SHIPS = [(17715, "Gila", "Gila - shield rep"), (47466, "Praxis", "Praxis - armor")]
SITES = [("Angel Haven", "Rock Haven · Pirate Gate", 46e6, 27), ("Angel Sanctum", "Ring", 71e6, 38),
         ("Angel Hub", "Default", 24e6, 19), ("Guristas Haven", "Rock Haven · Pirate Gate", 41e6, 25)]


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def seed(db, rnd):
    now = datetime.now(timezone.utc)
    far = "2099-01-01T00:00:00+00:00"
    raw, csrf = secrets.token_urlsafe(48), secrets.token_urlsafe(32)
    with sqlite3.connect(db) as c:
        c.execute("INSERT INTO users(id,created_at,primary_character_id) VALUES(1,?,?)", (int(time.time()), PILOT_ID))
        c.execute("INSERT INTO account_sync_state(user_id) VALUES(1)")
        c.execute("INSERT INTO auth_sessions(token_hash,user_id,csrf_token,expires_at) VALUES(?,1,?,?)",
                  (hashlib.sha256(raw.encode()).hexdigest(), csrf, int(time.time()) + 86400))
        c.execute("""INSERT INTO characters(user_id,character_id,name,access_token,refresh_token,expires_at,connected_at,
                     cache_system_name,cache_ship_name,last_esi_sync) VALUES(1,?,?,?,?,?,?,?,?,?)""",
                  (PILOT_ID, PILOT, "demo", "demo", 4102444800, now.isoformat(), "Demo-7K", "Gila", now.isoformat()))
        for tid, name, _ in SHIPS:
            c.execute("INSERT OR REPLACE INTO type_names(type_id,name) VALUES(?,?)", (tid, name))
            c.execute("INSERT INTO esi_cache(cache_key,payload_json,expires_at,updated_at) VALUES(?,?,?,?)",
                      (f"public:/universe/types/{tid}/?{{}}", json.dumps({"type_id": tid, "name": name, "group_id": 26}), far, now.isoformat()))
        c.execute("INSERT INTO esi_cache(cache_key,payload_json,expires_at,updated_at) VALUES(?,?,?,?)",
                  ("public:/universe/groups/26/?{}", '{"group_id":26,"category_id":6}', far, now.isoformat()))
        # 12 evenings, two sessions of 3-4 sites each on most of them
        for day in range(12, 0, -1):
            if rnd.random() < 0.2:
                continue
            t = (now - timedelta(days=day)).replace(hour=19, minute=rnd.randint(0, 40), second=0, microsecond=0)
            sid = c.execute("INSERT INTO sessions(user_id,started_at,ended_at,status,loot_value,salvage_value) VALUES(1,?,?,'complete',?,?)",
                            (t.isoformat(), (t + timedelta(hours=2)).isoformat(), rnd.randint(6, 16) * 1e6, rnd.randint(3, 9) * 1e6)).lastrowid
            for _ in range(rnd.randint(3, 5)):
                anomaly, variant, bounty, minutes = rnd.choice(SITES)
                tid, ship, fit = SHIPS[0] if rnd.random() < 0.7 else SHIPS[1]
                dur = timedelta(minutes=minutes * rnd.uniform(0.85, 1.25))
                end = t + dur
                ships = json.dumps([{"character_id": PILOT_ID, "character": PILOT, "ship_type_id": tid, "ship": ship,
                                     "ship_source": "manual", "fit_label": fit, "fit_eft": None}])
                c.execute("""INSERT INTO runs(user_id,anomaly,variant,started_at,ended_at,participants_json,notes,status,combined_bounty,
                             system_name,ships_json,paused_seconds,esi_synced_at,session_id) VALUES(1,?,?,?,?,?,'','complete',?,?,?,0,?,?)""",
                          (anomaly, variant, t.isoformat(), end.isoformat(), json.dumps([PILOT_ID]), bounty * rnd.uniform(0.8, 1.2),
                           "Demo-7K", ships, end.isoformat(), sid))
                t = end + timedelta(minutes=rnd.randint(1, 4))
    return raw, csrf


def main():
    rnd = random.Random(7)
    work = Path(tempfile.mkdtemp(prefix="ratting-demo-"))
    for name in ("app.py", "accounts.py", "VERSION", "static", "templates"):
        src = ROOT / name
        shutil.copytree(src, work / name) if src.is_dir() else shutil.copy2(src, work / name)
    port = free_port()
    env = {**__import__("os").environ, "TRACKER_HOST": "127.0.0.1", "TRACKER_PORT": str(port), "TRACKER_DB_PATH": str(work / "demo.db"),
           "DATABASE_URL": "", "EVE_CLIENT_ID": "demo", "EVE_CLIENT_SECRET": "", "EVE_CALLBACK_URL": f"http://127.0.0.1:{port}/callback",
           "ESI_AUTO_SYNC_INITIAL_DELAY_SECONDS": "3600", "ESI_SHIP_DETECT": "0", "CORP_OPTIN_AFFILIATION": "0"}
    proc = subprocess.Popen([sys.executable, "app.py"], cwd=work, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(80):
            try:
                if httpx.get(base + "/health", trust_env=False, timeout=1).status_code == 200:
                    break
            except Exception:
                time.sleep(0.15)
        raw, csrf = seed(work / "demo.db", rnd)
        OUT.mkdir(parents=True, exist_ok=True)
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1.5)
            ctx.add_cookies([{"name": "tracker_session", "value": raw, "url": base}])
            page = ctx.new_page()

            def shot(name, full=False):
                page.wait_for_timeout(700)
                tmp = work / f"{name}.png"
                page.screenshot(path=str(tmp), full_page=full)
                from PIL import Image
                Image.open(tmp).save(OUT / f"{name}.webp", "WEBP", quality=88)
                print("wrote", OUT / f"{name}.webp")

            page.goto(base + "/dashboard")
            expect(page.locator("body")).to_contain_text("Total ISK")
            shot("dashboard")
            page.goto(base + "/history")
            expect(page.locator("body")).to_contain_text("Angel")
            shot("history")
            page.goto(base + "/statistics")
            page.wait_for_timeout(500)
            shot("statistics", full=False)
            page.goto(base + "/tracker")
            expect(page.locator("#changeSite")).to_be_visible()
            if page.locator("#selectedSiteName").inner_text().strip() != "Angel Haven":
                page.click("#changeSite")
                page.locator(".site-picker-section:not(.favorites-section) .site-picker-card[data-picker-site='Angel Haven']").click()
                page.click("#useSelectedSite")
            page.locator('.variant-card[data-variant="Rock Haven · Pirate Gate"]').click()
            page.click("#startBtn")
            expect(page.locator("#completeBtn")).to_be_visible()
            page.locator(".wave-step[data-wave='3']").click()
            page.set_viewport_size({"width": 1440, "height": 1500})
            page.evaluate("window.scrollTo(0,0)")
            shot("tracker")
            browser.close()
    finally:
        proc.terminate()
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
