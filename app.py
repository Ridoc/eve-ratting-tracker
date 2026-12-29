
import math
import os,time,json,csv,io,statistics,base64,sqlite3,secrets,asyncio,re,hashlib,threading,unicodedata
from collections import deque
from datetime import datetime,timezone,timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlencode

import httpx
import psycopg
from psycopg.rows import dict_row
from dotenv import load_dotenv
from fastapi import FastAPI,Request,Form,HTTPException
from accounts import Accounts,account_context,user_id,migrate
from fastapi.responses import HTMLResponse,RedirectResponse,JSONResponse,Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

BASE_DIR=Path(__file__).resolve().parent
APP_VERSION="11.0.0"
load_dotenv(BASE_DIR/".env")
CLIENT_ID=os.getenv("EVE_CLIENT_ID","").strip()
CLIENT_SECRET=os.getenv("EVE_CLIENT_SECRET","").strip()
_render_host=os.getenv("RENDER_EXTERNAL_HOSTNAME","").strip()
CALLBACK_URL=os.getenv("EVE_CALLBACK_URL",f"https://{_render_host}/callback" if _render_host else "http://localhost:8000/callback").strip()
HOST=os.getenv("TRACKER_HOST","127.0.0.1"); PORT=int(os.getenv("TRACKER_PORT","8000"))
AUTO_SYNC_INTERVAL_SECONDS=max(60,int(os.getenv("ESI_AUTO_SYNC_SECONDS","1800")))
AUTO_SYNC_INITIAL_DELAY_SECONDS=max(1,int(os.getenv("ESI_AUTO_SYNC_INITIAL_DELAY_SECONDS","10")))
ESI_SHIP_DETECT=os.getenv("ESI_SHIP_DETECT","1")!="0"
CORP_SHARING_ENABLED=os.getenv("CORP_SHARING_ENABLED","1")!="0"
FIT_CONSENT_VERSION=2
SITE_TIME_DAYS=90
ESTIMATE_MIN_RUNS=3
SITE_TIME_VARIANT_MAX=120
CORP_OPTIN_AFFILIATION=os.getenv("CORP_OPTIN_AFFILIATION","1")!="0"

SCOPES=["esi-skills.read_skills.v1","esi-skills.read_skillqueue.v1","esi-wallet.read_character_wallet.v1","esi-location.read_location.v1","esi-location.read_ship_type.v1"]
SSO_AUTHORIZE="https://login.eveonline.com/v2/oauth/authorize/"
SSO_TOKEN="https://login.eveonline.com/v2/oauth/token"
ESI="https://esi.evetech.net"; COMPAT_DATE="2025-09-16"

ANOMALIES=[
"Angel Burrow",
"Angel Hideaway","Angel Hidden Hideaway","Angel Forsaken Hideaway","Angel Forlorn Hideaway",
"Angel Refuge",
"Angel Den","Angel Hidden Den","Angel Forsaken Den","Angel Forlorn Den",
"Angel Yard",
"Angel Rally Point","Angel Hidden Rally Point","Angel Forsaken Rally Point","Angel Forlorn Rally Point",
"Angel Port",
"Angel Hub","Angel Hidden Hub","Angel Forsaken Hub","Angel Forlorn Hub",
"Angel Haven","Angel Sanctum",
"Blood Haven","Blood Sanctum",
"Guristas Haven","Guristas Sanctum",
"Sansha Haven","Sansha Sanctum","Sansha Forsaken Sanctum",
"Serpentis Haven","Serpentis Sanctum","Serpentis Forsaken Sanctum"
]
ESCALATIONS={
# Lower Angel sites: wiki-confirmed 2026-12-27 (moved here from the retired beta_features.js). "(n/10)" suffixes are kept so stored run names stay stable; Burrow and the Den variants have no wiki escalation info and stay empty.
"Angel Hideaway":["Angel Repurposed Outpost (3/10)"],
"Angel Forsaken Hideaway":["Angel Repurposed Outpost (3/10)"],
"Angel Refuge":["Angel's Red Light District (5/10)"],
"Angel Den":["Angel's Red Light District (5/10)"],
"Angel Yard":["Angel's Red Light District (5/10)"],
"Angel Rally Point":["Angel Mineral Acquisition Outpost (6/10)"],
"Angel Hidden Rally Point":["Angel Mineral Acquisition Outpost (6/10)"],
"Angel Forsaken Rally Point":["Cartel Prisoner Retention","Angel Capital Staging"],
"Angel Forlorn Rally Point":["Cartel Prisoner Retention"],
"Angel Port":["Angel Military Operations Complex (7/10)"],
"Angel Hub":["Cartel Prisoner Retention","Angel Capital Staging","Angel Shielded Starbase"],
"Angel Hidden Hub":["Angel Domination Fleet Staging Point"],
"Angel Forsaken Hub":["Angel Domination Fleet Staging Point","Angel Capital Staging","Angel Occupied Mine"],
"Angel Forlorn Hub":["Angel Domination Fleet Staging Point","Angel Shielded Starbase","Angel Occupied Mine"],
"Angel Haven":["Angel Cartel Naval Shipyard","Angel Capital Staging","Angel Shielded Starbase","Angel Occupied Mine"],
"Angel Sanctum":["Angel Shielded Starbase","Angel Capital Staging","Angel Naval Shipyard","Angel Occupied Mine"],
"Blood Haven":["Blood Raider Naval Shipyard"],
"Blood Sanctum":["Blood Raider Naval Shipyard"],
"Guristas Haven":["The Maze"],
"Guristas Sanctum":["The Maze"],
"Serpentis Haven":["Serpentis Fleet Shipyard"],
"Serpentis Sanctum":["Serpentis Fleet Shipyard"],
"Serpentis Forsaken Sanctum":["Serpentis Fleet Shipyard"]}

app=FastAPI(title="EVE Ratting Tracker",version=APP_VERSION)
app.mount("/static",StaticFiles(directory=BASE_DIR/"static"),name="static")
templates=Jinja2Templates(directory=BASE_DIR/"templates")

_HD_BACKGROUND_BYTES=None
def load_hd_background():
    global _HD_BACKGROUND_BYTES
    if _HD_BACKGROUND_BYTES is None:
        encoded="".join(
            (BASE_DIR/"static"/f"hd_bg_compact_{i:02d}.txt").read_text(encoding="utf-8").strip()
            for i in range(1,7)
        )
        encoded="".join(encoded.split())
        encoded += "=" * (-len(encoded) % 4)
        raw=base64.b64decode(encoded,validate=True)
        if not (raw.startswith(b"RIFF") and raw[8:12]==b"WEBP"):
            raise ValueError("Invalid HD background image header.")
        declared=int.from_bytes(raw[4:8],"little")+8
        if declared!=len(raw):
            raise ValueError(f"Incomplete HD background image: expected {declared} bytes, got {len(raw)}.")
        _HD_BACKGROUND_BYTES=raw
    return _HD_BACKGROUND_BYTES

@app.get("/art/eve-bg.webp")
async def eve_hd_background():
    return Response(
        content=load_hd_background(),
        media_type="image/webp",
        headers={"Cache-Control":"public, max-age=31536000, immutable"}
    )
DB=Path(os.getenv("TRACKER_DB_PATH",str(BASE_DIR/"ratting_tracker.db")))
DB.parent.mkdir(parents=True,exist_ok=True)
DB_PROCESS_LOCK=threading.RLock()
DATABASE_URL=os.getenv("DATABASE_URL","").strip()
USE_POSTGRES=bool(DATABASE_URL)


class CompatCursor:
    def __init__(self,cur,lastrowid=None): self.cur=cur; self.lastrowid=lastrowid
    def fetchone(self): return self.cur.fetchone()
    def fetchall(self): return self.cur.fetchall()
    def __iter__(self): return iter(self.cur)

class PostgresConn:
    def __init__(self,conn): self.conn=conn
    def execute(self,sql,params=()):
        q=sql.replace("?","%s")
        cur=self.conn.cursor();cur.execute(q,params);return CompatCursor(cur)
    def __enter__(self): self.conn.__enter__(); return self
    def __exit__(self,*args): return self.conn.__exit__(*args)

class LockedDB:
    def __enter__(self):
        DB_PROCESS_LOCK.acquire()
        try:
            if USE_POSTGRES:
                self.raw=psycopg.connect(DATABASE_URL,row_factory=dict_row,connect_timeout=10)
                self.conn=PostgresConn(self.raw)
            else:
                self.raw=sqlite3.connect(DB,timeout=30);self.raw.row_factory=sqlite3.Row
                self.raw.execute("PRAGMA busy_timeout=5000")
                self.raw.execute("PRAGMA foreign_keys=ON")
                self.raw.execute("BEGIN IMMEDIATE")
                self.conn=self.raw
            self.conn.__enter__();return self.conn
        except Exception:
            DB_PROCESS_LOCK.release();raise
    def __exit__(self,exc_type,exc,tb):
        try:return self.conn.__exit__(exc_type,exc,tb)
        finally:self.raw.close();DB_PROCESS_LOCK.release()

def db(): return LockedDB()
def col_exists(c,t,col):
    if USE_POSTGRES:return bool(c.execute("SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name=? AND column_name=?",(t,col)).fetchone())
    return any(r["name"]==col for r in c.execute(f"PRAGMA table_info({t})"))
def ensure_col(c,t,d):
    if not col_exists(c,t,d.split()[0]):c.execute(f"ALTER TABLE {t} ADD COLUMN {d}")
def ensure_character_entry_keys(c):
    """ESI journal IDs are scoped to a character, not globally unique."""
    tables={
        "wallet_entries": (
            "CREATE TABLE wallet_entries_new("
            "entry_id INTEGER NOT NULL,character_id INTEGER NOT NULL,date TEXT NOT NULL,"
            "amount REAL NOT NULL,balance REAL,ref_type TEXT,description TEXT,raw_json TEXT NOT NULL,"
            "PRIMARY KEY(character_id,entry_id))",
            "INSERT OR IGNORE INTO wallet_entries_new(entry_id,character_id,date,amount,balance,ref_type,description,raw_json) "
            "SELECT entry_id,character_id,date,amount,balance,ref_type,description,raw_json FROM wallet_entries"
        ),
        "ess_events": (
            "CREATE TABLE ess_events_new("
            "entry_id INTEGER NOT NULL,character_id INTEGER NOT NULL,date TEXT NOT NULL,amount REAL NOT NULL,"
            "session_id INTEGER,match_status TEXT NOT NULL DEFAULT 'unassigned',"
            "PRIMARY KEY(character_id,entry_id))",
            "INSERT OR IGNORE INTO ess_events_new(entry_id,character_id,date,amount,session_id,match_status) "
            "SELECT entry_id,character_id,date,amount,session_id,match_status FROM ess_events"
        ),
    }
    if USE_POSTGRES:
        for table in tables:
            rows=c.execute("""SELECT tc.constraint_name,kcu.column_name,kcu.ordinal_position
                              FROM information_schema.table_constraints tc
                              JOIN information_schema.key_column_usage kcu
                                ON tc.constraint_name=kcu.constraint_name
                               AND tc.table_schema=kcu.table_schema
                              WHERE tc.table_schema='public' AND tc.table_name=? AND tc.constraint_type='PRIMARY KEY'
                              ORDER BY kcu.ordinal_position""",(table,)).fetchall()
            cols=[r["column_name"] for r in rows]
            if cols==["character_id","entry_id"]:
                continue
            if rows:
                constraint=rows[0]["constraint_name"].replace('"','""')
                c.execute(f'ALTER TABLE {table} DROP CONSTRAINT "{constraint}"')
            c.execute(f"ALTER TABLE {table} ADD PRIMARY KEY(character_id,entry_id)")
        return

    for table,(create_sql,copy_sql) in tables.items():
        info=c.execute(f"PRAGMA table_info({table})").fetchall()
        pkcols=[r["name"] for r in sorted((r for r in info if int(r["pk"] or 0)>0),key=lambda r:int(r["pk"]))]
        if pkcols==["character_id","entry_id"]:
            continue
        c.execute(f"DROP TABLE IF EXISTS {table}_new")
        c.execute(create_sql)
        c.execute(copy_sql)
        c.execute(f"DROP TABLE {table}")
        c.execute(f"ALTER TABLE {table}_new RENAME TO {table}")

def init_db():
    with db() as c:
        stmts=[
            "CREATE TABLE IF NOT EXISTS characters(character_id BIGINT PRIMARY KEY,name TEXT NOT NULL,access_token TEXT NOT NULL,refresh_token TEXT NOT NULL,expires_at BIGINT NOT NULL,connected_at TEXT NOT NULL)",
            "CREATE TABLE IF NOT EXISTS oauth_states(state TEXT PRIMARY KEY,created_at BIGINT NOT NULL)",
            "CREATE TABLE IF NOT EXISTS skill_snapshots(id BIGSERIAL PRIMARY KEY,character_id BIGINT NOT NULL,captured_at TEXT NOT NULL,total_sp BIGINT NOT NULL,skills_json TEXT NOT NULL,queue_json TEXT NOT NULL)",
            "CREATE TABLE IF NOT EXISTS wallet_entries(entry_id BIGINT PRIMARY KEY,character_id BIGINT NOT NULL,date TEXT NOT NULL,amount DOUBLE PRECISION NOT NULL,balance DOUBLE PRECISION,ref_type TEXT,description TEXT,raw_json TEXT NOT NULL)",
            "CREATE TABLE IF NOT EXISTS runs(id BIGSERIAL PRIMARY KEY,anomaly TEXT NOT NULL,started_at TEXT NOT NULL,ended_at TEXT,participants_json TEXT NOT NULL,notes TEXT,status TEXT NOT NULL DEFAULT 'active',combined_bounty DOUBLE PRECISION DEFAULT 0,system_name TEXT,ships_json TEXT)",
            "CREATE TABLE IF NOT EXISTS type_names(type_id BIGINT PRIMARY KEY,name TEXT NOT NULL)",
            "CREATE TABLE IF NOT EXISTS sessions(id BIGSERIAL PRIMARY KEY,started_at TEXT NOT NULL,ended_at TEXT,status TEXT NOT NULL DEFAULT 'active',loot_value DOUBLE PRECISION DEFAULT 0,salvage_value DOUBLE PRECISION DEFAULT 0,notes TEXT)",
            "CREATE TABLE IF NOT EXISTS ess_events(entry_id BIGINT PRIMARY KEY,character_id BIGINT NOT NULL,date TEXT NOT NULL,amount DOUBLE PRECISION NOT NULL,session_id BIGINT,match_status TEXT NOT NULL DEFAULT 'unassigned')",
            "CREATE TABLE IF NOT EXISTS esi_cache(cache_key TEXT PRIMARY KEY,payload_json TEXT NOT NULL,expires_at TEXT,updated_at TEXT NOT NULL)",
            "CREATE TABLE IF NOT EXISTS esi_sync_state(id INTEGER PRIMARY KEY,last_attempt TEXT,last_success TEXT,last_error TEXT,next_check TEXT)"
        ]
        if not USE_POSTGRES:
            stmts=[x.replace("BIGSERIAL PRIMARY KEY","INTEGER PRIMARY KEY AUTOINCREMENT").replace("BIGINT","INTEGER").replace("DOUBLE PRECISION","REAL") for x in stmts]
        for q in stmts:c.execute(q)
        ensure_character_entry_keys(c)
        if USE_POSTGRES:c.execute("INSERT INTO esi_sync_state(id) VALUES(1) ON CONFLICT(id) DO NOTHING")
        else:
            c.execute("INSERT OR IGNORE INTO esi_sync_state(id) VALUES(1)")
        ensure_col(c,"oauth_states","code_verifier TEXT")
        for d in ["variant TEXT","session_id BIGINT","escalation_name TEXT","escalation_status TEXT","escalation_sale_value DOUBLE PRECISION DEFAULT 0","loot_value DOUBLE PRECISION DEFAULT 0","salvage_value DOUBLE PRECISION DEFAULT 0","rare_spawn_type TEXT","rare_spawn_name TEXT","rare_spawn_value DOUBLE PRECISION DEFAULT 0","paused_at TEXT","paused_seconds DOUBLE PRECISION DEFAULT 0","esi_synced_at TEXT"]:
            ensure_col(c,"runs",d if USE_POSTGRES else d.replace("BIGINT","INTEGER").replace("DOUBLE PRECISION","REAL"))
        for d in ["cache_system_name TEXT","cache_ship_name TEXT","cache_region_name TEXT","last_esi_sync TEXT","character_role TEXT DEFAULT 'alt'","connected INTEGER DEFAULT 1"]:
            ensure_col(c,"characters",d)
        ensure_col(c,"runs","bounty_split_json TEXT")
        for d in ["cache_ship_type_id BIGINT","remembered_fits_json TEXT"]:
            ensure_col(c,"characters",d if USE_POSTGRES else d.replace("BIGINT","INTEGER"))
        ensure_col(c,"characters","share_corp_stats INTEGER DEFAULT 0")
        ensure_col(c,"characters","share_corp_fits INTEGER DEFAULT 0")
        ensure_col(c,"characters","share_corp_changed_at TEXT")
        for d in ["corporation_id BIGINT"]:
            ensure_col(c,"characters",d if USE_POSTGRES else d.replace("BIGINT","INTEGER"))
        ensure_col(c,"characters","corporation_checked_at TEXT")
        ensure_col(c,"characters","share_corp_fits_version INTEGER DEFAULT 0")
        migrate(c,USE_POSTGRES,ensure_col)
init_db()

accounts=Accounts(db,CLIENT_ID,CLIENT_SECRET,CALLBACK_URL,SCOPES)
app.middleware("http")(accounts.middleware)

@app.post("/logout")
async def logout(request:Request):
    return await accounts.logout(request)

@app.get("/api/account")
async def account_info(request:Request):
    return accounts.bootstrap(request)

@app.get("/health")
async def health(): return {"ok":True,"version":APP_VERSION}

def utcnow(): return datetime.now(timezone.utc)
def iso(d=None): return (d or utcnow()).isoformat()
def parse_iso(s): return datetime.fromisoformat(s.replace("Z","+00:00"))
def money(v): return float(v or 0)

def jwt_payload(t):
    try:
        p=t.split(".")[1]; p+="="*(-len(p)%4)
        return json.loads(base64.urlsafe_b64decode(p.encode()).decode())
    except: return {}
def charid(t):
    s=jwt_payload(t).get("sub","")
    return int(s.rsplit(":",1)[-1]) if s.startswith("CHARACTER:EVE:") else None

def esi_cache_expiry(headers):
    cc=headers.get("cache-control","")
    m=re.search(r"(?:^|,)\s*max-age=(\d+)",cc,re.I)
    if m:return utcnow()+timedelta(seconds=max(0,int(m.group(1))))
    ex=headers.get("expires")
    if ex:
        try:
            d=parsedate_to_datetime(ex)
            return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
        except:pass
    return utcnow()

async def esi_get(path,token=None,params=None):
    cache_key=(f"user:{user_id()}:" if token else "public:")+path+"?"+json.dumps(params or {},sort_keys=True,separators=(",",":"))
    with db() as c:
        cached=c.execute("SELECT payload_json,expires_at FROM esi_cache WHERE cache_key=?",(cache_key,)).fetchone()
    if cached and cached["expires_at"]:
        try:
            if parse_iso(cached["expires_at"])>utcnow():
                return json.loads(cached["payload_json"])
        except:pass
    h={"Accept":"application/json","User-Agent":"Rafael-EVE-Ratting-Tracker/8.0","X-Compatibility-Date":COMPAT_DATE}
    if token:h["Authorization"]=f"Bearer {token}"
    async with httpx.AsyncClient(timeout=30) as cl:
        r=await cl.get(ESI+path,headers=h,params=params)
        r.raise_for_status()
        payload=r.json()
    expires=esi_cache_expiry(r.headers)
    with db() as c:
        c.execute("""INSERT INTO esi_cache(cache_key,payload_json,expires_at,updated_at) VALUES(?,?,?,?)
                     ON CONFLICT(cache_key) DO UPDATE SET payload_json=excluded.payload_json,expires_at=excluded.expires_at,updated_at=excluded.updated_at""",
                  (cache_key,json.dumps(payload),iso(expires),iso()))
    return payload

async def row_char(cid):
    with db() as c:return c.execute(f"SELECT * FROM characters WHERE characters.user_id={user_id()} AND character_id=?",(cid,)).fetchone()
async def refresh(row):
    if row["expires_at"]>int(time.time())+60:return row["access_token"]
    data={"grant_type":"refresh_token","refresh_token":row["refresh_token"]}
    auth=None
    if CLIENT_SECRET:auth=(CLIENT_ID,CLIENT_SECRET)
    else:data["client_id"]=CLIENT_ID
    async with httpx.AsyncClient(timeout=30) as cl:
        r=await cl.post(SSO_TOKEN,auth=auth,data=data)
        r.raise_for_status(); t=r.json()
    claims=await accounts.validate_token(t["access_token"])
    if claims["sub"]!=f"CHARACTER:EVE:{row['character_id']}" or claims["owner"]!=row["owner_hash"]:
        with db() as c:
            c.execute(f"UPDATE characters SET share_corp_stats=0,share_corp_fits=0,share_corp_fits_version=0 WHERE characters.user_id={user_id()} AND character_id=?",(row["character_id"],))
        raise ValueError("Character ownership changed")
    a=t["access_token"]; rr=t.get("refresh_token",row["refresh_token"]); ex=int(time.time())+int(t.get("expires_in",1200))
    with db() as c:c.execute(f"UPDATE characters SET access_token=?,refresh_token=?,expires_at=? WHERE characters.user_id={user_id()} AND character_id=?",(a,rr,ex,row["character_id"]))
    return a
async def type_name(tid):
    if not tid:return None
    with db() as c:r=c.execute("SELECT name FROM type_names WHERE type_id=?",(tid,)).fetchone()
    if r:return r["name"]
    try:
        n=(await esi_get(f"/universe/types/{tid}/")).get("name",str(tid))
        with db() as c:
            if USE_POSTGRES:c.execute("INSERT INTO type_names(type_id,name) VALUES(?,?) ON CONFLICT(type_id) DO UPDATE SET name=EXCLUDED.name",(tid,n))
            else:c.execute("INSERT OR REPLACE INTO type_names VALUES(?,?)",(tid,n))
        return n
    except:return str(tid)
async def sys_name(sid):
    try:return (await esi_get(f"/universe/systems/{sid}/")).get("name",str(sid))
    except:return str(sid) if sid else None

async def resolve_type_names(type_ids):
    ids=sorted({int(x) for x in type_ids if x})
    if not ids:return {}
    out={}
    with db() as c:
        rows=c.execute(f"SELECT type_id,name FROM type_names WHERE type_id IN ({','.join('?'*len(ids))})",ids).fetchall()
        out.update({int(r["type_id"]):r["name"] for r in rows})
    missing=[x for x in ids if x not in out]
    if missing:
        try:
            h={"Accept":"application/json","Content-Type":"application/json","User-Agent":"Rafael-EVE-Ratting-Tracker/8.3","X-Compatibility-Date":COMPAT_DATE}
            async with httpx.AsyncClient(timeout=15) as cl:
                r=await cl.post(ESI+"/universe/names/",headers=h,json=missing)
                r.raise_for_status()
                data=r.json()
            with db() as c:
                for item in data:
                    tid=int(item.get("id",0));name=item.get("name")
                    if tid and name:
                        out[tid]=name
                        c.execute("INSERT INTO type_names(type_id,name) VALUES(?,?) ON CONFLICT(type_id) DO UPDATE SET name=EXCLUDED.name",(tid,name)) if USE_POSTGRES else c.execute("INSERT OR REPLACE INTO type_names(type_id,name) VALUES(?,?)",(tid,name))
        except Exception:
            pass
    for tid in ids:out.setdefault(tid,str(tid))
    return out


class ShipNameError(Exception):
    def __init__(self,status,message):
        super().__init__(message)
        self.status=status
        self.message=message

_CONTROL_CHAR_RE=re.compile(r"[\x00-\x1f\x7f]")
# Cc/Cf/Zl/Zp also catch C1 controls, bidi overrides and zero-width/line-separator
# characters that _CONTROL_CHAR_RE misses, so a stored fit_label (shown to other
# corp members from BATCH_4 on) or ship_name can't carry hidden/spoofing glyphs.
_UNWANTED_UNICODE_CATEGORIES={"Cc","Cf","Zl","Zp"}
def _has_unwanted_chars(s):
    return any(unicodedata.category(ch) in _UNWANTED_UNICODE_CATEGORIES for ch in s)
def _strip_unwanted_chars(s):
    return "".join(ch for ch in s if unicodedata.category(ch) not in _UNWANTED_UNICODE_CATEGORIES)
_SHIP_NEG_CACHE={}
_SHIP_LOOKUP_BUDGET={}
_ESI_BACKOFF_UNTIL=None
_AFFILIATION_MEMO={}

def esi_backoff_active():
    return _ESI_BACKOFF_UNTIL is not None and utcnow()<_ESI_BACKOFF_UNTIL

def esi_backoff_start():
    global _ESI_BACKOFF_UNTIL
    _ESI_BACKOFF_UNTIL=utcnow()+timedelta(seconds=60)

def _esi_cache_peek(path):
    cache_key="public:"+path+"?"+json.dumps({},sort_keys=True,separators=(",",":"))
    with db() as c:
        row=c.execute("SELECT payload_json,expires_at FROM esi_cache WHERE cache_key=?",(cache_key,)).fetchone()
    if row and row["expires_at"]:
        try:
            if parse_iso(row["expires_at"])>utcnow():
                return json.loads(row["payload_json"])
        except Exception:pass
    return None

def _ship_negative_cache_get(key):
    exp=_SHIP_NEG_CACHE.get(key)
    return bool(exp and exp>utcnow())

def _ship_negative_cache_set(key):
    if key not in _SHIP_NEG_CACHE and len(_SHIP_NEG_CACHE)>=1000:
        _SHIP_NEG_CACHE.pop(next(iter(_SHIP_NEG_CACHE)))
    _SHIP_NEG_CACHE[key]=utcnow()+timedelta(hours=1)

def _affiliation_memo_set(cid,corp,now):
    if cid not in _AFFILIATION_MEMO and len(_AFFILIATION_MEMO)>=1000:
        _AFFILIATION_MEMO.pop(next(iter(_AFFILIATION_MEMO)))
    _AFFILIATION_MEMO[cid]=(corp,now+timedelta(seconds=60))

def _ship_budget_check_and_consume(uid):
    dq=_SHIP_LOOKUP_BUDGET.setdefault(uid,deque())
    now=utcnow()
    while dq and (now-dq[0]).total_seconds()>60:
        dq.popleft()
    if len(dq)>=10:
        return False
    dq.append(now)
    return True

async def resolve_ship_name(name):
    """SHIP_NAME_RESOLVE S1-S5. Returns (type_id, canonical_name) or raises ShipNameError."""
    stripped=name.strip()
    if len(stripped)>100 or _CONTROL_CHAR_RE.search(stripped) or _has_unwanted_chars(stripped):
        raise ShipNameError(400,"Invalid ship name.")
    key=stripped.casefold()
    if _ship_negative_cache_get(key):
        raise ShipNameError(400,"Unknown ship name.")

    with db() as c:
        row=c.execute("SELECT type_id,name FROM type_names WHERE LOWER(name)=LOWER(?)",(stripped,)).fetchone()
    candidate_id=row["type_id"] if row else None
    candidate_name=row["name"] if row else None

    needs_network=candidate_id is None
    if candidate_id is not None:
        type_payload=_esi_cache_peek(f"/universe/types/{candidate_id}/")
        if type_payload is None:
            needs_network=True
        else:
            gid=type_payload.get("group_id")
            if gid is not None and _esi_cache_peek(f"/universe/groups/{gid}/") is None:
                needs_network=True

    if needs_network:
        if esi_backoff_active():
            raise ShipNameError(503,"ship lookup unavailable")
        if not _ship_budget_check_and_consume(user_id()):
            raise ShipNameError(429,"too many ship lookups, try again shortly")

    try:
        if candidate_id is None:
            h={"Accept":"application/json","Content-Type":"application/json","User-Agent":"Rafael-EVE-Ratting-Tracker/8.3","X-Compatibility-Date":COMPAT_DATE}
            async with httpx.AsyncClient(timeout=15) as cl:
                r=await cl.post(ESI+"/universe/ids",headers=h,json=[stripped])
                r.raise_for_status()
                data=r.json()
            hits=(data or {}).get("inventory_types") or []
            if len(hits)!=1:
                _ship_negative_cache_set(key)
                raise ShipNameError(400,"Unknown ship name.")
            candidate_id=int(hits[0]["id"]);candidate_name=hits[0].get("name",stripped)
            with db() as c:
                if USE_POSTGRES:c.execute("INSERT INTO type_names(type_id,name) VALUES(?,?) ON CONFLICT(type_id) DO UPDATE SET name=EXCLUDED.name",(candidate_id,candidate_name))
                else:c.execute("INSERT OR REPLACE INTO type_names(type_id,name) VALUES(?,?)",(candidate_id,candidate_name))

        type_payload=await esi_get(f"/universe/types/{candidate_id}/")
        gid=type_payload.get("group_id")
        group_payload=await esi_get(f"/universe/groups/{gid}/") if gid is not None else {}
        if group_payload.get("category_id")!=6:
            _ship_negative_cache_set(key)
            raise ShipNameError(400,"Not a ship.")
    except ShipNameError:
        raise
    except httpx.HTTPStatusError as e:
        code=e.response.status_code if e.response is not None else 0
        if code in (420,429) or code>=500:
            esi_backoff_start()
            raise ShipNameError(503,"ship lookup unavailable")
        # Any other 4xx (400/401/403/404/408/410/413/422...) is "ESI rejected
        # this input", not an ESI outage, so it must never arm the shared backoff.
        _ship_negative_cache_set(key)
        raise ShipNameError(400,"Unknown ship name.")
    except httpx.TransportError:
        esi_backoff_start()
        raise ShipNameError(503,"ship lookup unavailable")
    except Exception:
        # A malformed/unexpected ESI response body (JSON/KeyError/ValueError) or a
        # local DB error is not evidence ESI itself is down, so don't arm the backoff.
        raise ShipNameError(502,"ship lookup failed")

    return candidate_id,candidate_name


async def fetch_affiliations(ids):
    """AFFILIATION_RULES: POST /characters/affiliation for ids not already
    memoized (60s, cross-request) in _AFFILIATION_MEMO. Raises on any failure
    (timeout, 5xx, 4xx) so callers fail closed; only a TransportError or a
    420/429/5xx status arms the shared ESI_PUBLIC_BACKOFF (mirrors
    resolve_ship_name's error handling) -- an ordinary 4xx is "ESI rejected
    this input", not an outage. Returns {character_id: corporation_id} only
    for ids ESI actually returned with a corporation_id present; an omitted
    id, or one returned without a corporation_id, is absent from the result."""
    ids=sorted({int(x) for x in ids if x})
    if not ids:return {}
    now=utcnow()
    out={}
    pending=[]
    for cid in ids:
        memo=_AFFILIATION_MEMO.get(cid)
        if memo and memo[1]>now:
            if memo[0] is not None:out[cid]=memo[0]
        else:
            pending.append(cid)
    if not pending:return out
    if esi_backoff_active():
        raise RuntimeError("ESI backoff active")
    h={"Accept":"application/json","Content-Type":"application/json","User-Agent":"Rafael-EVE-Ratting-Tracker/8.3","X-Compatibility-Date":COMPAT_DATE}
    try:
        for i in range(0,len(pending),1000):
            chunk=pending[i:i+1000]
            async with httpx.AsyncClient(timeout=10) as cl:
                r=await cl.post(ESI+"/characters/affiliation",headers=h,json=chunk)
                r.raise_for_status()
                data=r.json()
            chunk_set=set(chunk)
            seen=set()
            for item in (data or []):
                if item.get("character_id") is None:continue
                item_cid=int(item["character_id"])
                if item_cid not in chunk_set:continue
                seen.add(item_cid)
                corp=item.get("corporation_id")
                corp=int(corp) if corp is not None else None
                if corp is not None:out[item_cid]=corp
                _affiliation_memo_set(item_cid,corp,now)
            for cid in chunk:
                if cid not in seen:
                    _affiliation_memo_set(cid,None,now)
    except httpx.HTTPStatusError as e:
        code=e.response.status_code if e.response is not None else 0
        if code in (420,429) or code>=500:
            esi_backoff_start()
        raise
    except httpx.TransportError:
        esi_backoff_start()
        raise
    return out

def is_player_corp(corp_id):
    return corp_id is not None and not (1_000_000<=int(corp_id)<=1_999_999)


def match_open_ess(c):
    """DESIGN.EVENING.ess_match: batch-matches every open (session_id IS NULL)
    ESS payment of the account to an evening's newest session, within one
    SAVEPOINT so a mid-call error leaves every payment of this call untouched."""
    uid=user_id()
    c.execute("SAVEPOINT ess_match")
    try:
        open_rows=c.execute(f"SELECT * FROM ess_events WHERE ess_events.user_id={uid} AND session_id IS NULL").fetchall()
        if not open_rows:
            c.execute("RELEASE SAVEPOINT ess_match");return
        all_sessions=c.execute(f"SELECT * FROM sessions WHERE sessions.user_id={uid}").fetchall()
        runs=c.execute(f"SELECT * FROM runs WHERE runs.user_id={uid} AND status='complete' AND ended_at IS NOT NULL").fetchall()
        runs_by_session={}
        for r in runs:runs_by_session.setdefault(r["session_id"],[]).append(r)
        closed=[s for s in all_sessions if s["status"]=="complete" and s["ended_at"]]
        point_sessions=[s for s in closed if runs_by_session.get(s["id"])]
        sess_by_id={s["id"]:s for s in point_sessions}
        parsed={}
        for s in point_sessions:
            try:parsed[s["id"]]=(parse_iso(s["started_at"]),parse_iso(s["ended_at"]))
            except Exception:pass
        evening_of,groups=_evening_groups(point_sessions)
        active_starts=[]
        for s in all_sessions:
            if s["status"]=="active" and s["started_at"]:
                try:active_starts.append(parse_iso(s["started_at"]))
                except Exception:pass
        for row in open_rows:
            try:pdate=parse_iso(row["date"])
            except Exception:continue
            if any(a<=pdate for a in active_starts):continue
            candidates=[i for i,g in enumerate(groups) if g["start"]<=pdate<=g["end"]+timedelta(seconds=14400)]
            if len(candidates)!=1:continue
            members=[sid for sid in groups[candidates[0]]["members"] if sid in parsed]
            ended_by_then=[sid for sid in members if parsed[sid][1]<=pdate]
            pool=ended_by_then or [sid for sid in members if parsed[sid][0]<=pdate]
            if not pool:continue
            sid=max(pool,key=lambda i:(parsed[i][1],i))
            c.execute(f"UPDATE ess_events SET session_id=?,match_status='evening' WHERE ess_events.user_id={uid} AND character_id=? AND entry_id=? AND session_id IS NULL",(sid,row["character_id"],row["entry_id"]))
    except Exception as exc:
        try:c.execute("ROLLBACK TO SAVEPOINT ess_match")
        except Exception:pass
        print(f"match_open_ess: {type(exc).__name__}",flush=True)
    else:
        c.execute("RELEASE SAVEPOINT ess_match")

async def sync_character(cid):
    row=await row_char(cid)
    if not row:raise HTTPException(404,"Character not found")
    tok=await refresh(row)
    skills=await esi_get(f"/characters/{cid}/skills/",tok)
    queue=await esi_get(f"/characters/{cid}/skillqueue/",tok)
    journal=await esi_get(f"/characters/{cid}/wallet/journal/",tok)
    cache_system=None; cache_region=None; cache_ship=None; cache_ship_type_id=None; cache_security=None; affiliation=None; location_updated=None
    try:
        loc=await esi_get(f"/characters/{cid}/location/",tok)
        system=await esi_get(f"/universe/systems/{int(loc['solar_system_id'])}/")
        cache_system=system.get("name")
        cache_security=system.get("security_status")
        location_updated=iso()
        try:  # region drives the site picker's faction preselect; a failure here must not lose the system/security cache
            const=await esi_get(f"/universe/constellations/{int(system['constellation_id'])}/")
            cache_region=(await esi_get(f"/universe/regions/{int(const['region_id'])}/")).get("name")
        except Exception:pass
    except:pass
    try:
        sh=await esi_get(f"/characters/{cid}/ship/",tok)
        cache_ship_type_id=sh.get("ship_type_id")
        cache_ship=await type_name(cache_ship_type_id)
    except:pass
    try:
        pub=await esi_get(f"/characters/{cid}/")
        if pub.get("alliance_id"):
            affiliation=(await esi_get(f"/alliances/{int(pub['alliance_id'])}/")).get("name")
        elif pub.get("corporation_id"):
            affiliation=(await esi_get(f"/corporations/{int(pub['corporation_id'])}/")).get("name")
    except Exception:pass
    new_corp_id=None;corp_checked=None
    try:
        corp_by_cid=await fetch_affiliations([cid])
        if cid in corp_by_cid:
            new_corp_id=corp_by_cid[cid]
            corp_checked=iso()
    except Exception:pass
    synced=iso()
    with db() as c:
        c.execute("UPDATE characters SET cache_system_name=?,cache_region_name=?,cache_security=?,cache_affiliation=?,location_updated_at=? WHERE character_id=? AND user_id=?",(cache_system,cache_region,cache_security,affiliation,location_updated,cid,user_id()))
        c.execute(f"INSERT INTO skill_snapshots(user_id,character_id,captured_at,total_sp,skills_json,queue_json) VALUES({user_id()},?,?,?,?,?)",(cid,synced,int(skills.get("total_sp",0)),json.dumps(skills.get("skills",[])),json.dumps(queue)))
        c.execute(f"UPDATE characters SET cache_system_name=COALESCE(?,cache_system_name),cache_ship_name=COALESCE(?,cache_ship_name),cache_ship_type_id=COALESCE(?,cache_ship_type_id),last_esi_sync=?,corporation_id=COALESCE(?,corporation_id),corporation_checked_at=COALESCE(?,corporation_checked_at) WHERE characters.user_id={user_id()} AND character_id=?",(cache_system,cache_ship,cache_ship_type_id,synced,new_corp_id,corp_checked,cid))
        for j in journal:
            c.execute(f"INSERT INTO wallet_entries(user_id,entry_id,character_id,date,amount,balance,ref_type,description,raw_json) VALUES({user_id()},?,?,?,?,?,?,?,?) ON CONFLICT(character_id,entry_id) DO NOTHING",(j.get("id"),cid,j.get("date"),money(j.get("amount")),j.get("balance"),j.get("ref_type"),j.get("description"),json.dumps(j))) if USE_POSTGRES else c.execute(f"INSERT OR IGNORE INTO wallet_entries(user_id,entry_id,character_id,date,amount,balance,ref_type,description,raw_json) VALUES({user_id()},?,?,?,?,?,?,?,?)",(j.get("id"),cid,j.get("date"),money(j.get("amount")),j.get("balance"),j.get("ref_type"),j.get("description"),json.dumps(j)))
            if "ess" in (j.get("ref_type") or "").lower() and money(j.get("amount"))>0:
                c.execute(f"INSERT INTO ess_events(user_id,entry_id,character_id,date,amount) VALUES({user_id()},?,?,?,?) ON CONFLICT(character_id,entry_id) DO NOTHING",(j.get("id"),cid,j.get("date"),money(j.get("amount")))) if USE_POSTGRES else c.execute(f"INSERT OR IGNORE INTO ess_events(user_id,entry_id,character_id,date,amount) VALUES({user_id()},?,?,?,?)",(j.get("id"),cid,j.get("date"),money(j.get("amount"))))
        match_open_ess(c)

async def status(cid):
    row=await row_char(cid); tok=await refresh(row); out={"character_id":cid,"name":row["name"]}
    try:
        loc=await esi_get(f"/characters/{cid}/location/",tok); out["system_name"]=await sys_name(loc.get("solar_system_id"))
    except:pass
    try:
        sh=await esi_get(f"/characters/{cid}/ship/",tok); out["ship_name"]=await type_name(sh.get("ship_type_id"))
    except:pass
    return out

def latest(cid):
    with db() as c:return c.execute(f"SELECT * FROM skill_snapshots WHERE skill_snapshots.user_id={user_id()} AND character_id=? ORDER BY id DESC LIMIT 1",(cid,)).fetchone()

async def progression(cid,queue_limit=50):
    with db() as c:s=c.execute(f"SELECT * FROM skill_snapshots WHERE skill_snapshots.user_id={user_id()} AND character_id=? ORDER BY id DESC LIMIT 2",(cid,)).fetchall()
    if not s:return {"total_sp":0,"queue":[],"changes":[],"captured_at":None,"has_snapshot":False}
    queue_raw=json.loads(s[0]["queue_json"])[:queue_limit]
    changes_raw=[]
    if len(s)>1:
        old={x["skill_id"]:x for x in json.loads(s[1]["skills_json"])}
        for cur in json.loads(s[0]["skills_json"]):
            a=int(old.get(cur["skill_id"],{}).get("trained_skill_level",0));b=int(cur.get("trained_skill_level",0))
            if b>a:changes_raw.append((cur["skill_id"],a,b))
    names=await resolve_type_names([x.get("skill_id") for x in queue_raw]+[x[0] for x in changes_raw])
    q=[{"skill":names.get(int(x.get("skill_id") or 0),str(x.get("skill_id") or "")),"level":x.get("finished_level"),"finish_date":x.get("finish_date"),"start_date":x.get("start_date")} for x in queue_raw]
    ch=[{"skill":names.get(int(tid),str(tid)),"from":a,"to":b} for tid,a,b in changes_raw]
    return {"total_sp":s[0]["total_sp"],"queue":q,"changes":ch,"captured_at":s[0]["captured_at"],"has_snapshot":True}

def active_session(c):return c.execute(f"SELECT * FROM sessions WHERE sessions.user_id={user_id()} AND status='active' ORDER BY id DESC LIMIT 1").fetchone()
def ensure_session(c,st):
    s=active_session(c)
    if s:return s["id"]
    if USE_POSTGRES:return c.execute(f"INSERT INTO sessions(user_id,started_at,status) VALUES({user_id()},?,'active') RETURNING id",(st,)).fetchone()["id"]
    return c.execute(f"INSERT INTO sessions(user_id,started_at,status) VALUES({user_id()},?,'active')",(st,)).lastrowid

def ship_key(ship_type_id,ship):
    if ship_type_id:return f"t:{ship_type_id}"
    if ship:return f"n:{ship}"
    return None

def normalize_run_ships(raw):
    if not raw:return []
    try:data=json.loads(raw)
    except Exception:return []
    if not isinstance(data,list):return []
    out=[]
    for item in data:
        if not isinstance(item,dict):continue
        if "ship_source" in item or "character_id" in item:
            out.append({
                "character_id":item.get("character_id"),"character":item.get("character"),
                "ship_type_id":item.get("ship_type_id"),"ship":item.get("ship"),
                "ship_source":item.get("ship_source") or "legacy",
                "fit_label":item.get("fit_label"),"fit_eft":item.get("fit_eft"),
            })
        else:
            out.append({
                "character_id":None,"character":item.get("character"),
                "ship_type_id":None,"ship":item.get("ship"),
                "ship_source":"legacy","fit_label":None,"fit_eft":None,
            })
    return out

def pilot_match(run,names_by_cid):
    try:pids=json.loads(run["participants_json"])
    except Exception:pids=[]
    entries=normalize_run_ships(run["ships_json"])
    by_cid={e["character_id"]:e for e in entries if e.get("character_id") is not None}
    legacy=[e for e in entries if e.get("character_id") is None]
    by_name={}
    for e in legacy:
        if e.get("character") and e["character"] not in by_name:
            by_name[e["character"]]=e
    rows=[]
    for cid in pids:
        name=names_by_cid.get(cid)
        if cid in by_cid:
            e=by_cid[cid]
        elif name and name in by_name:
            e=by_name[name]
        elif len(pids)==1 and len(legacy)==1:
            e=legacy[0]
        else:
            e=None
        rows.append({
            "character_id":cid,"name":name,
            "ship_type_id":e.get("ship_type_id") if e else None,
            "ship":e.get("ship") if e else None,
            "ship_source":e.get("ship_source") if e else None,
            "fit_label":e.get("fit_label") if e else None,
            "fit_eft":e.get("fit_eft") if e else None,
        })
    return rows

def pilot_bounty(run,cid):
    split_raw=run["bounty_split_json"]
    if split_raw:
        try:split=json.loads(split_raw)
        except Exception:split=None
        if isinstance(split,dict):
            key=str(cid)
            if key in split:return money(split[key])
    try:pids=json.loads(run["participants_json"])
    except Exception:pids=[]
    if len(pids)==1 and cid in pids:return money(run["combined_bounty"])
    return None

def pilot_run_entries(runs,names_by_cid,*,cutoff,now,only_characters=None,include_pending=False):
    for run in runs:
        if run["status"]!="complete":continue
        ended_at=run["ended_at"]
        if not ended_at:continue
        try:ended=parse_iso(ended_at)
        except Exception:continue
        if not (cutoff<=ended<=now):continue
        if not include_pending and not run["esi_synced_at"]:continue
        rows=pilot_match(run,names_by_cid)
        seconds=effective_run_seconds(run,now)
        for row in rows:
            cid=row["character_id"]
            if only_characters is not None and cid not in only_characters:continue
            bounty=pilot_bounty(run,cid)
            if bounty is None:continue
            isk_hr=(bounty/seconds*3600) if seconds else 0
            yield {
                "run_id":run["id"],"character_id":cid,"anomaly":run["anomaly"],
                "ship_key":ship_key(row["ship_type_id"],row["ship"]),
                "ship_type_id":row["ship_type_id"],"ship":row["ship"],
                "fit_label":row["fit_label"],"seconds":seconds,"bounty":bounty,"isk_hr":isk_hr,
            }

def _time_stats(seconds):
    return {"runs":len(seconds),"median_seconds":statistics.median(seconds),"mean_seconds":sum(seconds)/len(seconds),"best_seconds":min(seconds)}

def site_time_summary(runs,names_by_cid,*,anomaly,variant,cutoff,now):
    picked=[]
    for run in runs:
        if run["status"]!="complete" or run["anomaly"]!=anomaly or not run["ended_at"]:continue
        try:ended=parse_iso(run["ended_at"])
        except Exception:continue
        if not (cutoff<=ended<=now):continue
        seconds=effective_run_seconds(run,now)
        if seconds>0:picked.append((run,seconds))
    scope="variant" if any(r["variant"]==variant for r,_ in picked) else "site"
    if scope=="variant":picked=[(r,sec) for r,sec in picked if r["variant"]==variant]
    if not picked:return {"scope":scope,"overall":None,"fits":[]}
    groups={}
    for run,seconds in picked:
        seen=set()
        for row in pilot_match(run,names_by_cid):
            key=ship_key(row["ship_type_id"],row["ship"])
            if not key:continue
            gk=(key,row["fit_label"])
            if gk in seen:continue
            seen.add(gk)
            g=groups.setdefault(gk,{"ship_type_id":row["ship_type_id"],"ship":row["ship"],"seconds":[]})
            g["seconds"].append(seconds)
    fits=[{"ship_key":k[0],"ship_type_id":g["ship_type_id"],"ship":g["ship"],"fit_label":k[1],**_time_stats(g["seconds"])} for k,g in groups.items()]
    fits.sort(key=lambda f:(-f["runs"],f["ship"] or "",f["fit_label"] or ""))
    return {"scope":scope,"overall":_time_stats([sec for _,sec in picked]),"fits":fits}

def site_bounty_estimate(runs,*,anomaly,variant,cutoff,now):
    # Callers must pass only the current user's rows; this function does no user filtering.
    # Variants differ in spawns, so there is deliberately no whole-site fallback: blending them would be a guess.
    norm=lambda v:v or "Default"
    want=norm(variant)
    picked=[]
    for run in runs:
        if run["status"]!="complete" or run["anomaly"]!=anomaly or not run["ended_at"] or not run["esi_synced_at"]:continue
        if norm(run["variant"])!=want:continue
        try:ended=parse_iso(run["ended_at"])
        except Exception:continue
        if not (cutoff<=ended<=now):continue
        seconds=effective_run_seconds(run,now)
        bounty=money(run["combined_bounty"])
        if seconds>0 and bounty>0:picked.append((run,seconds,bounty))
    n=len(picked); ready=n>=ESTIMATE_MIN_RUNS
    out={"variant":want,"runs":n,"min_runs":ESTIMATE_MIN_RUNS,"ready":ready,"days":SITE_TIME_DAYS,"unit":"fleet",
         "avg_bounty":None,"median_bounty":None,"avg_isk_hr":None,"median_seconds":None,"per_pilot":[]}
    if not ready:return out
    bounties=[b for _,_,b in picked]
    out.update(avg_bounty=sum(bounties)/n,median_bounty=statistics.median(bounties),
        avg_isk_hr=sum(b/sec*3600 for _,sec,b in picked)/n,median_seconds=statistics.median([sec for _,sec,_ in picked]))
    # Own figure shown beside a corp number: per pilot, by the same rule corp stats use (pilot_bounty).
    # Character ids come only from the user's own run rows (participants), never from split keys.
    pilots={}
    for run,sec,_ in picked:
        try:pids=json.loads(run["participants_json"])
        except Exception:pids=[]
        for cid in dict.fromkeys(pids):
            pb=pilot_bounty(run,cid)
            if pb is None:continue
            pilots.setdefault(cid,[]).append((pb,sec))
    for cid,vals in sorted(pilots.items()):
        pn=len(vals); pr=pn>=ESTIMATE_MIN_RUNS
        out["per_pilot"].append({"character_id":cid,"runs":pn,"ready":pr,
            "avg_bounty":sum(b for b,_ in vals)/pn if pr else None,
            "avg_isk_hr":sum(b/sec*3600 for b,sec in vals)/pn if pr else None})
    return out

def aggregate_pilot_entries(entries,key_fn):
    groups={}
    for e in entries:
        k=key_fn(e)
        g=groups.setdefault(k,{"run_ids":set(),"character_ids":set(),"income":0.0,"seconds":0.0,"isk_hr_sum":0.0,"best_run":0.0,"best_isk_hr":0.0,"n":0})
        bounty=money(e.get("bounty"));isk_hr=money(e.get("isk_hr"))
        g["run_ids"].add(e.get("run_id"));g["character_ids"].add(e.get("character_id"))
        g["income"]+=bounty;g["seconds"]+=money(e.get("seconds"));g["isk_hr_sum"]+=isk_hr
        g["best_run"]=max(g["best_run"],bounty);g["best_isk_hr"]=max(g["best_isk_hr"],isk_hr);g["n"]+=1
    out={}
    for k,g in groups.items():
        n=max(1,g["n"])
        out[k]={
            "runs":len(g["run_ids"]),"pilots":len(g["character_ids"]),
            "income":g["income"],"seconds":g["seconds"],
            "best_run":g["best_run"],"best_isk_hr":g["best_isk_hr"],
            "avg_isk":g["income"]/n,"avg_duration":g["seconds"]/n,"avg_isk_hr":g["isk_hr_sum"]/n,
        }
    return out

# ===== CORP SHARING ACCESS CONTROL =====
# Sole cross-user read path in the app. Every function below is read-only
# toward other users' data; the only writes are the viewer's own
# corporation_id/corporation_checked_at (OWN_ROW_WRITES_ONLY).

class CorpUnverified(Exception):
    pass

def _esi_fresh(last_esi_sync,now):
    if not last_esi_sync:return False
    try:return parse_iso(last_esi_sync)>=now-timedelta(hours=6)
    except Exception:return False

async def corp_viewer_corp(now):
    """VIEWER_CORP: raises CorpUnverified if the viewer has no fresh
    characters or the affiliation lookup fails; returns None if verified but
    no live player-corp membership; else the viewer's exactly-one corp id."""
    with db() as c:
        rows=c.execute(f"SELECT character_id,connected_at,last_esi_sync FROM characters WHERE characters.user_id={user_id()} AND COALESCE(connected,1)=1").fetchall()
        main=c.execute(f"SELECT primary_character_id FROM users WHERE id={user_id()}").fetchone()
    fresh_rows=[r for r in rows if _esi_fresh(r["last_esi_sync"],now)]
    fresh_ids=[r["character_id"] for r in fresh_rows]
    if not fresh_ids:raise CorpUnverified()
    try:
        corp_by_cid=await fetch_affiliations(fresh_ids)
    except Exception:
        raise CorpUnverified()
    if not any(cid in corp_by_cid for cid in fresh_ids):raise CorpUnverified()
    checked=iso()
    with db() as c:
        for cid in fresh_ids:
            if cid in corp_by_cid:
                c.execute(f"UPDATE characters SET corporation_id=?,corporation_checked_at=? WHERE characters.user_id={user_id()} AND character_id=?",(corp_by_cid[cid],checked,cid))
    main_cid=main["primary_character_id"] if main else None
    if main_cid in corp_by_cid and is_player_corp(corp_by_cid[main_cid]):
        return corp_by_cid[main_cid]
    candidates=sorted((r for r in fresh_rows if r["character_id"]!=main_cid),key=lambda r:(r["connected_at"] or "",r["character_id"]))
    for r in candidates:
        cid=r["character_id"]
        if cid in corp_by_cid and is_player_corp(corp_by_cid[cid]):
            return corp_by_cid[cid]
    return None

def corp_load_runs(c,visible,now,days):
    """EDIT 6: runs for every visible character's owner, loaded with a 1-day
    grace buffer at the SQL level; pilot_run_entries applies the exact cutoff."""
    owner_ids=sorted({v["user_id"] for v in visible})
    if not owner_ids:return []
    cutoff=now-timedelta(days=days+1)
    placeholders=",".join("?"*len(owner_ids))
    return c.execute(
        f"SELECT id,user_id,anomaly,started_at,ended_at,paused_at,paused_seconds,participants_json,ships_json,bounty_split_json,combined_bounty,esi_synced_at,status "
        f"FROM runs WHERE status='complete' AND ended_at IS NOT NULL AND ended_at>=? AND user_id IN ({placeholders})",
        (iso(cutoff),*owner_ids),
    ).fetchall()

def corp_stats(visible,runs,*,days,now,fits_allowed,fits_sites_allowed=frozenset()):
    """DATA_PER_VISIBLE_C + FIT_RULE: builds the whitelisted summary/pilots/
    ships/ship_sites dicts. fit_label is nulled on every entry for a
    character not in fits_allowed before any aggregation, so a denied fit
    never reaches ships[]/ship_sites[] (which never carry fit_label at all)
    or another pilot's fits[]."""
    names_by_cid={v["character_id"]:v["name"] for v in visible}
    visible_ids=set(names_by_cid)
    real_cutoff=now-timedelta(days=days)
    entries=list(pilot_run_entries(runs,names_by_cid,cutoff=real_cutoff,now=now,only_characters=visible_ids))
    by_cid={cid:[] for cid in visible_ids}
    for e in entries:
        if e["character_id"] not in fits_allowed:
            e["fit_label"]=None
        by_cid.setdefault(e["character_id"],[]).append(e)

    def _top(counts):
        if not counts:return None
        ranked=sorted(counts.values(),key=lambda g:(-g["n"],-(g["isk_hr_sum"]/g["n"] if g["n"] else 0),g["name"] or ""))
        return ranked[0]["name"]

    pilots=[]
    for cid in visible_ids:
        own=by_cid[cid]
        sites=len({e["run_id"] for e in own})
        seconds=sum(e["seconds"] for e in own)
        bounty=sum(e["bounty"] for e in own)
        avg_isk_hr=(sum(e["isk_hr"] for e in own)/len(own)) if own else 0.0
        best_isk_hr=max((e["isk_hr"] for e in own),default=0.0)
        site_counts={};ship_counts={}
        for e in own:
            sc=site_counts.setdefault(e["anomaly"],{"n":0,"isk_hr_sum":0.0,"name":e["anomaly"]})
            sc["n"]+=1;sc["isk_hr_sum"]+=e["isk_hr"]
            if e.get("ship_key"):
                shc=ship_counts.setdefault(e["ship_key"],{"n":0,"isk_hr_sum":0.0,"name":e.get("ship") or e["ship_key"]})
                shc["n"]+=1;shc["isk_hr_sum"]+=e["isk_hr"]
        fits=[]
        if cid in fits_allowed:
            fit_entries=[e for e in own if e.get("fit_label")]
            groups=aggregate_pilot_entries(fit_entries,lambda e:(e["ship_key"],e["fit_label"]))
            ship_info={e["ship_key"]:(e.get("ship_type_id"),e.get("ship")) for e in fit_entries}
            site_breakdown_by_fit={}
            if cid in fits_sites_allowed:
                site_groups=aggregate_pilot_entries(fit_entries,lambda e:(e["ship_key"],e["fit_label"],e["anomaly"]))
                for (sk,fl,anomaly),g in site_groups.items():
                    site_breakdown_by_fit.setdefault((sk,fl),[]).append({"site":anomaly,"runs":g["runs"],"avg_duration":g["avg_duration"],"avg_isk":g["avg_isk"],"avg_isk_hr":g["avg_isk_hr"]})
                for rows_ in site_breakdown_by_fit.values():
                    rows_.sort(key=lambda x:-x["avg_isk_hr"])
            fits=sorted(
                [{"ship_type_id":ship_info[k[0]][0],"ship":ship_info[k[0]][1],"fit_label":k[1],
                  "sites":g["runs"],"avg_isk_hr":g["avg_isk_hr"],"site_breakdown":site_breakdown_by_fit.get(k,[])} for k,g in groups.items()],
                key=lambda x:(-x["avg_isk_hr"],x["ship"] or "",x["fit_label"] or ""),
            )
        pilots.append({
            "character_id":cid,"name":names_by_cid.get(cid),"sites":sites,"seconds":seconds,
            "bounty":bounty,"avg_isk_hr":avg_isk_hr,"best_isk_hr":best_isk_hr,
            "top_site":_top(site_counts),"top_ship":_top(ship_counts),"fits":fits,
        })
    pilots.sort(key=lambda p:(-p["avg_isk_hr"],p["name"] or ""))

    ship_entries=[e for e in entries if e.get("ship_key")]
    ship_name_by_key={e["ship_key"]:e["ship"] for e in ship_entries}
    ship_type_by_key={e["ship_key"]:e.get("ship_type_id") for e in ship_entries}

    ship_groups=aggregate_pilot_entries(ship_entries,lambda e:e["ship_key"])
    ships=sorted(
        [{"ship_type_id":ship_type_by_key.get(k),"ship":ship_name_by_key.get(k),
          "pilots":g["pilots"],"runs":g["runs"],"avg_duration":g["avg_duration"],"avg_isk_hr":g["avg_isk_hr"]}
         for k,g in ship_groups.items()],
        key=lambda x:(-x["avg_isk_hr"],x["ship"] or ""),
    )

    site_groups=aggregate_pilot_entries(ship_entries,lambda e:(e["ship_key"],e["anomaly"]))
    ship_sites=sorted(
        [{"ship_type_id":ship_type_by_key.get(k[0]),"ship":ship_name_by_key.get(k[0]),"site":k[1],
          "pilots":g["pilots"],"runs":g["runs"],"avg_duration":g["avg_duration"],"avg_isk":g["avg_isk"],"avg_isk_hr":g["avg_isk_hr"]}
         for k,g in site_groups.items()],
        key=lambda x:(-x["avg_isk_hr"],x["ship"] or "",x["site"] or ""),
    )

    all_run_ids={e["run_id"] for e in entries}
    total_seconds=sum(e["seconds"] for e in entries)
    total_bounty=sum(e["bounty"] for e in entries)
    summary={
        "pilots":len(pilots),"sites":len(all_run_ids),"seconds":total_seconds,
        "bounty":total_bounty,"avg_isk_hr":(total_bounty/total_seconds*3600) if total_seconds else 0,
    }
    run_seconds={}
    for e in entries:
        run_seconds.setdefault(e["anomaly"],{}).setdefault(e["run_id"],e["seconds"])
    site_times=[]
    for site in sorted(run_seconds):
        secs=list(run_seconds[site].values())
        site_times.append({"site":site,"runs":len(secs),"pilots":len({e["character_id"] for e in entries if e["anomaly"]==site}),"median_duration":statistics.median(secs)})
    return summary,pilots,ships,ship_sites,site_times

def CORP_RESPONSE(status,days,S=None,name=None,stats=None):
    summary,pilots,ships,ship_sites,site_times=stats if stats is not None else ({"pilots":0,"sites":0,"seconds":0,"bounty":0,"avg_isk_hr":0},[],[],[],[])
    return {
        "status":status,"days":days,
        "corporation_id":S if status=="ok" else None,
        "corporation_name":name if status=="ok" else None,
        "summary":summary,"pilots":pilots,"ships":ships,"ship_sites":ship_sites,"site_times":site_times,
    }

@app.get("/api/corp")
async def api_get_corp(days:int=30):
    if not CORP_SHARING_ENABLED:raise HTTPException(404)
    days=30 if days==30 else 7 if days==7 else 30
    now=utcnow()
    try:
        S=await corp_viewer_corp(now)
    except CorpUnverified:
        return JSONResponse(CORP_RESPONSE("unverified",days))
    if S is None:
        return JSONResponse(CORP_RESPONSE("no_player_corp",days))
    name=None
    try:
        name=(await esi_get(f"/corporations/{S}/")).get("name")
    except Exception:
        name=None
    with db() as c:
        candidates=c.execute("SELECT character_id,user_id,name,last_esi_sync FROM characters WHERE share_corp_stats=1 AND connected=1 AND corporation_id=?",(S,)).fetchall()
    if not candidates:
        return JSONResponse(CORP_RESPONSE("ok",days,S,name))
    try:
        corp_by_cid=await fetch_affiliations([cc["character_id"] for cc in candidates])
    except Exception:
        return JSONResponse(CORP_RESPONSE("unverified",days))
    visible=[cc for cc in candidates if corp_by_cid.get(cc["character_id"])==S and _esi_fresh(cc["last_esi_sync"],now)]
    if not visible:
        return JSONResponse(CORP_RESPONSE("ok",days,S,name))
    visible_ids=[v["character_id"] for v in visible]
    placeholders=",".join("?"*len(visible_ids))
    with db() as c:
        recheck=c.execute(f"SELECT character_id,share_corp_fits,COALESCE(share_corp_fits_version,0) AS fits_version,last_esi_sync FROM characters WHERE character_id IN ({placeholders}) AND share_corp_stats=1 AND connected=1",visible_ids).fetchall()
        survivors={r["character_id"]:bool(r["share_corp_fits"]) for r in recheck if _esi_fresh(r["last_esi_sync"],now)}
        fits_versions={r["character_id"]:r["fits_version"] for r in recheck if _esi_fresh(r["last_esi_sync"],now)}
        survivor_ids=set(survivors)&set(visible_ids)
        if not survivor_ids:
            return JSONResponse(CORP_RESPONSE("ok",days,S,name))
        final_visible=[v for v in visible if v["character_id"] in survivor_ids]
        runs=corp_load_runs(c,final_visible,now,days)
    fits_allowed={cid for cid,allowed in survivors.items() if allowed}
    fits_sites_allowed={cid for cid in fits_allowed if fits_versions.get(cid,0)>=FIT_CONSENT_VERSION}
    stats=corp_stats(final_visible,runs,days=days,now=now,fits_allowed=fits_allowed,fits_sites_allowed=fits_sites_allowed)
    return JSONResponse(CORP_RESPONSE("ok",days,S,name,stats))

@app.get("/api/corp-sharing")
async def api_get_corp_sharing():
    if not CORP_SHARING_ENABLED:raise HTTPException(404)
    with db() as c:
        rows=c.execute(f"SELECT character_id,name,COALESCE(share_corp_stats,0) AS share,COALESCE(share_corp_fits,0) AS share_fits,COALESCE(share_corp_fits_version,0) AS fits_version,corporation_id,last_esi_sync,share_corp_changed_at FROM characters WHERE characters.user_id={user_id()} AND COALESCE(connected,1)=1").fetchall()
    now=utcnow()
    characters=[{
        "character_id":r["character_id"],"name":r["name"],"share":bool(r["share"]),"share_fits":bool(r["share_fits"]),
        "share_fits_sites":bool(r["share_fits"] and r["fits_version"]>=FIT_CONSENT_VERSION),
        "corporation_id":r["corporation_id"],"player_corp":is_player_corp(r["corporation_id"]) if r["corporation_id"] else None,
        "sync_fresh":_esi_fresh(r["last_esi_sync"],now),"changed_at":r["share_corp_changed_at"],
    } for r in rows]
    return JSONResponse({"feature_enabled":True,"characters":characters})

@app.post("/api/character/{cid}/corp-sharing")
async def api_post_corp_sharing(cid:int,body:dict):
    if not CORP_SHARING_ENABLED:raise HTTPException(404)
    if not any(k in body for k in ("share","share_fits")):raise HTTPException(400,"Nothing to update.")
    share=body.get("share");share_fits=body.get("share_fits")
    if share is not None and not isinstance(share,bool):raise HTTPException(400,"share must be a boolean.")
    if share_fits is not None and not isinstance(share_fits,bool):raise HTTPException(400,"share_fits must be a boolean.")
    if share is False and share_fits is True:raise HTTPException(400,"Cannot enable fit sharing while disabling stats sharing.")
    changed=iso()
    with db() as c:
        row=c.execute(f"SELECT character_id FROM characters WHERE characters.user_id={user_id()} AND character_id=? AND COALESCE(connected,1)=1",(cid,)).fetchone()
        if not row:raise HTTPException(404,"Connected character not found.")
        if share is True:
            c.execute(f"UPDATE characters SET share_corp_fits=0,share_corp_fits_version=0,share_corp_changed_at=? WHERE characters.user_id={user_id()} AND character_id=? AND COALESCE(share_corp_stats,0)<>1",(changed,cid))
            c.execute(f"UPDATE characters SET share_corp_stats=1,share_corp_changed_at=? WHERE characters.user_id={user_id()} AND character_id=?",(changed,cid))
        elif share is False:
            c.execute(f"UPDATE characters SET share_corp_stats=0,share_corp_fits=0,share_corp_fits_version=0,share_corp_changed_at=? WHERE characters.user_id={user_id()} AND character_id=?",(changed,cid))
        if share_fits is True:
            got=c.execute(f"UPDATE characters SET share_corp_fits=1,share_corp_fits_version={FIT_CONSENT_VERSION},share_corp_changed_at=? WHERE characters.user_id={user_id()} AND character_id=? AND share_corp_stats=1 RETURNING character_id",(changed,cid)).fetchone()
            if not got:raise HTTPException(400,"Enable stats sharing before fit sharing.")
        elif share_fits is False:
            c.execute(f"UPDATE characters SET share_corp_fits=0,share_corp_fits_version=0,share_corp_changed_at=? WHERE characters.user_id={user_id()} AND character_id=?",(changed,cid))
        final=c.execute(f"SELECT COALESCE(share_corp_stats,0) AS share,COALESCE(share_corp_fits,0) AS share_fits,COALESCE(share_corp_fits_version,0) AS fits_version FROM characters WHERE characters.user_id={user_id()} AND character_id=?",(cid,)).fetchone()
    if share is True and CORP_OPTIN_AFFILIATION:
        try:
            corp_by_cid=await fetch_affiliations([cid])
            if cid in corp_by_cid:
                with db() as c:
                    c.execute(f"UPDATE characters SET corporation_id=?,corporation_checked_at=? WHERE characters.user_id={user_id()} AND character_id=?",(corp_by_cid[cid],iso(),cid))
        except Exception:
            pass
    return JSONResponse({"ok":True,"character_id":cid,"share":bool(final["share"]),"share_fits":bool(final["share_fits"]),"share_fits_sites":bool(final["share_fits"] and final["fits_version"]>=FIT_CONSENT_VERSION)})


def cached_run_context(pids):
    with db() as c:
        rows=c.execute(f"SELECT character_id,name,cache_system_name,cache_ship_name,cache_ship_type_id,remembered_fits_json FROM characters WHERE characters.user_id={user_id()} AND character_id IN ({','.join('?'*len(pids))})",pids).fetchall() if pids else []
    by_cid={r["character_id"]:r for r in rows}
    systems=[r["cache_system_name"] for r in rows if r["cache_system_name"]]
    system=systems[0] if systems and all(x==systems[0] for x in systems) else (", ".join(sorted(set(systems))) if systems else None)
    ships=[]
    for pid in pids:
        r=by_cid.get(pid)
        ship_type_id=r["cache_ship_type_id"] if r else None
        ship=r["cache_ship_name"] if r else None
        fit_label=None;fit_eft=None
        if r and r["remembered_fits_json"]:
            try:fits=json.loads(r["remembered_fits_json"])
            except Exception:fits={}
            fit=fits.get(ship_key(ship_type_id,ship)) if isinstance(fits,dict) else None
            if isinstance(fit,dict):
                fit_label=fit.get("fit_label");fit_eft=fit.get("fit_eft")
        ships.append({
            "character_id":pid,"character":r["name"] if r else None,
            "ship_type_id":ship_type_id,"ship":ship,"ship_source":"cache",
            "fit_label":fit_label,"fit_eft":fit_eft,
        })
    return system,ships

def _overlap_seconds(a1,a2,b1,b2):
    return max(0.0,(min(a2,b2)-max(a1,b1)).total_seconds())

def reconcile_bounties():
    """Allocate real ESI bounty ticks across completed sites by time overlap.

    EVE wallet bounty_prizes entries are periodic aggregate payouts, not
    per-site records. A payout can arrive after a site ends and can span
    multiple sites. We therefore preserve the exact ESI payout total while
    distributing it proportionally across the completed runs that overlap
    the payout interval for each participating character.
    """
    with db() as c:
        runs=c.execute(f"SELECT * FROM runs WHERE runs.user_id={user_id()} AND status='complete' AND ended_at IS NOT NULL ORDER BY started_at").fetchall()
        chars=[x["character_id"] for x in c.execute(f"SELECT character_id FROM characters WHERE characters.user_id={user_id()} ")]
        c.execute(f"UPDATE runs SET combined_bounty=0,bounty_split_json=NULL WHERE runs.user_id={user_id()} ")
        latest_tick={}
        allocations={int(r["id"]):0.0 for r in runs}
        splits={int(r["id"]):{} for r in runs}
        parsed_runs=[]
        for r in runs:
            try:
                parsed_runs.append((r,parse_iso(r["started_at"]),parse_iso(r["ended_at"]),set(json.loads(r["participants_json"]))))
            except Exception:
                continue

        for cid in chars:
            ticks=c.execute(f"""SELECT date,amount FROM wallet_entries
                               WHERE wallet_entries.user_id={user_id()} AND character_id=? AND LOWER(COALESCE(ref_type,''))='bounty_prizes' AND amount>0
                               ORDER BY date""",(cid,)).fetchall()
            prev_dt=None
            for tick in ticks:
                try: tick_dt=parse_iso(tick["date"])
                except Exception: continue
                latest_tick[cid]=tick_dt
                # Normally bounty payouts are periodic. If the prior tick is
                # missing/stale, use a conservative 20-minute earning window.
                if prev_dt and 0 < (tick_dt-prev_dt).total_seconds() <= 1800:
                    window_start=prev_dt
                else:
                    window_start=tick_dt-timedelta(minutes=20)
                prev_dt=tick_dt

                overlaps=[]
                for r,rs,re,pids in parsed_runs:
                    if cid not in pids: continue
                    sec=_overlap_seconds(window_start,tick_dt,rs,re)
                    if sec>0: overlaps.append((int(r["id"]),sec))
                total_sec=sum(x[1] for x in overlaps)
                if total_sec<=0: continue
                amount=money(tick["amount"])
                for rid,sec in overlaps:
                    share=amount*(sec/total_sec)
                    allocations[rid]+=share
                    splits[rid][cid]=splits[rid].get(cid,0.0)+share

        now=utcnow()
        for r,rs,re,pids in parsed_runs:
            rid=int(r["id"])
            split_json=json.dumps({str(cid):splits[rid].get(cid,0.0) for cid in pids}) if pids else None
            c.execute(f"UPDATE runs SET combined_bounty=?,bounty_split_json=? WHERE runs.user_id={user_id()} AND id=?",(allocations.get(rid,0.0),split_json,rid))
            # A site remains visibly pending until every participant has a
            # bounty tick at/after site completion, or enough time has passed
            # that no additional tick should normally be expected.
            complete_ticks=bool(pids) and all(latest_tick.get(cid) and latest_tick[cid]>=re for cid in pids)
            aged=(now-re).total_seconds()>=1800
            c.execute(f"UPDATE runs SET esi_synced_at=? WHERE runs.user_id={user_id()} AND id=?",
                      (iso(now) if (complete_ticks or aged) else None,rid))


def effective_run_seconds(r, now=None):
    start=parse_iso(r["started_at"])
    end=parse_iso(r["ended_at"]) if r["ended_at"] else (now or utcnow())
    paused=money(r["paused_seconds"])
    if r["paused_at"] and not r["ended_at"]:
        paused += max(0,(end-parse_iso(r["paused_at"])).total_seconds())
    return max(0,int((end-start).total_seconds()-paused))

def enrich(r,points=None):
    d=dict(r); dur=effective_run_seconds(r)
    d["duration_seconds"]=dur; d["duration_label"]=f"{dur//60}m {dur%60:02d}s" if (dur or r["ended_at"]) else "0m 00s"
    d["isk_hr"]=money(d.get("combined_bounty"))/dur*3600 if dur else 0
    d["participants"]=json.loads(d["participants_json"])
    d["ships"]=[{**{k:v for k,v in s.items() if k!="fit_eft"},"has_fit_eft":bool(s.get("fit_eft"))} for s in normalize_run_ships(d.get("ships_json"))]
    d.pop("ships_json",None)
    d["is_paused"]=bool(d.get("paused_at"))
    d["escalation_sales"]=money(d.get("escalation_sale_value")) if d.get("escalation_status")=="Sold" else 0
    d["escalation_loot"]=money(d.get("escalation_sale_value")) if d.get("escalation_status")=="Ran Myself" else 0
    d["bonus"]=d["escalation_sales"]+d["escalation_loot"]+money(d.get("rare_spawn_value"))
    d["total_isk"]=money(d.get("combined_bounty"))+d["bonus"]+money(d.get("loot_value"))+money(d.get("salvage_value"))
    d["bounty_state"]="confirmed" if d.get("esi_synced_at") else "pending"
    if points is not None:
        # DESIGN.HISTORY/out_contracts GET /history: ratting_isk_hr/income/income_parts/provisional/
        # income_note are the History-only Ratting ISK/h basis; d["isk_hr"] (bounty-only) is untouched
        # since every other enrich() caller still reads it.
        pt=points.get(r["id"])
        if pt is None:
            d["ratting_isk_hr"]=0;d["income"]=None;d["income_parts"]=None;d["provisional"]=False
            d["income_note"]="run times not valid, ESS not included"
        else:
            d["ratting_isk_hr"]=pt["income_isk_hr"] or 0;d["income"]=pt["income"];d["provisional"]=pt["provisional"]
            d["income_parts"]={"ess":pt["ess"],"loot":pt["loot"],"salvage":pt["salvage"],"apportioned":pt["apportioned"]}
            d["income_note"]=pt["note"]
    return d

EVENING_GAP=1800

def _evening_groups(point_sessions):
    """point_sessions: closed sessions (complete, ended_at set) that each have
    >=1 completed run. Groups them into 'evenings' by gap between a session's
    start and the running evening's latest end so far (DESIGN.EVENING).
    Returns (evening_of:{session_id:int}, groups:[{"start":dt,"end":dt,"members":[sid,...]}])."""
    ordered=sorted(point_sessions,key=lambda s:(s["started_at"] or "",s["ended_at"] or "",s["id"]))
    groups=[]
    evening_of={}
    current=None
    for s in ordered:
        try:start=parse_iso(s["started_at"]);end=parse_iso(s["ended_at"])
        except Exception:continue
        if current is not None and (start-current["end"]).total_seconds()<EVENING_GAP:
            current["end"]=max(current["end"],end)
            current["members"].append(s["id"])
        else:
            current={"start":start,"end":end,"members":[s["id"]]}
            groups.append(current)
        evening_of[s["id"]]=len(groups)-1
    return evening_of,groups

def _history_evening_counts(all_sessions,all_runs):
    """DESIGN.HISTORY.evening_count: for every session that is part of an evening, how many
    sessions and how many sites (completed runs) share that evening - counted from the whole
    account, not the page or filter in front of the caller, so a site on another run page or
    filtered out still counts. A session outside an evening is left out (caller defaults to 0)."""
    def _ended(ses):
        try:
            if ses["status"]!="complete" or not ses["ended_at"]:return False
            end=parse_iso(ses["ended_at"])
            if end.tzinfo is None:end=end.replace(tzinfo=timezone.utc)
            return end<=utcnow()
        except Exception:return False
    def _end_ok(r):
        try:parse_iso(r["ended_at"]);return True
        except Exception:return False
    runs_by_session={}
    for r in all_runs:
        # same end-validity filter as site_points, so evening_sites only counts sites that
        # actually get a priced point - a run with an unparseable end gets neither.
        if r["session_id"] and r["status"]=="complete" and r["ended_at"] and _end_ok(r):
            runs_by_session.setdefault(r["session_id"],[]).append(r)
    point_sessions=[s for s in all_sessions if _ended(s) and s["id"] in runs_by_session]
    evening_of,groups=_evening_groups(point_sessions)
    counts={}
    for sid,ev in evening_of.items():
        members=groups[ev]["members"]
        counts[sid]={"evening_sessions":len(members),"evening_sites":sum(len(runs_by_session.get(m,[])) for m in members)}
    return counts

def ship_of_run(r,main_cid):
    """DESIGN.SHIP.of_a_site: main character's ship if it took part and has one
    recorded, else the first participant with a recorded ship, else None."""
    try:
        pids=json.loads(r["participants_json"])
        if not isinstance(pids,list):pids=[]
    except Exception:
        pids=[]
    by_cid={}
    for e in normalize_run_ships(r["ships_json"]):
        cid=e.get("character_id")
        if cid is not None and e.get("ship"):by_cid.setdefault(cid,e["ship"])
    if main_cid is not None and main_cid in pids and main_cid in by_cid:
        return by_cid[main_cid]
    for cid in pids:
        if cid in by_cid:return by_cid[cid]
    return None

def _run_point(r,ses,bounty,session_loot,session_salvage,rr,raw_total_seconds,
                evening_number,evening_bounty,evening_ess_total,evening_raw_seconds,evening_run_count,
                evening_other_pending,main_cid):
    run_bounty=money(r["combined_bounty"])
    run_escalation=money(r["escalation_sale_value"]) if r["escalation_status"] in ("Sold","Ran Myself") else 0
    run_rare=money(r["rare_spawn_value"])
    seconds=effective_run_seconds(r)
    if bounty>0:share=run_bounty/bounty
    elif raw_total_seconds>0:share=seconds/raw_total_seconds
    else:share=1/len(rr)
    if evening_bounty>0:evening_share=run_bounty/evening_bounty
    elif evening_raw_seconds>0:evening_share=seconds/evening_raw_seconds
    else:evening_share=1/evening_run_count
    loot=money(r["loot_value"])+share*session_loot
    salvage=money(r["salvage_value"])+share*session_salvage
    ess_share=evening_share*evening_ess_total
    income=run_bounty+ess_share+loot+salvage+run_rare
    total=income+run_escalation
    pending=not r["esi_synced_at"]
    has_share_pool=evening_ess_total>0 or session_loot>0 or session_salvage>0
    return {"run_id":r["id"],"session_id":ses["id"],"ended_at":r["ended_at"],"session_ended_at":ses["ended_at"],
            "anomaly":r["anomaly"],"variant":r["variant"],"seconds":seconds,"bounty":run_bounty,"ess":ess_share,
            "loot":loot,"salvage":salvage,"rare":run_rare,"escalation":run_escalation,"income":income,"total":total,
            "income_isk_hr":income/seconds*3600 if seconds else None,"total_isk_hr":total/seconds*3600 if seconds else None,
            "pending":pending,"provisional":pending or (evening_other_pending and has_share_pool),
            "apportioned":{"ess":evening_run_count>1 and evening_ess_total>0,"loot":len(rr)>1 and session_loot>0,"salvage":len(rr)>1 and session_salvage>0},
            "started_at":r["started_at"],"evening":evening_number,"ship":ship_of_run(r,main_cid)}

def site_points(sessions,runs,ess,main_cid):
    """One point per completed run with a parseable end, same formula as session_performance
    (_run_point): apportions session loot/salvage and, once an evening can be formed (the
    session has genuinely ended), its ESS share. Takes raw rows, not pre-filtered for session
    completeness, so /history and its CSV can price a run whose session is open, missing, or
    still in the future - those get income without an ESS share and a note instead of None,
    DESIGN.POINTS_HELPER. A run whose own end can't be parsed is left out of the result and of
    every other run's shares, same as session_performance does with an empty end."""
    def _end_ok(r):
        try:parse_iso(r["ended_at"]);return True
        except Exception:return False
    runs=[r for r in runs if r["status"]=="complete" and r["ended_at"] and _end_ok(r)]
    sessions_by_id={s["id"]:s for s in sessions}
    now=utcnow()
    def _session_state(ses):
        # DESIGN.HISTORY.fallbacks priority: no_session, then open (status active), then
        # bad_end (completed but its end is empty, unreadable or still in the future).
        if ses is None:return "none"
        if ses["status"]!="complete":return "open"
        if not ses["ended_at"]:return "bad_end"
        try:
            end=parse_iso(ses["ended_at"])
            if end.tzinfo is None:end=end.replace(tzinfo=timezone.utc)
        except Exception:return "bad_end"
        return "bad_end" if end>now else "ended"
    ended_sessions=[s for s in sessions if _session_state(s)=="ended"]
    session_runs={}
    runs_by_sid={}
    for r in runs:
        if r["session_id"] is not None:runs_by_sid.setdefault(r["session_id"],[]).append(r)
    for ses in ended_sessions:
        rr=runs_by_sid.get(ses["id"])
        if rr:session_runs[ses["id"]]=rr
    point_sessions=[ses for ses in ended_sessions if ses["id"] in session_runs]
    evening_of,evening_group_list=_evening_groups(point_sessions)
    n_evenings=len(evening_group_list)
    evening_bounty=[0.0]*n_evenings;evening_ess_total=[0.0]*n_evenings
    evening_raw_seconds=[0.0]*n_evenings;evening_run_count=[0]*n_evenings
    evening_pending_run_ids=[set() for _ in range(n_evenings)]
    for ses in point_sessions:
        ev=evening_of[ses["id"]];rr=session_runs[ses["id"]]
        evening_bounty[ev]+=sum(money(r["combined_bounty"]) for r in rr)
        evening_raw_seconds[ev]+=sum(effective_run_seconds(r) for r in rr)
        evening_run_count[ev]+=len(rr)
        for r in rr:
            if not r["esi_synced_at"]:evening_pending_run_ids[ev].add(r["id"])
    for e in ess:
        sid=e["session_id"]
        if sid in evening_of:evening_ess_total[evening_of[sid]]+=money(e["amount"])
    points={}
    for ses in point_sessions:
        rr=session_runs[ses["id"]]
        bounty=sum(money(r["combined_bounty"]) for r in rr)
        session_loot=money(ses["loot_value"]);session_salvage=money(ses["salvage_value"])
        raw_total_seconds=sum(effective_run_seconds(r) for r in rr)
        ev=evening_of[ses["id"]]
        for r in rr:
            pt=_run_point(r,ses,bounty,session_loot,session_salvage,rr,raw_total_seconds,
                           ev,evening_bounty[ev],evening_ess_total[ev],evening_raw_seconds[ev],evening_run_count[ev],
                           bool(evening_pending_run_ids[ev]-{r["id"]}),main_cid)
            pt["note"]=None
            points[r["id"]]=pt
    # runs whose session can't yet form an evening (missing, open, or still in the future): price
    # them on their own session's loot/salvage share (that only needs the session's other runs,
    # not its end), but never an ESS share, which needs the whole evening
    handled={r["id"] for rr in session_runs.values() for r in rr}
    degraded_by_session={}
    for r in runs:
        if r["id"] in handled:continue
        degraded_by_session.setdefault(r["session_id"],[]).append(r)
    for sid,rr in degraded_by_session.items():
        ses=sessions_by_id.get(sid)
        state=_session_state(ses)
        session_loot=money(ses["loot_value"]) if ses is not None else 0
        session_salvage=money(ses["salvage_value"]) if ses is not None else 0
        bounty=sum(money(r["combined_bounty"]) for r in rr)
        raw_total_seconds=sum(effective_run_seconds(r) for r in rr)
        fake_ses={"id":sid,"ended_at":ses["ended_at"] if ses is not None else None}
        note=("no session, ESS not included" if state=="none" else "session still open, ESS missing"
              if state=="open" else "session end not valid, ESS not included")
        for r in rr:
            pt=_run_point(r,fake_ses,bounty,session_loot,session_salvage,rr,raw_total_seconds,
                           -1,0,0,0,len(rr),False,main_cid)
            pt["note"]=note
            points[r["id"]]=pt
    return points

def session_performance(days=30):
    days=30 if days==30 else 7 if days==7 else 30
    now=utcnow()
    cutoff=now-timedelta(days=days)
    with db() as c:
        sessions=c.execute(f"SELECT * FROM sessions WHERE sessions.user_id={user_id()} AND status='complete' AND ended_at IS NOT NULL ORDER BY ended_at").fetchall()
        all_runs=c.execute(f"SELECT * FROM runs WHERE runs.user_id={user_id()} AND status='complete' AND ended_at IS NOT NULL ORDER BY ended_at").fetchall()
        ess=c.execute(f"SELECT * FROM ess_events WHERE ess_events.user_id={user_id()} AND session_id IS NOT NULL").fetchall()
        unassigned_ess_rows=c.execute(f"SELECT * FROM ess_events WHERE ess_events.user_id={user_id()} AND session_id IS NULL").fetchall()
        main_row=c.execute(f"SELECT primary_character_id FROM users WHERE id={user_id()}").fetchone()
    main_cid=main_row["primary_character_id"] if main_row else None
    def _run_end_ok(r):
        try:parse_iso(r["ended_at"]);return True
        except Exception:return False
    runs=[r for r in all_runs if _run_end_ok(r)]
    session_runs={}
    for ses in sessions:
        rr=[r for r in runs if r["session_id"]==ses["id"]]
        if rr:session_runs[ses["id"]]=rr
    point_sessions=[ses for ses in sessions if ses["id"] in session_runs]
    evening_of,evening_group_list=_evening_groups(point_sessions)
    n_evenings=len(evening_group_list)
    evening_bounty=[0.0]*n_evenings
    evening_ess_total=[0.0]*n_evenings
    evening_raw_seconds=[0.0]*n_evenings
    evening_run_count=[0]*n_evenings
    evening_pending_run_ids=[set() for _ in range(n_evenings)]
    for ses in point_sessions:
        ev=evening_of[ses["id"]]
        rr=session_runs[ses["id"]]
        evening_bounty[ev]+=sum(money(r["combined_bounty"]) for r in rr)
        evening_raw_seconds[ev]+=sum(effective_run_seconds(r) for r in rr)
        evening_run_count[ev]+=len(rr)
        for r in rr:
            if not r["esi_synced_at"]:evening_pending_run_ids[ev].add(r["id"])
    for e in ess:
        sid=e["session_id"]
        if sid in evening_of:evening_ess_total[evening_of[sid]]+=money(e["amount"])
    session_points={}
    for ses in point_sessions:
        rr=session_runs[ses["id"]]
        bounty=sum(money(r["combined_bounty"]) for r in rr)
        session_loot=money(ses["loot_value"]);session_salvage=money(ses["salvage_value"])
        raw_total_seconds=sum(effective_run_seconds(r) for r in rr)
        ev=evening_of[ses["id"]]
        pts=[_run_point(r,ses,bounty,session_loot,session_salvage,rr,raw_total_seconds,
                         ev,evening_bounty[ev],evening_ess_total[ev],evening_raw_seconds[ev],evening_run_count[ev],
                         bool(evening_pending_run_ids[ev]-{r["id"]}),main_cid)
             for r in rr]
        session_points[ses["id"]]=(pts,bounty,rr)
    recommend_points=sorted((p for pts,_,_ in session_points.values() for p in pts),
                             key=lambda p:(p["ended_at"] or "",p["run_id"]),reverse=True)[:12]
    rows=[]
    points=[]
    siteless_sessions=0;siteless_isk=0.0
    total_income=total_ratting=total_seconds=0.0
    best=None
    total_sites=0
    for ses in sessions:
        try:end=parse_iso(ses["ended_at"])
        except:continue
        if end<cutoff or end>now:continue
        if ses["id"] not in session_points:
            siteless_sessions+=1
            siteless_isk+=money(ses["loot_value"])+money(ses["salvage_value"])+sum(money(e["amount"]) for e in ess if e["session_id"]==ses["id"])
            continue
        pts,bounty,rr=session_points[ses["id"]]
        points.extend(pts)
        esc_isk=sum(money(r["escalation_sale_value"]) if r["escalation_status"] in ("Sold", "Ran Myself") else 0 for r in rr)
        rare_isk=sum(money(r["rare_spawn_value"]) for r in rr)
        bonus=esc_isk+rare_isk
        escalation_sales=sum(money(r["escalation_sale_value"]) if r["escalation_status"]=="Sold" else 0 for r in rr)
        escalation_loot=sum(money(r["escalation_sale_value"]) if r["escalation_status"]=="Ran Myself" else 0 for r in rr)
        ess_total=sum(money(e["amount"]) for e in ess if e["session_id"]==ses["id"])
        session_loot=money(ses["loot_value"]);session_salvage=money(ses["salvage_value"])
        run_loot=sum(money(r["loot_value"]) for r in rr);run_salvage=sum(money(r["salvage_value"]) for r in rr)
        loot=session_loot+run_loot;salvage=session_salvage+run_salvage
        ratting=bounty+ess_total
        total=ratting+loot+salvage+bonus
        seconds=max(1,sum(effective_run_seconds(r) for r in rr))
        ratting_hr=ratting/seconds*3600
        total_hr=total/seconds*3600
        participants=set()
        for r in rr:
            try:
                participants.update(int(x) for x in json.loads(r["participants_json"] or "[]"))
            except Exception:
                pass
        site_groups={}
        for r in rr:
            site_groups.setdefault(r["anomaly"],[]).append(r)
        site_breakdown=[]
        for site,site_runs in site_groups.items():
            site_bounty=sum(money(r["combined_bounty"]) for r in site_runs)
            site_seconds=max(1,sum(effective_run_seconds(r) for r in site_runs))
            site_ess=ess_total*site_bounty/bounty if bounty>0 else 0
            site_ratting=site_bounty+site_ess
            site_breakdown.append({"anomaly":site,"runs":len(site_runs),"seconds":site_seconds,"bounty":site_bounty,
                                    "ess":site_ess,"ratting_isk":site_ratting,"ratting_isk_hr":site_ratting/site_seconds*3600})
        site_breakdown.sort(key=lambda s:(-s["runs"],s["anomaly"]))
        row={"id":ses["id"],"date":end.strftime("%b %d"),"ended_at":ses["ended_at"],"duration_seconds":seconds,
             "sites":len(rr),"pending_runs":sum(1 for r in rr if not r["esi_synced_at"]),"participants":len(participants),"bounty":bounty,"ess":ess_total,"loot":loot,"salvage":salvage,"run_loot":run_loot,"run_salvage":run_salvage,"session_loot":session_loot,"session_salvage":session_salvage,"bonus":bonus,"escalation":esc_isk,"rare":rare_isk,
             "escalation_sales":escalation_sales,"escalation_loot":escalation_loot,
             "ratting_isk":ratting,"total_isk":total,"ratting_isk_hr":ratting_hr,"total_isk_hr":total_hr,"site_breakdown":site_breakdown}
        rows.append(row)
        total_income+=total;total_ratting+=ratting;total_seconds+=seconds;total_sites+=len(rr)
        if best is None or ratting_hr>best["ratting_isk_hr"]:best=row
    avg_ratting_hr=total_ratting/total_seconds*3600 if total_seconds else 0
    avg_total_hr=total_income/total_seconds*3600 if total_seconds else 0
    points.sort(key=lambda p:(p["session_ended_at"] or "",p["ended_at"] or "",p["run_id"]))
    unassigned_ess=0.0
    for e in unassigned_ess_rows:
        try:edate=parse_iso(e["date"])
        except Exception:continue
        if cutoff<=edate<=now:unassigned_ess+=money(e["amount"])
    outside_sites={"unassigned_ess":unassigned_ess,"siteless_sessions":siteless_sessions,"siteless_isk":siteless_isk}
    def _parts(pts):
        return {"bounty":sum(p["bounty"] for p in pts),"ess":sum(p["ess"] for p in pts),
                "loot":sum(p["loot"] for p in pts),"salvage":sum(p["salvage"] for p in pts),
                "rare":sum(p["rare"] for p in pts),"escalation":sum(p["escalation"] for p in pts),
                "total_isk":sum(p["total"] for p in pts),"seconds":sum(p["seconds"] for p in pts),
                "sites":len(pts),"provisional":sum(1 for p in pts if p["provisional"])}
    def _type_entry(name,pts):
        confirmed=[p for p in pts if not p["pending"] and p["seconds"]>0]
        inc=sum(p["income"] for p in confirmed);secs=sum(p["seconds"] for p in confirmed)
        best=max(confirmed,key=lambda p:p["income"]/p["seconds"]*3600) if confirmed else None
        return {"anomaly":name,"sites":len(pts),"n":len(pts),"provisional":any(p["provisional"] for p in pts),
                "seconds":sum(p["seconds"] for p in pts),"income":sum(p["income"] for p in pts),
                "isk_hr":(inc/secs*3600) if secs else None,
                "avg_duration":(sum(p["seconds"] for p in pts)/len(pts)) if pts else None,
                "best":{"isk_hr":best["income"]/best["seconds"]*3600,"run_id":best["run_id"],"ended_at":best["ended_at"]} if best else None}
    def _ship_entry(ship_name,pts):
        confirmed=[p for p in pts if not p["pending"] and p["seconds"]>0]
        inc=sum(p["income"] for p in confirmed);secs=sum(p["seconds"] for p in confirmed)
        type_groups={}
        for p in pts:
            if not p["anomaly"]:continue
            type_groups.setdefault(p["anomaly"],[]).append(p)
        return {"ship":ship_name,"n":len(pts),"sites":len(pts),"provisional":any(p["provisional"] for p in pts),
                "seconds":sum(p["seconds"] for p in pts),"income":sum(p["income"] for p in pts),
                "isk_hr":(inc/secs*3600) if secs else None,
                "types":[_type_entry(name,g) for name,g in sorted(type_groups.items())]}
    ship_groups={}
    for p in points:
        if not p["ship"]:continue
        key=p["ship"].casefold()
        ship_groups.setdefault(key,{"display":p["ship"],"points":[]})["points"].append(p)
    by_ship=[_ship_entry(None,points)]+[_ship_entry(g["display"],g["points"])
             for g in sorted(ship_groups.values(),key=lambda g:g["display"] or "")]
    ship_points=[p for p in points if p["ship"]]
    current_ship=max(ship_points,key=lambda p:(p["ended_at"] or "",p["run_id"]))["ship"] if ship_points else None
    summary={"all":_parts(points),"current_ship":current_ship,"by_ship":by_ship}
    return {"days":days,"rows":rows,"total_isk":total_income,"ratting_isk":total_ratting,
            "avg_ratting_isk_hr":avg_ratting_hr,"avg_total_isk_hr":avg_total_hr,
            "sessions":len(rows),"sites":total_sites,"total_seconds":total_seconds,"best":best,
            "points":points,"recommend_points":recommend_points,"outside_sites":outside_sites,"summary":summary}

def main_hud():
    with db() as c:
        row=c.execute("SELECT ch.name,ch.cache_system_name,ch.cache_region_name,ch.cache_security,ch.cache_affiliation,ch.location_updated_at FROM characters ch JOIN users u ON u.id=ch.user_id AND u.primary_character_id=ch.character_id WHERE ch.user_id=? AND ch.connected=1",(user_id(),)).fetchone()
    if not row:return {"system_name":None,"security_class":None,"affiliation":None}
    sec=row["cache_security"]
    return {"character_name":row["name"],"system_name":row["cache_system_name"],"region_name":row["cache_region_name"],"security":sec,"security_class":("High Sec" if sec>=0.45 else "Low Sec" if sec>0 else "Null Sec") if sec is not None else None,"affiliation":row["cache_affiliation"],"updated_at":row["location_updated_at"]}

def account_site_preferences():
    with db() as c:
        row=c.execute("SELECT favorite_sites_json,last_site,last_participants_json,site_variants_json FROM users WHERE id=?",(user_id(),)).fetchone()
        connected={int(r["character_id"]) for r in c.execute("SELECT character_id FROM characters WHERE user_id=? AND COALESCE(connected,1)=1",(user_id(),))}
    favorites=[]
    last_participants=[]
    last_variants={}
    if row:
        try:
            raw=json.loads(row["favorite_sites_json"] or "[]")
            favorites=[x for x in raw if isinstance(x,str) and x in ANOMALIES]
        except Exception:
            favorites=[]
        try:
            raw=json.loads(row["last_participants_json"] or "[]")
            if isinstance(raw,list):
                for value in raw:
                    try:
                        cid=int(value)
                    except (TypeError,ValueError):
                        continue
                    if cid in connected and cid not in last_participants:
                        last_participants.append(cid)
        except Exception:
            last_participants=[]
        try:
            raw=json.loads(row["site_variants_json"] or "{}")
            if isinstance(raw,dict):
                last_variants={site:variant for site,variant in raw.items()
                               if site in ANOMALIES and isinstance(variant,str) and variant}
        except Exception:
            last_variants={}
    # Keep order stable while discarding stale/duplicate entries.
    favorites=list(dict.fromkeys(favorites))
    last_site=row["last_site"] if row and row["last_site"] in ANOMALIES else None
    return {"favorite_sites":favorites,"last_site":last_site,
            "last_participants":last_participants,"last_variants":last_variants}

async def dashboard_payload():
    with db() as c:
        chars=c.execute(f"SELECT character_id,name,COALESCE(character_role,'alt') AS character_role FROM characters WHERE characters.user_id={user_id()} AND COALESCE(connected,1)=1 ORDER BY CASE WHEN character_role='main' THEN 0 ELSE 1 END, connected_at").fetchall()
        ar=c.execute(f"SELECT * FROM runs WHERE runs.user_id={user_id()} AND status='active' ORDER BY id DESC LIMIT 1").fetchone()
        recent=c.execute(f"SELECT * FROM runs WHERE runs.user_id={user_id()} AND status='complete' ORDER BY id DESC LIMIT 12").fetchall()
        ses=active_session(c); sr=c.execute(f"SELECT * FROM runs WHERE runs.user_id={user_id()} AND session_id=? ORDER BY id",(ses["id"],)).fetchall() if ses else []
    characters=[{"id":x["character_id"],"name":x["name"],"role":x["character_role"] or "alt","portrait":f"https://images.evetech.net/characters/{x['character_id']}/portrait?size=64"} for x in chars]
    today=utcnow().date()
    stats={"today_isk":0,"today_sites":0,"today_seconds":0,"today_ess":0,"today_pending_runs":0}

    # "Today's" wallet cards are direct ESI day totals across every currently
    # connected character. They intentionally do not depend on tracker runs,
    # participant attribution, sessions, or ESS auto-matching.
    with db() as c:
        wallet_today=c.execute(f"""SELECT w.character_id,w.date,w.amount,w.ref_type
                                  FROM wallet_entries w
                                  INNER JOIN characters ch ON ch.character_id=w.character_id
                                  WHERE w.user_id={user_id()} AND w.amount>0""").fetchall()
    for w in wallet_today:
        try:
            if parse_iso(w["date"]).date()!=today:continue
        except Exception:
            continue
        ref=(w["ref_type"] or "").lower()
        if ref=="bounty_prizes":
            stats["today_isk"]+=money(w["amount"])
        if "ess" in ref:
            stats["today_ess"]+=money(w["amount"])

    # Site count/time and Bounty ISK/hr remain tracker-performance metrics.
    # They use reconciled run bounty so unrelated wallet activity cannot
    # inflate the measured ratting efficiency.
    tracked_today_bounty=0.0
    with db() as c:
        completed=c.execute(f"SELECT * FROM runs WHERE runs.user_id={user_id()} AND status='complete' AND ended_at IS NOT NULL").fetchall()
    for r in completed:
        if r["ended_at"] and parse_iso(r["ended_at"]).date()==today:
            e=enrich(r)
            tracked_today_bounty+=money(r["combined_bounty"])
            stats["today_sites"]+=1
            if not r["esi_synced_at"]:stats["today_pending_runs"]+=1
            stats["today_seconds"]+=e["duration_seconds"]
    stats["avg_isk_hr"]=tracked_today_bounty/stats["today_seconds"]*3600 if stats["today_seconds"] else 0
    si=None
    if ses:
        done=[r for r in sr if r["status"]=="complete"]
        si={"id":ses["id"],"sites":len(done),"bounty":sum(money(r["combined_bounty"]) for r in done),"run_loot":sum(money(r["loot_value"]) for r in done),"run_salvage":sum(money(r["salvage_value"]) for r in done)}
    with db() as c:
        pending_esi=c.execute(f"SELECT COUNT(*) AS n FROM runs WHERE runs.user_id={user_id()} AND status='complete' AND esi_synced_at IS NULL").fetchone()["n"]
        last_sync=c.execute(f"SELECT MAX(last_esi_sync) AS t FROM characters WHERE characters.user_id={user_id()} AND COALESCE(connected,1)=1").fetchone()["t"]
        sync_state=c.execute(f"SELECT * FROM account_sync_state WHERE user_id={user_id()}").fetchone()
    esi_state={"pending_runs":pending_esi,"last_sync":last_sync,"interval_minutes":AUTO_SYNC_INTERVAL_SECONDS//60,"configured":bool(CLIENT_ID),"connected_characters":len(characters)}
    if sync_state:esi_state.update({k:sync_state[k] for k in ["last_attempt","last_success","last_error","next_check"]})
    prefs=account_site_preferences()
    return {"characters":characters,"active":enrich(ar) if ar else None,"recent":[enrich(r) for r in recent],"stats":stats,"session":si,"anomalies":ANOMALIES,"esi":esi_state,"hud":main_hud(),**prefs}

def open_session_banner():
    """Newest open session for the Dashboard banner (same row the end endpoint closes), or None."""
    with db() as c:
        ses=active_session(c)
        if not ses:return None
        sid=ses["id"]
        done=c.execute(f"SELECT loot_value,salvage_value FROM runs WHERE runs.user_id={user_id()} AND session_id=? AND status='complete'",(sid,)).fetchall()
        ar=c.execute(f"SELECT anomaly,variant,paused_at FROM runs WHERE runs.user_id={user_id()} AND session_id=? AND status='active' ORDER BY id DESC LIMIT 1",(sid,)).fetchone()
        n=c.execute(f"SELECT COUNT(*) AS n FROM sessions WHERE sessions.user_id={user_id()} AND status='active'").fetchone()["n"]
    return {"id":sid,"started_at":ses["started_at"],"sites":len(done),"run_loot":sum(money(r["loot_value"]) for r in done),"run_salvage":sum(money(r["salvage_value"]) for r in done),
            "active":{"anomaly":ar["anomaly"],"variant":ar["variant"],"is_paused":bool(ar["paused_at"])} if ar else None,"open_count":int(n)}

@app.get("/",response_class=HTMLResponse)
async def home(request:Request):
    # Old bookmark: constant target, nothing from the request is copied into Location.
    if request.query_params.get("view")=="settings":return RedirectResponse("/settings",302)
    # days is read leniently: only a literal 7 selects the 7-day view, anything else is 30 (never a 422 on the start page).
    perf=session_performance(7 if request.query_params.get("days")=="7" else 30)
    with db() as c:
        dash_runs=c.execute(f"SELECT * FROM runs WHERE runs.user_id={user_id()}").fetchall()
    boot={"page":"dashboard","perf":perf,"anomalies":ANOMALIES,"version":APP_VERSION,"open_session":open_session_banner(),
          "own_ship_sites":ship_site_performance(perf["days"],runs=dash_runs),"corp_feature_enabled":CORP_SHARING_ENABLED,
          "escalation_by_site":progression_luck_stats(perf["days"],runs=dash_runs)["by_site"]}
    return templates.TemplateResponse(request=request,name="react.html",context={"boot":{**boot,"account":accounts.bootstrap(request)},"title":"Dashboard"})

@app.get("/tracker",response_class=HTMLResponse)
async def tracker_page(request:Request):
    payload=await dashboard_payload()
    boot={"page":"tracker","data":payload,"config_ok":bool(CLIENT_ID),"version":APP_VERSION}
    return templates.TemplateResponse(request=request,name="react.html",context={"boot":{**boot,"account":accounts.bootstrap(request)},"title":"Tracker"})

@app.get("/settings",response_class=HTMLResponse)
async def settings_page(request:Request):
    payload=await dashboard_payload()
    boot={"page":"settings","data":payload,"config_ok":bool(CLIENT_ID),"version":APP_VERSION}
    return templates.TemplateResponse(request=request,name="react.html",context={"boot":{**boot,"account":accounts.bootstrap(request)},"title":"Settings"})

@app.get("/settings/corp-sharing",response_class=HTMLResponse)
async def settings_corp_sharing_page(request:Request):
    return await settings_page(request)

@app.get("/dashboard",response_class=HTMLResponse)
async def dashboard_page(request:Request):
    # Dashboard moved to /; constant Locations like /corp, only a literal days=7 is kept.
    return RedirectResponse("/?days=7" if request.query_params.get("days")=="7" else "/",302)

@app.post("/api/preferences/favorite-site")
async def api_favorite_site(request:Request):
    body=await request.json()
    anomaly=str(body.get("anomaly") or "")
    favorite=bool(body.get("favorite"))
    if anomaly not in ANOMALIES:
        return JSONResponse({"ok":False,"error":"Unknown site."},400)
    with db() as c:
        row=c.execute("SELECT favorite_sites_json FROM users WHERE id=?",(user_id(),)).fetchone()
        try:
            favorites=json.loads(row["favorite_sites_json"] or "[]") if row else []
        except Exception:
            favorites=[]
        favorites=[x for x in favorites if isinstance(x,str) and x in ANOMALIES and x!=anomaly]
        if favorite:
            favorites.append(anomaly)
        favorites=list(dict.fromkeys(favorites))
        c.execute("UPDATE users SET favorite_sites_json=? WHERE id=?",
                  (json.dumps(favorites,separators=(",",":")),user_id()))
    return JSONResponse({"ok":True,"favorite_sites":favorites})

@app.post("/api/character/{cid}/main")
async def api_set_main_character(cid:int):
    with db() as c:
        if not c.execute(f"SELECT 1 FROM characters WHERE characters.user_id={user_id()} AND character_id=? AND COALESCE(connected,1)=1",(cid,)).fetchone():
            return JSONResponse({"ok":False,"error":"Connected character not found."},404)
        c.execute(f"UPDATE characters SET character_role='alt' WHERE characters.user_id={user_id()} AND COALESCE(connected,1)=1")
        c.execute(f"UPDATE characters SET character_role='main' WHERE characters.user_id={user_id()} AND character_id=?",(cid,))
        c.execute("UPDATE users SET primary_character_id=? WHERE id=?",(cid,user_id()))
    return JSONResponse({"ok":True})

@app.delete("/api/character/{cid}")
async def api_remove_character(cid:int):
    """Disconnect a character while preserving every historical record."""
    with db() as c:
        row=c.execute(f"SELECT character_id,name,COALESCE(character_role,'alt') AS character_role FROM characters WHERE characters.user_id={user_id()} AND character_id=? AND COALESCE(connected,1)=1",(cid,)).fetchone()
        if not row:
            return JSONResponse({"ok":False,"error":"Connected character not found."},404)
        for active in c.execute(f"SELECT id,participants_json FROM runs WHERE runs.user_id={user_id()} AND status='active'").fetchall():
            try:pids=[int(x) for x in json.loads(active["participants_json"] or "[]")]
            except Exception:pids=[]
            if cid in pids:
                return JSONResponse({"ok":False,"error":"Complete or cancel the active site before removing this character."},409)
        others=c.execute(f"SELECT character_id,name FROM characters WHERE characters.user_id={user_id()} AND character_id<>? AND COALESCE(connected,1)=1 ORDER BY connected_at",(cid,)).fetchall()
        if row["character_role"]=="main" and others:
            return JSONResponse({"ok":False,"error":"Set another connected character as Main before removing the current Main character.","requires_new_main":True,"alternatives":[dict(x) for x in others]},409)
        c.execute(f"UPDATE characters SET connected=0,character_role='alt',access_token='',refresh_token='',expires_at=0,share_corp_stats=0,share_corp_fits=0,share_corp_fits_version=0 WHERE characters.user_id={user_id()} AND character_id=?",(cid,))
    return JSONResponse({"ok":True,"character_id":cid})

@app.get("/api/dashboard")
async def api_dashboard(): return JSONResponse(await dashboard_payload())

@app.get("/login")
async def login(request:Request):
    return await accounts.begin(request)

@app.post("/connect")
async def connect_character(request:Request):
    return await accounts.begin(request,"connect")

@app.get("/callback")
async def callback(request:Request,code:str="",state:str=""):
    response=await accounts.callback(request,code,state)
    context=account_context.set(int(request.state.authenticated_user))
    try:
        await sync_character(request.state.authenticated_character)
    except Exception:
        with db() as c:
            c.execute("UPDATE account_sync_state SET last_error=? WHERE user_id=?",("Initial ESI sync unavailable. Try Sync ESI again.",user_id()))
    finally:
        account_context.reset(context)
    return response

async def run_esi_sync(source="manual"):
    attempt=iso()
    next_check=iso(utcnow()+timedelta(seconds=AUTO_SYNC_INTERVAL_SECONDS))
    with db() as c:
        c.execute(f"UPDATE account_sync_state SET last_attempt=?,next_check=? WHERE user_id={user_id()}",(attempt,next_check))
        ids=[x["character_id"] for x in c.execute(f"SELECT character_id FROM characters WHERE characters.user_id={user_id()} AND COALESCE(connected,1)=1")]
    errors=[]
    for cid in ids:
        try:await sync_character(cid)
        except Exception:errors.append("Character sync failed; reconnect the character if this persists.")
    synced=iso()
    if not errors:
        try:reconcile_bounties()
        except Exception:errors.append("Bounty reconciliation failed.")
    with db() as c:
        if errors:
            c.execute(f"UPDATE account_sync_state SET last_error=? WHERE user_id={user_id()}",("; ".join(errors)[:1000],))
        else:
            c.execute(f"UPDATE account_sync_state SET last_success=?,last_error=NULL WHERE user_id={user_id()}",(synced,))
    return {"ok":not errors,"errors":errors,"source":source}

async def auto_sync_loop():
    await asyncio.sleep(AUTO_SYNC_INITIAL_DELAY_SECONDS)
    while True:
        with db() as c:
            ids=[int(r["id"]) for r in c.execute("SELECT id FROM users")]
        for uid in ids:
            context=account_context.set(uid)
            try:
                await run_esi_sync("auto")
            except Exception:
                with db() as c:
                    c.execute("UPDATE account_sync_state SET last_error=? WHERE user_id=?",("ESI sync failed; reconnect your character if this persists.",uid))
            finally:
                account_context.reset(context)
        await asyncio.sleep(AUTO_SYNC_INTERVAL_SECONDS)

@app.on_event("startup")
async def start_auto_sync():
    app.state.esi_sync_task=asyncio.create_task(auto_sync_loop())

@app.on_event("shutdown")
async def stop_auto_sync():
    task=getattr(app.state,"esi_sync_task",None)
    if task:
        task.cancel()
        try:await task
        except asyncio.CancelledError:pass

@app.post("/api/sync")
async def api_sync():
    result=await run_esi_sync("manual")
    return JSONResponse({**result,"dashboard":await dashboard_payload()})

@app.post("/api/run/start")
async def api_start_run(request:Request):
    body=await request.json(); anomaly=body.get("anomaly",""); variant=body.get("variant",""); pids=[int(x) for x in body.get("participants",[])]; notes=(body.get("notes") or "").strip()
    if anomaly not in ANOMALIES or not pids:return JSONResponse({"ok":False,"error":"Choose an anomaly and at least one participant."},400)
    # Persist run timing on the server clock only. Older clients may still send
    # client_started_at, but browser clock skew must never change stored duration.
    st=iso()
    with db() as c:
        valid={r["character_id"] for r in c.execute("SELECT character_id FROM characters WHERE user_id=? AND COALESCE(connected,1)=1",(user_id(),))}
    if any(cid not in valid for cid in pids):
        return JSONResponse({"ok":False,"error":"Participant not found."},404)
    system,ships=cached_run_context(pids)
    with db() as c:
        if c.execute(f"SELECT 1 FROM runs WHERE runs.user_id={user_id()} AND status='active'").fetchone():return JSONResponse({"ok":False,"error":"A site is already running."},409)
        pref=c.execute("SELECT site_variants_json FROM users WHERE id=?",(user_id(),)).fetchone()
        try:
            site_variants=json.loads(pref["site_variants_json"] or "{}") if pref else {}
        except Exception:
            site_variants={}
        if not isinstance(site_variants,dict):
            site_variants={}
        site_variants={site:value for site,value in site_variants.items()
                       if site in ANOMALIES and isinstance(value,str) and value}
        site_variants[anomaly]=variant or "Default"
        c.execute("UPDATE users SET last_site=?,last_participants_json=?,site_variants_json=? WHERE id=?",
                  (anomaly,json.dumps(list(dict.fromkeys(pids)),separators=(",",":")),
                   json.dumps(site_variants,separators=(",",":")),user_id()))
        sid=ensure_session(c,st)
        rid=(c.execute(f"INSERT INTO runs(user_id,anomaly,variant,started_at,participants_json,notes,status,system_name,ships_json,session_id,esi_synced_at) VALUES({user_id()},?,?,?,?,?,'active',?,?,?,NULL) RETURNING id",(anomaly,variant or None,st,json.dumps(pids),notes,system,json.dumps(ships),sid)).fetchone()["id"] if USE_POSTGRES else c.execute(f"INSERT INTO runs(user_id,anomaly,variant,started_at,participants_json,notes,status,system_name,ships_json,session_id,esi_synced_at) VALUES({user_id()},?,?,?,?,?,'active',?,?,?,NULL)",(anomaly,variant or None,st,json.dumps(pids),notes,system,json.dumps(ships),sid)).lastrowid)
        run=c.execute(f"SELECT * FROM runs WHERE runs.user_id={user_id()} AND id=?",(rid,)).fetchone()
    return JSONResponse({"ok":True,"run":enrich(run),"session_id":sid})


@app.post("/api/run/{rid}/pause")
async def api_toggle_pause(rid:int):
    with db() as c:
        r=c.execute(f"SELECT * FROM runs WHERE runs.user_id={user_id()} AND id=? AND status='active'",(rid,)).fetchone()
        if not r:return JSONResponse({"ok":False,"error":"Active run not found."},404)
        if r["paused_at"]:
            added=max(0,(utcnow()-parse_iso(r["paused_at"])).total_seconds())
            c.execute(f"UPDATE runs SET paused_at=NULL,paused_seconds=COALESCE(paused_seconds,0)+? WHERE runs.user_id={user_id()} AND id=?",(added,rid))
        else:
            c.execute(f"UPDATE runs SET paused_at=? WHERE runs.user_id={user_id()} AND id=?",(iso(),rid))
        updated=c.execute(f"SELECT * FROM runs WHERE runs.user_id={user_id()} AND id=?",(rid,)).fetchone()
    return JSONResponse({"ok":True,"run":enrich(updated)})

@app.post("/api/run/{rid}/prepare-completion")
async def api_prepare_completion(rid:int):
    now=utcnow()
    with db() as c:
        r=c.execute(f"SELECT * FROM runs WHERE runs.user_id={user_id()} AND id=? AND status='active'",(rid,)).fetchone()
        if not r:return JSONResponse({"ok":False,"error":"Active run not found."},404)
        if not r["paused_at"]:
            c.execute(f"UPDATE runs SET paused_at=? WHERE runs.user_id={user_id()} AND id=?",(iso(now),rid))
        prepared=c.execute(f"SELECT * FROM runs WHERE runs.user_id={user_id()} AND id=?",(rid,)).fetchone()
        history=c.execute(f"SELECT * FROM runs WHERE runs.user_id={user_id()} AND anomaly=? AND status='complete' AND ended_at IS NOT NULL",(prepared["anomaly"],)).fetchall()
    # The estimate is advisory: a malformed old row must never block completing a run.
    try:estimate=site_bounty_estimate(history,anomaly=prepared["anomaly"],variant=prepared["variant"],cutoff=now-timedelta(days=SITE_TIME_DAYS),now=now)
    except Exception:estimate=None
    return JSONResponse({"ok":True,"run":enrich(prepared),"escalations":ESCALATIONS.get(prepared["anomaly"],[]),"bounty_pending":True,"estimate":estimate})

@app.post("/api/run/{rid}/cancel-completion")
async def api_cancel_completion(rid:int):
    now=utcnow()
    with db() as c:
        r=c.execute(f"SELECT * FROM runs WHERE runs.user_id={user_id()} AND id=? AND status='active'",(rid,)).fetchone()
        if not r:return JSONResponse({"ok":False,"error":"Active run not found."},404)
        if r["paused_at"]:
            added=max(0,(now-parse_iso(r["paused_at"])).total_seconds())
            c.execute(f"UPDATE runs SET paused_at=NULL,paused_seconds=COALESCE(paused_seconds,0)+? WHERE runs.user_id={user_id()} AND id=?",(added,rid))
        resumed=c.execute(f"SELECT * FROM runs WHERE runs.user_id={user_id()} AND id=?",(rid,)).fetchone()
    return JSONResponse({"ok":True,"run":enrich(resumed)})

@app.post("/api/run/{rid}/complete")
async def api_complete_run(rid:int):
    with db() as c:r=c.execute(f"SELECT * FROM runs WHERE runs.user_id={user_id()} AND id=? AND status='active'",(rid,)).fetchone()
    if not r:return JSONResponse({"ok":False,"error":"Active run not found."},404)
    end=utcnow()
    with db() as c:
        if r["paused_at"]:
            added=max(0,(end-parse_iso(r["paused_at"])).total_seconds())
            c.execute(f"UPDATE runs SET paused_at=NULL,paused_seconds=COALESCE(paused_seconds,0)+? WHERE runs.user_id={user_id()} AND id=?",(added,rid))
        c.execute(f"UPDATE runs SET ended_at=?,status='complete' WHERE runs.user_id={user_id()} AND id=?",(iso(end),rid))
        done=c.execute(f"SELECT * FROM runs WHERE runs.user_id={user_id()} AND id=?",(rid,)).fetchone()
    # Local-first: no ESI/wallet work here. Sync ESI will reconcile later.
    return JSONResponse({"ok":True,"run":enrich(done),"escalations":ESCALATIONS.get(done["anomaly"],[]),"bounty_pending":True})

@app.post("/api/run/{rid}/bonus")
async def api_save_bonus(rid:int,request:Request):
    try:
        b=await request.json()
        # Normalization formerly done in the browser by a legacy script: no escalation name means
        # no status/value; no rare type means no rare name/value. inf/overflow must not poison totals.
        if not isinstance(b,dict):return JSONResponse({"ok":False,"error":"Invalid request body."},400)
        for key,cap in (("escalation_name",120),("escalation_status",120),("rare_spawn_type",120),("rare_spawn_name",120),("notes",2000)):
            v=b.get(key)
            if v is not None and (not isinstance(v,str) or len(v)>cap):return JSONResponse({"ok":False,"error":f"{key} must be text of at most {cap} characters."},400)
        esc_name=(b.get("escalation_name") or "").strip() or None
        escalation_status=(b.get("escalation_status") or None) if esc_name else ""
        esc_value=max(0,money(b.get("escalation_sale_value"))) if esc_name and escalation_status in ("Sold", "Ran Myself") else 0
        rare_type=b.get("rare_spawn_type") or None
        rare_name=(b.get("rare_spawn_name") or "").strip() if rare_type else ""
        rare_value=max(0,money(b.get("rare_spawn_value"))) if rare_type else 0
        for v in (esc_value,rare_value):
            if not math.isfinite(v) or v>1e15:return JSONResponse({"ok":False,"error":"Escalation and rare drop values must be between 0 and 1,000 trillion ISK."},400)
        values=(esc_name,escalation_status,esc_value,rare_type,rare_name or None,rare_value,(b.get("notes") or "").strip())
        # Present-key update: older callers omit these keys and must not zero stored values.
        loot_sets=[];loot_vals=[]
        for key in ("loot_value","salvage_value"):
            if key in b:
                v=max(0,money(b.get(key)))
                # inf/overflow would poison every total for this user (500 on dashboard, run, CSV).
                if not math.isfinite(v) or v>1e15:return JSONResponse({"ok":False,"error":"Loot and salvage values must be between 0 and 1,000 trillion ISK."},400)
                loot_sets.append(f",{key}=?");loot_vals.append(v)
        values=values+tuple(loot_vals)+(rid,)
        last_error=None
        for _ in range(3):
            try:
                with db() as c:
                    exists=c.execute(f"SELECT id FROM runs WHERE runs.user_id={user_id()} AND id=?",(rid,)).fetchone()
                    if not exists:return JSONResponse({"ok":False,"error":"Run not found."},404)
                    c.execute(f"""UPDATE runs SET escalation_name=?,escalation_status=?,escalation_sale_value=?,rare_spawn_type=?,rare_spawn_name=?,rare_spawn_value=?,notes=?{"".join(loot_sets)} WHERE runs.user_id={user_id()} AND id=?""",values)
                return JSONResponse({"ok":True})
            except (sqlite3.OperationalError,psycopg.OperationalError) as e:
                last_error=e
                if USE_POSTGRES or "locked" not in str(e).lower():raise
                time.sleep(.25)
        return JSONResponse({"ok":False,"error":"Database was busy. Please try again."},503)
    except (TypeError,ValueError,OverflowError,AttributeError):
        return JSONResponse({"ok":False,"error":"Invalid values in request."},400)
    except Exception as e:
        return JSONResponse({"ok":False,"error":"Unable to save the run."},500)


def _own_names_by_cid():
    with db() as c:
        rows=c.execute(f"SELECT character_id,name FROM characters WHERE characters.user_id={user_id()} ").fetchall()
    return {r["character_id"]:r["name"] for r in rows}

@app.get("/api/site-times")
async def api_site_times(anomaly:str="",variant:str=""):
    if anomaly not in ANOMALIES or len(variant)>SITE_TIME_VARIANT_MAX:
        return JSONResponse({"ok":False,"error":"Invalid site."},400)
    now=utcnow()
    with db() as c:
        runs=c.execute(f"SELECT * FROM runs WHERE runs.user_id={user_id()} AND anomaly=? AND status='complete' AND ended_at IS NOT NULL",(anomaly,)).fetchall()
    res=site_time_summary(runs,_own_names_by_cid(),anomaly=anomaly,variant=variant,cutoff=now-timedelta(days=SITE_TIME_DAYS),now=now)
    estimate=site_bounty_estimate(runs,anomaly=anomaly,variant=variant,cutoff=now-timedelta(days=SITE_TIME_DAYS),now=now)
    return JSONResponse({"ok":True,"anomaly":anomaly,"variant":variant,"days":SITE_TIME_DAYS,**res,"estimate":estimate})

@app.get("/api/run/{rid}")
async def api_get_run(rid:int):
    with db() as c:r=c.execute(f"SELECT * FROM runs WHERE runs.user_id={user_id()} AND id=?",(rid,)).fetchone()
    if not r:return JSONResponse({"ok":False,"error":"Run not found."},404)
    run_dict=enrich(r)
    pilots=pilot_match(r,_own_names_by_cid())
    return JSONResponse({"ok":True,"run":run_dict,"pilots":pilots,"escalations":ESCALATIONS.get(r["anomaly"],[])})


FIT_LABEL_MAX=80
FIT_EFT_MAX=8000

def _find_ship_entry(by_cid,legacy,names_by_cid,participants_set,cid):
    """What counts as this pilot's existing ship entry: a v2 entry by
    character_id, else a legacy entry matched by name, else (single-pilot,
    single-legacy-entry run) the one legacy entry. Returns (entry_or_None,
    legacy_index_or_None) so a caller can remove it from `legacy` by index
    rather than by equality (two legacy entries can have identical content)."""
    existing=by_cid.get(cid)
    if existing is not None:return existing,None
    nm=names_by_cid.get(cid)
    if nm:
        for i,e in enumerate(legacy):
            if e.get("character")==nm:return e,i
    if len(participants_set)==1 and len(legacy)==1:
        return legacy[0],0
    return None,None

def _apply_ship_entry_update(by_cid,legacy,names_by_cid,participants_set,cid,mutate):
    existing,legacy_idx=_find_ship_entry(by_cid,legacy,names_by_cid,participants_set,cid)
    if legacy_idx is not None:legacy.pop(legacy_idx)
    base=dict(existing) if existing else {"character_id":cid,"character":names_by_cid.get(cid),"ship_type_id":None,"ship":None,"ship_source":None,"fit_label":None,"fit_eft":None}
    base["character_id"]=cid
    if names_by_cid.get(cid):base["character"]=names_by_cid.get(cid)
    mutate(base)
    by_cid[cid]=base
    return base

@app.post("/api/run/{rid}/ships")
async def api_override_ships(rid:int,request:Request):
    with db() as c:run=c.execute(f"SELECT * FROM runs WHERE runs.user_id={user_id()} AND id=?",(rid,)).fetchone()
    if not run:return JSONResponse({"ok":False,"error":"Run not found."},404)
    body=await request.json()
    pilots_in=body.get("pilots")
    if not isinstance(pilots_in,list) or not (1<=len(pilots_in)<=10):
        return JSONResponse({"ok":False,"error":"Provide 1-10 pilots."},400)
    try:participants=set(json.loads(run["participants_json"]))
    except Exception:participants=set()

    parsed=[]
    for p in pilots_in:
        if not isinstance(p,dict):return JSONResponse({"ok":False,"error":"Invalid pilot entry."},400)
        try:cid=int(p.get("character_id"))
        except Exception:return JSONResponse({"ok":False,"error":"Invalid character_id."},400)
        if cid not in participants:return JSONResponse({"ok":False,"error":"Not a participant."},400)
        entry={"character_id":cid}
        if "ship_name" in p:
            raw=p.get("ship_name")
            if raw is not None and not isinstance(raw,str):return JSONResponse({"ok":False,"error":"Invalid ship_name."},400)
            s=(raw or "").strip()
            if not s:
                entry["ship_name"]=None
            else:
                if len(s)>100 or _CONTROL_CHAR_RE.search(s) or _has_unwanted_chars(s):return JSONResponse({"ok":False,"error":"Invalid ship name."},400)
                entry["ship_name"]=s
        if "fit_label" in p:
            raw=p.get("fit_label")
            if raw is not None and not isinstance(raw,str):return JSONResponse({"ok":False,"error":"Invalid fit_label."},400)
            s=_strip_unwanted_chars(_CONTROL_CHAR_RE.sub("",(raw or "").strip()))
            if len(s)>FIT_LABEL_MAX:return JSONResponse({"ok":False,"error":"fit_label too long."},400)
            entry["fit_label"]=s or None
        if "fit_eft" in p:
            raw=p.get("fit_eft")
            if raw is not None and not isinstance(raw,str):return JSONResponse({"ok":False,"error":"Invalid fit_eft."},400)
            s=(raw or "").strip()
            if len(s)>FIT_EFT_MAX:return JSONResponse({"ok":False,"error":"fit_eft too long."},400)
            entry["fit_eft"]=s or None
        parsed.append(entry)

    resolved={}
    for entry in parsed:
        if entry.get("ship_name"):
            try:
                tid,nm=await resolve_ship_name(entry["ship_name"])
            except ShipNameError as e:
                return JSONResponse({"ok":False,"error":e.message},e.status)
            resolved[entry["character_id"]]=(tid,nm)

    with db() as c:
        row=c.execute(f"SELECT ships_json FROM runs WHERE runs.user_id={user_id()} AND id=?",(rid,)).fetchone()
        if not row:return JSONResponse({"ok":False,"error":"Run not found."},404)
        entries=normalize_run_ships(row["ships_json"])
        by_cid={e["character_id"]:e for e in entries if e.get("character_id") is not None}
        legacy=[e for e in entries if e.get("character_id") is None]
        names_by_cid={cr["character_id"]:cr["name"] for cr in c.execute(f"SELECT character_id,name FROM characters WHERE characters.user_id={user_id()} ").fetchall()}

        for entry in parsed:
            cid=entry["character_id"]
            def mutate(base,entry=entry):
                changed_ship=False
                if "ship_name" in entry:
                    if entry["ship_name"] is None:
                        if base.get("ship_type_id") or base.get("ship"):changed_ship=True
                        base["ship_type_id"]=None;base["ship"]=None
                    else:
                        tid,nm=resolved[cid]
                        base["ship_type_id"]=tid;base["ship"]=nm;changed_ship=True
                if changed_ship:base["ship_source"]="manual"
                if "fit_label" in entry:base["fit_label"]=entry["fit_label"]
                if "fit_eft" in entry:base["fit_eft"]=entry["fit_eft"]
            base=_apply_ship_entry_update(by_cid,legacy,names_by_cid,participants,cid,mutate)

            if ("fit_label" in entry or "fit_eft" in entry) and (base.get("fit_label") or base.get("fit_eft")):
                sk=ship_key(base.get("ship_type_id"),base.get("ship"))
                if sk:
                    fr=c.execute(f"SELECT remembered_fits_json FROM characters WHERE characters.user_id={user_id()} AND character_id=?",(cid,)).fetchone()
                    try:fits=json.loads(fr["remembered_fits_json"]) if fr and fr["remembered_fits_json"] else {}
                    except Exception:fits={}
                    if not isinstance(fits,dict):fits={}
                    fits.pop(sk,None)
                    fits[sk]={"fit_label":base.get("fit_label"),"fit_eft":base.get("fit_eft")}
                    if len(fits)>20:
                        fits.pop(next(iter(fits)))
                    c.execute(f"UPDATE characters SET remembered_fits_json=? WHERE characters.user_id={user_id()} AND character_id=?",(json.dumps(fits),cid))

        new_entries=list(by_cid.values())+legacy
        c.execute(f"UPDATE runs SET ships_json=? WHERE runs.user_id={user_id()} AND id=?",(json.dumps(new_entries),rid))
        run=c.execute(f"SELECT * FROM runs WHERE runs.user_id={user_id()} AND id=?",(rid,)).fetchone()
        run_dict=enrich(run)
        pilots=pilot_match(run,names_by_cid)
    return JSONResponse({"ok":True,"run":run_dict,"pilots":pilots})


@app.post("/api/run/{rid}/ships/detect")
async def api_detect_ships(rid:int):
    with db() as c:run=c.execute(f"SELECT * FROM runs WHERE runs.user_id={user_id()} AND id=? AND status='active'",(rid,)).fetchone()
    if not run:return JSONResponse({"ok":False,"error":"Active run not found."},404)
    if not ESI_SHIP_DETECT:
        return JSONResponse({"ok":True,"detected":False})

    try:participants=json.loads(run["participants_json"])
    except Exception:participants=[]
    with db() as c:
        valid_cids=[r["character_id"] for r in c.execute(f"SELECT character_id FROM characters WHERE characters.user_id={user_id()} AND character_id IN ({','.join('?'*len(participants))})",participants).fetchall()] if participants else []

    async def detect_one(cid):
        try:
            crow=await row_char(cid)
            if not crow:return cid,None
            tok=await refresh(crow)
            sh=await esi_get(f"/characters/{cid}/ship/",tok)
            tid=sh.get("ship_type_id")
            if not tid:return cid,None
            nm=await type_name(tid)
            return cid,(tid,nm)
        except Exception:
            return cid,None

    try:
        results=await asyncio.wait_for(asyncio.gather(*[detect_one(cid) for cid in valid_cids]),timeout=8)
    except asyncio.TimeoutError:
        results=[]

    detected_any=False
    with db() as c:
        row=c.execute(f"SELECT ships_json,participants_json FROM runs WHERE runs.user_id={user_id()} AND id=? AND status='active'",(rid,)).fetchone()
        if not row:return JSONResponse({"ok":False,"error":"Active run not found."},404)
        entries=normalize_run_ships(row["ships_json"])
        by_cid={e["character_id"]:e for e in entries if e.get("character_id") is not None}
        legacy=[e for e in entries if e.get("character_id") is None]
        char_rows=c.execute(f"SELECT character_id,name,remembered_fits_json FROM characters WHERE characters.user_id={user_id()} ").fetchall()
        names_by_cid={cr["character_id"]:cr["name"] for cr in char_rows}
        fits_by_cid={cr["character_id"]:cr["remembered_fits_json"] for cr in char_rows}
        try:participants_set=set(json.loads(row["participants_json"]))
        except Exception:participants_set=set()

        for cid,result in results:
            if result is None:continue
            tid,nm=result
            existing,_=_find_ship_entry(by_cid,legacy,names_by_cid,participants_set,cid)
            if existing and existing.get("ship_source")=="manual":
                continue
            def mutate(base,tid=tid,nm=nm,cid=cid,fits_by_cid=fits_by_cid):
                base["ship_type_id"]=tid;base["ship"]=nm;base["ship_source"]="esi"
                if not base.get("fit_label") and not base.get("fit_eft"):
                    try:fits=json.loads(fits_by_cid.get(cid) or "{}")
                    except Exception:fits={}
                    fit=fits.get(ship_key(tid,nm)) if isinstance(fits,dict) else None
                    if isinstance(fit,dict):
                        base["fit_label"]=fit.get("fit_label");base["fit_eft"]=fit.get("fit_eft")
            _apply_ship_entry_update(by_cid,legacy,names_by_cid,participants_set,cid,mutate)
            detected_any=True
            c.execute(f"UPDATE characters SET cache_ship_type_id=?,cache_ship_name=? WHERE characters.user_id={user_id()} AND character_id=?",(tid,nm,cid))

        new_entries=list(by_cid.values())+legacy
        c.execute(f"UPDATE runs SET ships_json=? WHERE runs.user_id={user_id()} AND id=?",(json.dumps(new_entries),rid))
    return JSONResponse({"ok":True,"detected":detected_any})


@app.get("/api/ships/known")
async def api_known_ships():
    with db() as c:
        run_rows=c.execute(f"SELECT ships_json FROM runs WHERE runs.user_id={user_id()} ").fetchall()
        char_rows=c.execute(f"SELECT cache_ship_type_id,cache_ship_name FROM characters WHERE characters.user_id={user_id()} ").fetchall()
    seen={}
    for rr in run_rows:
        for e in normalize_run_ships(rr["ships_json"]):
            if e.get("ship_type_id") or e.get("ship"):
                k=ship_key(e.get("ship_type_id"),e.get("ship"))
                if k and k not in seen:
                    seen[k]={"ship_type_id":e.get("ship_type_id"),"ship":e.get("ship")}
    for cr in char_rows:
        if cr["cache_ship_type_id"] or cr["cache_ship_name"]:
            k=ship_key(cr["cache_ship_type_id"],cr["cache_ship_name"])
            if k and k not in seen:
                seen[k]={"ship_type_id":cr["cache_ship_type_id"],"ship":cr["cache_ship_name"]}
    ships=sorted(seen.values(),key=lambda x:(x["ship"] or ""))[:200]
    return JSONResponse({"ok":True,"ships":ships})

@app.delete("/api/run/{rid}")
async def api_delete_run(rid:int):
    for attempt in range(3):
        try:
            with db() as c:
                r=c.execute(f"SELECT id FROM runs WHERE runs.user_id={user_id()} AND id=?",(rid,)).fetchone()
                if not r:return JSONResponse({"ok":False,"error":"Run not found."},404)
                c.execute(f"DELETE FROM runs WHERE runs.user_id={user_id()} AND id=?",(rid,))
            return JSONResponse({"ok":True})
        except (sqlite3.OperationalError,psycopg.OperationalError) as e:
            if USE_POSTGRES or "locked" not in str(e).lower():raise
            if attempt==2:return JSONResponse({"ok":False,"error":"Database is busy with an ESI update. Try again in a moment."},503)
            await asyncio.sleep(.15)

def session_values(b):
    """Validate the money and notes of a session body. Returns (loot,salvage,notes,None) or (..., error response).
    Like /api/run/{rid}/bonus, but stricter: the raw value is checked (abs) before the zero clamp so -1e999 and NaN are rejected too."""
    if not isinstance(b,dict):return 0,0,"",JSONResponse({"ok":False,"error":"Invalid request body."},400)
    notes=b.get("notes")
    if notes is not None:
        # NUL and lone surrogates make the DB driver raise (500); same 2000 cap as /bonus.
        try:ok=isinstance(notes,str) and len(notes)<=2000 and "\x00" not in notes and notes.encode("utf-8") is not None
        except UnicodeEncodeError:ok=False
        if not ok:return 0,0,"",JSONResponse({"ok":False,"error":"notes must be text of at most 2000 characters."},400)
    out=[]
    for key in ("loot_value","salvage_value"):
        try:v=money(b.get(key))
        except (TypeError,ValueError,OverflowError):return 0,0,"",JSONResponse({"ok":False,"error":"Loot and salvage values must be numbers."},400)
        # inf/overflow would poison every total for this user (500 on dashboard, run, CSV).
        if not math.isfinite(v) or abs(v)>1e15:return 0,0,"",JSONResponse({"ok":False,"error":"Loot and salvage values must be between 0 and 1,000 trillion ISK."},400)
        out.append(max(0,v))
    return out[0],out[1],(notes or "").strip(),None

async def session_body(request:Request):
    try:return await request.json()
    except (ValueError,RecursionError):return None

@app.post("/api/session/end")
async def api_end_session(request:Request):
    b=await session_body(request)
    loot,salvage,notes,err=session_values(b)
    if err:return err
    want=b.get("session_id")
    if want is not None and (type(want) is not int):return JSONResponse({"ok":False,"error":"session_id must be a whole number."},400)
    with db() as c:
        s=active_session(c)
        if not s:return JSONResponse({"ok":False,"error":"No active session."},404)
        if want is not None and want!=s["id"]:return JSONResponse({"ok":False,"error":"This session is no longer open. Reload the page."},409)
        if c.execute(f"SELECT 1 FROM runs WHERE runs.user_id={user_id()} AND session_id=? AND status='active'",(s["id"],)).fetchone():
            return JSONResponse({"ok":False,"error":"Complete the active site before ending this session."},409)
        last=c.execute(f"SELECT ended_at FROM runs WHERE runs.user_id={user_id()} AND session_id=? AND status='complete' ORDER BY ended_at DESC LIMIT 1",(s["id"],)).fetchone()
        end=last["ended_at"] if last else iso()
        c.execute(f"UPDATE sessions SET ended_at=?,status='complete',loot_value=?,salvage_value=?,notes=? WHERE sessions.user_id={user_id()} AND id=?",(end,loot,salvage,notes,s["id"]))
        match_open_ess(c)
    return JSONResponse({"ok":True})

@app.get("/api/session/{sid}")
async def api_get_session(sid:int):
    if not 0<sid<2**63:return JSONResponse({"ok":False,"error":"Session not found."},404)
    with db() as c:s=c.execute(f"SELECT * FROM sessions WHERE sessions.user_id={user_id()} AND id=?",(sid,)).fetchone()
    if not s:return JSONResponse({"ok":False,"error":"Session not found."},404)
    return JSONResponse({"ok":True,"session":dict(s)})

@app.post("/api/session/{sid}")
async def api_update_session(sid:int,request:Request):
    b=await session_body(request)
    loot,salvage,notes,err=session_values(b)
    if err:return err
    if not 0<sid<2**63:return JSONResponse({"ok":False,"error":"Session not found."},404)
    with db() as c:
        if not c.execute(f"SELECT id FROM sessions WHERE sessions.user_id={user_id()} AND id=?",(sid,)).fetchone():
            return JSONResponse({"ok":False,"error":"Session not found."},404)
        c.execute(f"UPDATE sessions SET loot_value=?,salvage_value=?,notes=? WHERE sessions.user_id={user_id()} AND id=?",
                  (loot,salvage,notes,sid))
    return JSONResponse({"ok":True})

@app.delete("/api/session/{sid}")
async def api_delete_session(sid:int):
    for attempt in range(3):
        try:
            with db() as c:
                if not c.execute("SELECT 1 FROM sessions WHERE id=? AND user_id=?",(sid,user_id())).fetchone():
                    return JSONResponse({"ok":False,"error":"Session not found."},404)
                c.execute(f"UPDATE ess_events SET session_id=NULL,match_status='unassigned' WHERE ess_events.user_id={user_id()} AND session_id=?",(sid,))
                c.execute(f"DELETE FROM runs WHERE runs.user_id={user_id()} AND session_id=?",(sid,))
                c.execute(f"DELETE FROM sessions WHERE sessions.user_id={user_id()} AND id=?",(sid,))
            return JSONResponse({"ok":True})
        except (sqlite3.OperationalError,psycopg.OperationalError) as e:
            if USE_POSTGRES or "locked" not in str(e).lower():raise
            if attempt==2:return JSONResponse({"ok":False,"error":"Database is busy with an ESI update. Try again in a moment."},503)
            await asyncio.sleep(.15)

def progression_luck_stats(days=30,*,runs=None):
    """runs: pre-fetched `SELECT * FROM runs WHERE user_id=...` rows (e.g. shared
    with ship_site_performance in the `/` boot) to avoid a second full scan."""
    days=30 if days==30 else 7 if days==7 else 30
    now=utcnow();cutoff=now-timedelta(days=days)
    if runs is None:
        with db() as c:
            runs=c.execute(f"SELECT * FROM runs WHERE runs.user_id={user_id()}").fetchall()
    rows=[r for r in runs if r["status"]=="complete" and r["ended_at"]]
    active=[]
    for r in rows:
        try:end=parse_iso(r["ended_at"])
        except Exception:continue
        if cutoff<=end<=now:active.append(r)
    sites=len(active);escalations=[r for r in active if (r["escalation_name"] or "").strip()]
    esc_counts={}
    for r in escalations:
        n=(r["escalation_name"] or "Unknown").strip();esc_counts[n]=esc_counts.get(n,0)+1
    most_common=max(esc_counts.items(),key=lambda x:(x[1],x[0]))[0] if esc_counts else None
    rare=[r for r in active if (r["rare_spawn_type"] or "").strip()];breakdown={"Commander":0,"Dreadnought":0,"Titan":0,"Other":0}
    for r in rare:
        kind=(r["rare_spawn_type"] or "Other").strip();breakdown[kind if kind in breakdown else "Other"]+=1
    by_site={}
    for r in active:
        name=(r["anomaly"] or "Other").strip() or "Other"
        g=by_site.setdefault(name,{"runs":0,"escalations":0,"offered":name in ESCALATIONS})
        g["runs"]+=1
        if (r["escalation_name"] or "").strip():g["escalations"]+=1
    return {"days":days,"sites":sites,"escalations":{"total":len(escalations),"rate":(len(escalations)/sites*100 if sites else 0),"most_common":most_common},"rare_spawns":{"total":len(rare),"rate":(len(rare)/sites*100 if sites else 0),"breakdown":breakdown,"loot_value":sum(money(r["rare_spawn_value"]) for r in rare)},"by_site":by_site}

def _ship_stats_runs(days,runs,names_by_cid):
    """Fetches runs/characters once so progression_page can share them across
    ship_performance/ship_site_performance/ship_coverage instead of each
    re-querying and re-deriving pilot entries from scratch."""
    days=30 if days==30 else 7 if days==7 else 30
    now=utcnow();cutoff=now-timedelta(days=days)
    if runs is None:
        with db() as c:
            runs=c.execute(f"SELECT * FROM runs WHERE runs.user_id={user_id()} ").fetchall()
    if names_by_cid is None:names_by_cid=_own_names_by_cid()
    return runs,names_by_cid,cutoff,now

def ship_performance(days=30,*,runs=None,names_by_cid=None):
    runs,names_by_cid,cutoff,now=_ship_stats_runs(days,runs,names_by_cid)
    entries=[e for e in pilot_run_entries(runs,names_by_cid,cutoff=cutoff,now=now) if e.get("ship_key")]
    groups=aggregate_pilot_entries(entries,lambda e:(e["ship_key"],e.get("fit_label")))
    ship_by_key={e["ship_key"]:e["ship"] for e in entries}
    out=[{**g,"ship_key":k[0],"ship":ship_by_key.get(k[0]),"fit_label":k[1]} for k,g in groups.items()]
    return sorted(out,key=lambda x:(-x["avg_isk_hr"],x["ship"] or ""))

def ship_site_performance(days=30,*,runs=None,names_by_cid=None):
    runs,names_by_cid,cutoff,now=_ship_stats_runs(days,runs,names_by_cid)
    entries=[e for e in pilot_run_entries(runs,names_by_cid,cutoff=cutoff,now=now) if e.get("ship_key")]
    groups=aggregate_pilot_entries(entries,lambda e:(e["ship_key"],e["anomaly"]))
    ship_by_key={e["ship_key"]:e["ship"] for e in entries}
    out=[{**g,"ship_key":k[0],"ship":ship_by_key.get(k[0]),"anomaly":k[1]} for k,g in groups.items()]
    return sorted(out,key=lambda x:(-x["avg_isk_hr"],x["ship"] or "",x["anomaly"] or ""))

def fit_site_performance(days=30,*,runs=None,names_by_cid=None):
    runs,names_by_cid,cutoff,now=_ship_stats_runs(days,runs,names_by_cid)
    entries=[e for e in pilot_run_entries(runs,names_by_cid,cutoff=cutoff,now=now) if e.get("ship_key")]
    groups=aggregate_pilot_entries(entries,lambda e:(e["ship_key"],e.get("fit_label"),e["anomaly"]))
    ship_info={e["ship_key"]:(e.get("ship"),e.get("ship_type_id")) for e in entries}
    out=[{"ship_key":k[0],"ship_type_id":ship_info[k[0]][1],"ship":ship_info[k[0]][0],"fit_label":k[1],"anomaly":k[2],
          "runs":g["runs"],"pilots":g["pilots"],"avg_duration":g["avg_duration"],"avg_isk":g["avg_isk"],"avg_isk_hr":g["avg_isk_hr"],
          "best_isk_hr":g["best_isk_hr"]} for k,g in groups.items()]
    return sorted(out,key=lambda x:(x["anomaly"] or "",-x["avg_isk_hr"],x["ship"] or "",x["fit_label"] or ""))

def ship_coverage(days=30,*,runs=None,names_by_cid=None):
    runs,names_by_cid,cutoff,now=_ship_stats_runs(days,runs,names_by_cid)
    entries=list(pilot_run_entries(runs,names_by_cid,cutoff=cutoff,now=now))
    all_entries=list(pilot_run_entries(runs,names_by_cid,cutoff=cutoff,now=now,include_pending=True))
    with_ship=sum(1 for e in entries if e.get("ship_key"))
    pending=len(all_entries)-len(entries)
    return {"entries":len(entries),"with_ship":with_ship,"pending":pending}

async def connected_characters_boot():
    with db() as c:chars=c.execute(f"SELECT character_id,name,COALESCE(character_role,'alt') AS character_role FROM characters WHERE characters.user_id={user_id()} AND COALESCE(connected,1)=1 ORDER BY connected_at").fetchall()
    out=[]
    for x in chars:
        try:
            p=await progression(x["character_id"],50)
        except Exception:
            p={"total_sp":0,"queue":[],"changes":[],"captured_at":None,"has_snapshot":False}
        out.append({"id":x["character_id"],"name":x["name"],"role":x["character_role"] or "alt","portrait":f"https://images.evetech.net/characters/{x['character_id']}/portrait?size=128",**p})
    return out

@app.get("/pilots",response_class=HTMLResponse)
async def pilots_page(request:Request):
    # Boot page id stays "characters": the page-<id> CSS class and tests key on it.
    boot={"page":"characters","characters":await connected_characters_boot(),"version":APP_VERSION}
    return templates.TemplateResponse(request=request,name="react.html",context={"boot":{**boot,"account":accounts.bootstrap(request)},"title":"Pilots"})

@app.get("/progression")
async def progression_page_gone():
    # Data moved to /statistics (BATCH_1); no redirect, by product decision.
    return JSONResponse({"detail":"Not Found"},404)

@app.get("/pilots/progression")
async def pilots_progression_page_gone():
    return JSONResponse({"detail":"Not Found"},404)

HISTORY_SORT_KEYS=("date","site","system","ship","duration","bounty","isk_hr")
HISTORY_DEFAULT_DIR={"date":"desc","duration":"desc","bounty":"desc","isk_hr":"desc","site":"asc","system":"asc","ship":"asc"}

def parse_history_filters(qp):
    """Never raises: a bad bookmark must degrade to defaults, not 422 the page."""
    def txt(name):return str(qp.get(name) or "").strip()[:100]
    def day(name):
        v=str(qp.get(name) or "")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}",v):return ""
        try:datetime.strptime(v,"%Y-%m-%d")
        except ValueError:return ""
        return v
    d_from,d_to=day("date_from"),day("date_to")
    if d_from and d_to and d_from>d_to:d_from,d_to=d_to,d_from
    t=str(qp.get("tzo") or "")
    tzo=max(-840,min(840,int(t))) if re.fullmatch(r"-?\d{1,4}",t) else 0
    sort=str(qp.get("sort") or "");sort=sort if sort in HISTORY_SORT_KEYS else "date"
    direction=str(qp.get("dir") or "");direction=direction if direction in ("asc","desc") else HISTORY_DEFAULT_DIR[sort]
    q,site,ship=txt("q"),txt("site"),txt("ship")
    return {"q":q,"site":site,"ship":ship,"date_from":d_from,"date_to":d_to,"tzo":tzo,"sort":sort,"dir":direction,"active":bool(q or site or ship or d_from or d_to)}

def _distinct_casefold(values):
    seen={}
    for v in values:
        v=str(v or "").strip()
        if v and v.casefold() not in seen:seen[v.casefold()]=v
    return [seen[k] for k in sorted(seen)]

def history_row_keys(r,points=None):
    """isk_hr is the Ratting ISK/h basis of DESIGN.BASIS (bounty+ESS share+loot+salvage+rare),
    the same figure the dashboard chart and cards use, when points (from site_points) has this
    run; without points, or when the run has no point in it (unparseable end), falls back to the
    bounty-only basis of before so a direct call to this function is unchanged (BATCH_5 acceptance:
    'both functions without points give today's values')."""
    ships=normalize_run_ships(r["ships_json"])
    try:
        ended=parse_iso(r["ended_at"]) if r["ended_at"] else None
        if ended is not None and ended.tzinfo is None:ended=ended.replace(tzinfo=timezone.utc)
    except Exception:ended=None
    try:seconds=effective_run_seconds(r)
    except Exception:seconds=0
    bounty=money(r["combined_bounty"])
    pt=points.get(r["id"]) if points is not None else None
    if points is None:
        isk_hr=bounty/seconds*3600 if seconds else 0;income=None;note=None;na=False;ess_share=None;loot_share=None;salvage_share=None
    elif pt is None:
        isk_hr=0;income=None;note="run times not valid, ESS not included";na=True;ess_share=None;loot_share=None;salvage_share=None
    else:
        isk_hr=pt["income_isk_hr"] or 0;income=pt["income"];note=pt["note"];na=False
        ess_share=None if note else pt["ess"];loot_share=None if note else pt["loot"];salvage_share=None if note else pt["salvage"]
    return {"ship_names":_distinct_casefold(e.get("ship") for e in ships),"fit_labels":_distinct_casefold(e.get("fit_label") for e in ships),
        "ended":ended,"seconds":seconds,"bounty":bounty,"isk_hr":isk_hr,"isk_hr_na":na,
        "income":income,"note":note,"ess_share":ess_share,"loot_share":loot_share,"salvage_share":salvage_share,
        "anomaly":str(r["anomaly"] or ""),"variant":str(r["variant"] or ""),"system_name":str(r["system_name"] or "")}

def filter_sort_history_runs(rows,f,keys=None,points=None):
    rows=list(rows)
    if keys is None:keys={r["id"]:history_row_keys(r,points) for r in rows}
    k=lambda r:keys[r["id"]]
    q=f["q"].casefold();site=f["site"].casefold();ship=f["ship"].casefold();d_from,d_to,tzo=f["date_from"],f["date_to"],f["tzo"]
    def keep(r):
        x=k(r)
        if q and q not in " ".join([x["anomaly"],x["variant"],x["system_name"],*x["ship_names"],*x["fit_labels"]]).casefold():return False
        if site and x["anomaly"].casefold()!=site:return False
        if ship and not any(n.casefold()==ship for n in x["ship_names"]):return False
        if d_from or d_to:
            if x["ended"] is None:return False
            day=(x["ended"]+timedelta(minutes=tzo)).date().isoformat()
            if (d_from and day<d_from) or (d_to and day>d_to):return False
        return True
    rows=[r for r in rows if keep(r)]
    # Tie-break (ended desc, id desc) is applied first and the main sort is stable, so ties look the same in both directions.
    rows.sort(key=lambda r:(k(r)["ended"].timestamp() if k(r)["ended"] else float("-inf"),r["id"]),reverse=True)
    sort=f["sort"]
    keyfn={"date":lambda x:x["ended"],"site":lambda x:(x["anomaly"].casefold(),x["variant"].casefold()),"system":lambda x:x["system_name"].casefold(),
        "ship":lambda x:"\x00".join(n.casefold() for n in x["ship_names"]),"duration":lambda x:x["seconds"],"bounty":lambda x:x["bounty"],"isk_hr":lambda x:x["isk_hr"]}[sort]
    missing={"date":lambda x:x["ended"] is None,"site":lambda x:not x["anomaly"],"system":lambda x:not x["system_name"],"ship":lambda x:not x["ship_names"],"isk_hr":lambda x:x["isk_hr_na"]}.get(sort,lambda x:False)
    present=[r for r in rows if not missing(k(r))];absent=[r for r in rows if missing(k(r))]
    return sorted(present,key=lambda r:keyfn(k(r)),reverse=f["dir"]=="desc")+absent

def history_filter_options(keys):
    vals=list(keys.values())
    return {"sites":_distinct_casefold(x["anomaly"] for x in vals),"ships":_distinct_casefold(n for x in vals for n in x["ship_names"])}

def _history_completed_runs(c):
    return c.execute(f"SELECT * FROM runs WHERE runs.user_id={user_id()} AND status='complete' ORDER BY ended_at DESC").fetchall()

@app.get("/history",response_class=HTMLResponse)
async def history(request:Request,days:int=7,run_page:int=1,session_page:int=1,analytics:int=0):
    days=30 if days==30 else 7; start_day=utcnow().date()-timedelta(days=days-1)
    run_page=max(1,int(run_page or 1));session_page=max(1,int(session_page or 1));runs_per_page=30;sessions_per_page=20
    with db() as c:
        rs=_history_completed_runs(c)
        ss=c.execute(f"SELECT * FROM sessions WHERE sessions.user_id={user_id()} AND status='complete' ORDER BY ended_at DESC").fetchall()
        all_ss=c.execute(f"SELECT * FROM sessions WHERE sessions.user_id={user_id()}").fetchall()
        ess=c.execute(f"""SELECT e.*,COALESCE(ch.name,CAST(e.character_id AS TEXT)) AS character_name FROM ess_events e LEFT JOIN characters ch ON ch.character_id=e.character_id  WHERE e.user_id={user_id()} ORDER BY e.date DESC""").fetchall()
        alls=c.execute(f"SELECT id FROM sessions WHERE sessions.user_id={user_id()} AND status='complete' ORDER BY id DESC LIMIT 500").fetchall()
        main_row=c.execute(f"SELECT primary_character_id FROM users WHERE id={user_id()}").fetchone()
    main_cid=main_row["primary_character_id"] if main_row else None
    points=site_points(all_ss,rs,ess,main_cid)
    evening_counts=_history_evening_counts(all_ss,rs)
    buckets={(start_day+timedelta(days=i)).isoformat():{"date":(start_day+timedelta(days=i)).isoformat(),"bounty":0,"ess":0,"loot":0,"salvage":0,"bonus":0,"seconds":0,"sites":0,"isk_hr":0} for i in range(days)}
    for r in rs:
        if not r["ended_at"]:continue
        k=parse_iso(r["ended_at"]).date().isoformat()
        if k in buckets:
            buckets[k]["bounty"]+=money(r["combined_bounty"]);buckets[k]["bonus"]+=(money(r["escalation_sale_value"]) if r["escalation_status"] in ("Sold", "Ran Myself") else 0)+money(r["rare_spawn_value"]);buckets[k]["loot"]+=money(r["loot_value"]);buckets[k]["salvage"]+=money(r["salvage_value"]);buckets[k]["seconds"]+=effective_run_seconds(r);buckets[k]["sites"]+=1
    sess=[]
    for srow in ss:
        rr=[r for r in rs if r["session_id"]==srow["id"]];d=dict(srow);d["site_count"]=len(rr);d["bounty"]=sum(money(r["combined_bounty"]) for r in rr);d["escalation"]=sum(money(r["escalation_sale_value"]) if r["escalation_status"] in ("Sold", "Ran Myself") else 0 for r in rr);d["rare"]=sum(money(r["rare_spawn_value"]) for r in rr);d["bonus"]=d["escalation"]+d["rare"];# loot_value/salvage_value stay session-only: SessionEditModal posts them back. loot/salvage below are session + run.
        d["run_loot"]=sum(money(r["loot_value"]) for r in rr);d["run_salvage"]=sum(money(r["salvage_value"]) for r in rr);d["session_loot"]=money(srow["loot_value"]);d["session_salvage"]=money(srow["salvage_value"]);d["loot"]=d["session_loot"]+d["run_loot"];d["salvage"]=d["session_salvage"]+d["run_salvage"];d["total"]=d["bounty"]+d["loot"]+d["salvage"]+d["bonus"];d["ess"]=sum(money(e["amount"]) for e in ess if e["session_id"]==srow["id"]);d["total_with_ess"]=d["total"]+d["ess"];d["pending_runs"]=sum(1 for r in rr if not r["esi_synced_at"]);d["systems"]=", ".join(sorted(set(r["system_name"] or "Unknown" for r in rr))) if rr else "—";span=max(0,int((parse_iso(srow["ended_at"])-parse_iso(srow["started_at"])).total_seconds()));d["duration_label"]=f"{span//3600}h {(span%3600)//60}m" if span>=3600 else f"{span//60}m";ec=evening_counts.get(srow["id"],{});d["evening_sessions"]=ec.get("evening_sessions",0);d["evening_sites"]=ec.get("evening_sites",0);sess.append(d)
        k=parse_iso(srow["ended_at"]).date().isoformat()
        if k in buckets:buckets[k]["loot"]+=money(srow["loot_value"]);buckets[k]["salvage"]+=money(srow["salvage_value"])
    for e in ess:
        k=parse_iso(e["date"]).date().isoformat()
        if k in buckets:buckets[k]["ess"]+=money(e["amount"])
    for b in buckets.values():
        total_income=sum(money(b[k]) for k in ["bounty","ess","loot","salvage","bonus"]);b["isk_hr"]=total_income/b["seconds"]*3600 if b["seconds"] else 0
    hf=parse_history_filters(request.query_params);hkeys={r["id"]:history_row_keys(r,points) for r in rs}
    filtered=rs if analytics else filter_sort_history_runs(rs,hf,hkeys)
    run_total=len(rs);run_filtered_total=len(filtered);session_total=len(sess);run_pages=max(1,(run_filtered_total+runs_per_page-1)//runs_per_page);session_pages=max(1,(session_total+sessions_per_page-1)//sessions_per_page)
    run_page=min(run_page,run_pages);session_page=min(session_page,session_pages)
    run_slice=filtered[(run_page-1)*runs_per_page:run_page*runs_per_page];session_slice=sess[(session_page-1)*sessions_per_page:session_page*sessions_per_page]
    avg_duration=(sum(effective_run_seconds(r) for r in rs)/run_total if run_total else 0);total_bonus=sum((money(r["escalation_sale_value"]) if r["escalation_status"] in ("Sold","Ran Myself") else 0)+money(r["rare_spawn_value"]) for r in rs)
    escalations=sum(1 for r in rs if (r["escalation_name"] or "").strip());escalation_rate=escalations/run_total*100 if run_total else 0
    run_session_ids={r["session_id"] for r in run_slice if r["session_id"]};run_sessions={d["id"]:d for d in sess if d["id"] in run_session_ids}
    recent_escalations=[enrich(r,points) for r in rs if (r["escalation_name"] or "").strip()][:8]
    analytics_cutoff=utcnow()-timedelta(days=days+2)
    analytics_runs=[enrich(r,points) for r in rs if r["ended_at"] and parse_iso(r["ended_at"])>=analytics_cutoff]
    analytics_sessions=[d for d in sess if d.get("ended_at") and parse_iso(d["ended_at"])>=analytics_cutoff]
    analytics_ess=[dict(e) for e in ess if e["date"] and parse_iso(e["date"])>=analytics_cutoff]
    history_data={"days":days,"runs":analytics_runs if analytics else [enrich(r,points) for r in run_slice],"sessions":analytics_sessions if analytics else session_slice,"ess":analytics_ess if analytics else [dict(e) for e in ess[:100]],"analytics_runs":analytics_runs,"analytics_sessions":analytics_sessions,"analytics_ess":analytics_ess,"all_sessions":[dict(x) for x in alls],"chart_data":list(buckets.values()),"recent_escalations":recent_escalations,"run_page":run_page,"run_pages":run_pages,"run_total":run_total,"run_filtered_total":run_filtered_total,"filters":{k:hf[k] for k in ("q","site","ship","date_from","date_to","tzo","sort","dir")},"filter_active":hf["active"],"filter_options":history_filter_options(hkeys),"runs_per_page":runs_per_page,"session_page":session_page,"session_pages":session_pages,"session_total":session_total,"sessions_per_page":sessions_per_page,"run_sessions":run_sessions,"summary":{"avg_duration_seconds":avg_duration,"total_bonus":total_bonus,"escalations":escalations,"escalation_rate":escalation_rate}}
    boot={"page":"history","history":history_data,"version":APP_VERSION}
    return templates.TemplateResponse(request=request,name="react.html",context={"boot":{**boot,"account":accounts.bootstrap(request)},"title":"History"})

HISTORY_CSV_COLUMNS=("run_id","session_id","started_at_utc","ended_at_utc","system","site","variant","ships","fit_labels","duration_seconds","bounty_isk","isk_per_hour","escalation","escalation_status","escalation_value_isk","rare_spawn","rare_spawn_value_isk","loot_value_isk","salvage_value_isk","total_isk","ess_share_isk","session_loot_share_isk","session_salvage_share_isk","income_isk")

def _csv_guard(v):
    # Spreadsheet apps execute cells that start with these characters as formulas.
    v=str(v if v is not None else "")
    return "'"+v if v[:1] in ("=","+","-","@","\t","\r") else v

def _csv_utc(raw):
    try:
        d=parse_iso(raw) if raw else None
        if d is None:return ""
        if d.tzinfo is None:d=d.replace(tzinfo=timezone.utc)
        return d.astimezone(timezone.utc).isoformat(timespec="seconds")
    except Exception:return ""

def history_csv(rows,points=None):
    # Built from raw columns, not enrich(): enrich json.loads participants_json unguarded and one bad row would 500 the export.
    out=io.StringIO();w=csv.writer(out);w.writerow(HISTORY_CSV_COLUMNS)
    for r in rows:
        x=history_row_keys(r,points)
        bounty=round(x["bounty"]);status=r["escalation_status"] or ""
        esc_val=round(money(r["escalation_sale_value"])) if status in ("Sold","Ran Myself") else 0
        rare_val=round(money(r["rare_spawn_value"]));rk=r.keys();loot_val=round(money(r["loot_value"])) if "loot_value" in rk else 0;salv_val=round(money(r["salvage_value"])) if "salvage_value" in rk else 0
        ess_share_isk=round(x["ess_share"]) if x["ess_share"] is not None else ""
        session_loot_share_isk=round(x["loot_share"]) if x["loot_share"] is not None else ""
        session_salvage_share_isk=round(x["salvage_share"]) if x["salvage_share"] is not None else ""
        income_isk=round(x["income"]) if x["income"] is not None else ""
        w.writerow([r["id"],r["session_id"] if r["session_id"] is not None else "",_csv_utc(r["started_at"]),_csv_utc(r["ended_at"]),
            _csv_guard(x["system_name"]),_csv_guard(x["anomaly"]),_csv_guard(x["variant"]),_csv_guard("; ".join(x["ship_names"])),_csv_guard("; ".join(x["fit_labels"])),
            x["seconds"],bounty,round(x["isk_hr"]) if not x["isk_hr_na"] else "",_csv_guard(r["escalation_name"]),_csv_guard(status),esc_val,_csv_guard(r["rare_spawn_type"]),rare_val,loot_val,salv_val,bounty+esc_val+rare_val+loot_val+salv_val,
            ess_share_isk,session_loot_share_isk,session_salvage_share_isk,income_isk])
    return out.getvalue()

@app.get("/api/history/runs.csv")
async def history_runs_csv(request:Request):
    f=parse_history_filters(request.query_params)
    with db() as c:
        rs=_history_completed_runs(c)
        all_ss=c.execute(f"SELECT * FROM sessions WHERE sessions.user_id={user_id()}").fetchall()
        ess=c.execute(f"SELECT * FROM ess_events WHERE ess_events.user_id={user_id()}").fetchall()
        main_row=c.execute(f"SELECT primary_character_id FROM users WHERE id={user_id()}").fetchone()
    main_cid=main_row["primary_character_id"] if main_row else None
    points=site_points(all_ss,rs,ess,main_cid)
    # Filter/sort/write outside db(): DB_PROCESS_LOCK is process-wide and a big export must not hold it.
    keys={r["id"]:history_row_keys(r,points) for r in rs}
    body=history_csv(filter_sort_history_runs(rs,f,keys),points)
    name=f"eve-ratting-history-{utcnow().strftime('%Y%m%d')}.csv"
    return Response(body,media_type="text/csv",headers={"Content-Disposition":f'attachment; filename="{name}"'})

@app.get("/corp")
async def corp_page(request:Request,days:int=30):
    return RedirectResponse("/history/corp?days=7" if days==7 else "/history/corp",302)

@app.get("/history/corp",response_class=HTMLResponse)
async def history_corp_page(request:Request,days:int=30):
    days=30 if days==30 else 7 if days==7 else 30
    boot={"page":"corp","days":days,"feature_enabled":CORP_SHARING_ENABLED,"version":APP_VERSION}
    return templates.TemplateResponse(request=request,name="react.html",context={"boot":{**boot,"account":accounts.bootstrap(request)},"title":"Corp"})

@app.get("/statistics",response_class=HTMLResponse)
async def statistics_page(request:Request,days:int=30):
    days=30 if days==30 else 7 if days==7 else 30
    with db() as c:
        runs=c.execute(f"SELECT * FROM runs WHERE runs.user_id={user_id()} ").fetchall()
        own_character_ids=[x["character_id"] for x in c.execute(f"SELECT character_id FROM characters WHERE characters.user_id={user_id()} ").fetchall()]
    names=_own_names_by_cid()
    perf=session_performance(days)
    boot={"page":"statistics","days":days,"fit_site_performance":fit_site_performance(days,runs=runs,names_by_cid=names),"luck_stats":progression_luck_stats(days,runs=runs),"site_performance":perf["summary"]["by_ship"],"points":perf["points"],"ship_performance":ship_performance(days,runs=runs,names_by_cid=names),"ship_site_performance":ship_site_performance(days,runs=runs,names_by_cid=names),"ship_coverage":ship_coverage(days,runs=runs,names_by_cid=names),"own_character_ids":own_character_ids,"corp_feature_enabled":CORP_SHARING_ENABLED,"version":APP_VERSION}
    return templates.TemplateResponse(request=request,name="react.html",context={"boot":{**boot,"account":accounts.bootstrap(request)},"title":"Statistics"})

@app.post("/ess/{eid}/assign")
async def assign_ess(eid:int,session_id:str=Form(""),character_id:str=Form("")):
    with db() as c:
        events=c.execute("SELECT character_id FROM ess_events WHERE entry_id=? AND user_id=?",(eid,user_id())).fetchall()
        if character_id:
            events=[e for e in events if str(e["character_id"])==character_id]
        if len(events)!=1:
            return JSONResponse({"ok":False,"error":"ESS event not found or ambiguous."},404)
        if session_id and not c.execute("SELECT 1 FROM sessions WHERE id=? AND user_id=?",(int(session_id),user_id())).fetchone():
            return JSONResponse({"ok":False,"error":"Session not found."},404)
        c.execute("UPDATE ess_events SET session_id=?,match_status=? WHERE entry_id=? AND character_id=? AND user_id=?",(int(session_id) if session_id else None,"manual" if session_id else "unassigned",eid,events[0]["character_id"],user_id()))
    return RedirectResponse("/history",303)

if __name__=="__main__":
    import uvicorn; uvicorn.run("app:app",host=HOST,port=PORT,reload=False)
