from __future__ import annotations

import os
import re
import sqlite3
import time
import secrets
import string
from pathlib import Path
from typing import Optional, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("DATA_DIR", str(ROOT / "data")))
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = Path(os.environ.get("DATABASE_PATH", str(DATA_DIR / "baza_rooms.sqlite3")))
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
ROOM_CODE_RE = re.compile(r"^[A-Z2-9]{6}$")
PLAYER_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{8,64}$")
EVENTS = {"tor", "drone", "tsu", "dance", "cats", "zombie", "nuke", "magnet", "larp"}
PLAYER_TTL = 24.0
ROOM_TTL = 900.0

app = FastAPI(title="Baza Test Range Multiplayer", version="1.0.0")
app.mount("/assets", StaticFiles(directory=ROOT / "assets"), name="assets")


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=8.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 8000")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    with connect() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS rooms (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            is_public INTEGER NOT NULL DEFAULT 1,
            host_id TEXT NOT NULL,
            event TEXT,
            event_left REAL NOT NULL DEFAULT 0,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS players (
            room_code TEXT NOT NULL,
            player_id TEXT NOT NULL,
            name TEXT NOT NULL,
            x REAL NOT NULL DEFAULT 0,
            y REAL NOT NULL DEFAULT 1.7,
            z REAL NOT NULL DEFAULT 13,
            yaw REAL NOT NULL DEFAULT 0,
            interior INTEGER NOT NULL DEFAULT 0,
            action TEXT NOT NULL DEFAULT 'idle',
            moving INTEGER NOT NULL DEFAULT 0,
            jumping INTEGER NOT NULL DEFAULT 0,
            firing INTEGER NOT NULL DEFAULT 0,
            in_vehicle INTEGER NOT NULL DEFAULT 0,
            updated_at REAL NOT NULL,
            PRIMARY KEY(room_code, player_id),
            FOREIGN KEY(room_code) REFERENCES rooms(code) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_rooms_public_updated ON rooms(is_public, updated_at DESC);
        CREATE INDEX IF NOT EXISTS idx_players_seen ON players(room_code, updated_at DESC);
        """)


init_db()

# Upgrade existing Render SQLite databases without deleting room/player data.
def migrate_db() -> None:
    with connect() as db:
        columns = {row["name"] for row in db.execute("PRAGMA table_info(players)").fetchall()}
        additions = {
            "action": "TEXT NOT NULL DEFAULT 'idle'",
            "moving": "INTEGER NOT NULL DEFAULT 0",
            "jumping": "INTEGER NOT NULL DEFAULT 0",
            "firing": "INTEGER NOT NULL DEFAULT 0",
            "in_vehicle": "INTEGER NOT NULL DEFAULT 0",
        }
        for name, declaration in additions.items():
            if name not in columns:
                db.execute(f"ALTER TABLE players ADD COLUMN {name} {declaration}")


migrate_db()


class CreateRoom(BaseModel):
    name: str = Field(default="Зимний сервер", min_length=1, max_length=24)
    public: bool = True
    player_id: str = Field(min_length=8, max_length=64)
    player_name: str = Field(default="Игрок", min_length=1, max_length=16)


class JoinRoom(BaseModel):
    id: str = Field(min_length=8, max_length=64)
    name: str = Field(default="Игрок", min_length=1, max_length=16)


class PlayerState(BaseModel):
    id: str = Field(min_length=8, max_length=64)
    name: str = Field(default="Игрок", min_length=1, max_length=16)
    x: float = Field(default=0, ge=-220, le=220)
    y: float = Field(default=1.7, ge=-20, le=180)
    z: float = Field(default=13, ge=-220, le=220)
    yaw: float = Field(default=0, ge=-1000, le=1000)
    interior: bool = False
    action: str = Field(default="idle", max_length=16)
    moving: bool = False
    jumping: bool = False
    firing: bool = False
    in_vehicle: bool = False
    event: Optional[str] = None
    event_left: float = Field(default=0, ge=0, le=183)


def clean_name(value: str) -> str:
    value = re.sub(r"[<>\x00-\x1f]", "", value).strip()
    return value[:16] or "Игрок"


def validate_player_id(value: str) -> str:
    if not PLAYER_ID_RE.fullmatch(value):
        raise HTTPException(status_code=422, detail="Некорректный ID игрока")
    return value


def make_code(db: sqlite3.Connection) -> str:
    for _ in range(50):
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))
        if not db.execute("SELECT 1 FROM rooms WHERE code=?", (code,)).fetchone():
            return code
    raise HTTPException(status_code=503, detail="Не удалось создать код сервера")


def purge(db: sqlite3.Connection, now: float) -> None:
    # Remove stale clients first, then transfer ownership to the oldest active
    # member so a room does not become permanently host-locked after a crash.
    db.execute("DELETE FROM players WHERE updated_at < ?", (now - PLAYER_TTL,))
    rooms = db.execute("SELECT code, host_id FROM rooms").fetchall()
    for room in rooms:
        host_alive = db.execute(
            "SELECT 1 FROM players WHERE room_code=? AND player_id=? AND updated_at>=?",
            (room["code"], room["host_id"], now - PLAYER_TTL),
        ).fetchone()
        if not host_alive:
            successor = db.execute(
                "SELECT player_id FROM players WHERE room_code=? AND updated_at>=? ORDER BY updated_at ASC LIMIT 1",
                (room["code"], now - PLAYER_TTL),
            ).fetchone()
            if successor:
                db.execute("UPDATE rooms SET host_id=?, updated_at=? WHERE code=?",
                           (successor["player_id"], now, room["code"]))
            else:
                db.execute("DELETE FROM rooms WHERE code=?", (room["code"],))
    db.execute("DELETE FROM rooms WHERE updated_at < ?", (now - ROOM_TTL,))


def room_payload(db: sqlite3.Connection, code: str, include_host: bool = True) -> dict:
    row = db.execute("SELECT * FROM rooms WHERE code=?", (code,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Сервер не найден")
    count = db.execute("SELECT COUNT(*) FROM players WHERE room_code=? AND updated_at>=?", (code, time.time() - PLAYER_TTL)).fetchone()[0]
    result = {"code": row["code"], "name": row["name"], "public": bool(row["is_public"]), "players": count}
    if include_host:
        result["host_id"] = row["host_id"]
    return result


def player_payload(row: sqlite3.Row) -> dict:
    return {
        "id": row["player_id"], "name": row["name"],
        "x": row["x"], "y": row["y"], "z": row["z"],
        "yaw": row["yaw"], "interior": bool(row["interior"]),
        "action": row["action"], "moving": bool(row["moving"]),
        "jumping": bool(row["jumping"]), "firing": bool(row["firing"]),
        "in_vehicle": bool(row["in_vehicle"]),
    }


@app.get("/")
def index() -> HTMLResponse:
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    mobile_css = '<link rel="stylesheet" href="/assets/mobile.css">'
    if mobile_css not in html:
        html = html.replace("</head>", mobile_css + "</head>", 1)
    return HTMLResponse(html, media_type="text/html; charset=utf-8")


@app.get("/healthz")
def health() -> dict:
    with connect() as db:
        db.execute("SELECT 1")
    return {"status": "ok", "service": "baza-test-range", "version": "1.0.0"}


@app.get("/api/rooms")
def list_rooms() -> dict:
    now = time.time()
    with connect() as db:
        purge(db, now)
        rows = db.execute("""
            SELECT r.code, r.name, COUNT(p.player_id) AS players
            FROM rooms r LEFT JOIN players p
              ON p.room_code=r.code AND p.updated_at>=?
            WHERE r.is_public=1 AND r.updated_at>=?
            GROUP BY r.code, r.name
            ORDER BY players DESC, r.updated_at DESC LIMIT 50
        """, (now - PLAYER_TTL, now - ROOM_TTL)).fetchall()
        return {"rooms": [{"code": r["code"], "name": r["name"], "players": r["players"]} for r in rows]}


@app.post("/api/rooms")
def create_room(body: CreateRoom) -> dict:
    now = time.time()
    player_id = validate_player_id(body.player_id)
    name = clean_name(body.name) or "Зимний сервер"
    player_name = clean_name(body.player_name)
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        purge(db, now)
        code = make_code(db)
        db.execute("""INSERT INTO rooms(code,name,is_public,host_id,event,event_left,created_at,updated_at)
                      VALUES(?,?,?,?,NULL,0,?,?)""", (code, name, int(body.public), player_id, now, now))
        db.execute("""INSERT INTO players(room_code,player_id,name,x,y,z,yaw,interior,action,moving,jumping,firing,in_vehicle,updated_at)
                      VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (code, player_id, player_name, 0, 1.7, 13, 0, 0, "idle", 0, 0, 0, 0, now))
        return {"room": room_payload(db, code)}


@app.post("/api/rooms/{code}/join")
def join_room(code: str, body: JoinRoom) -> dict:
    code = code.upper()
    if not ROOM_CODE_RE.fullmatch(code):
        raise HTTPException(status_code=404, detail="Неверный код сервера")
    player_id = validate_player_id(body.id)
    player_name = clean_name(body.name)
    now = time.time()
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        purge(db, now)
        room = db.execute("SELECT code FROM rooms WHERE code=?", (code,)).fetchone()
        if not room:
            raise HTTPException(status_code=404, detail="Сервер не найден или уже закрыт")
        active = db.execute("SELECT COUNT(*) FROM players WHERE room_code=? AND updated_at>=? AND player_id<>?", (code, now - PLAYER_TTL, player_id)).fetchone()[0]
        if active >= 16:
            raise HTTPException(status_code=409, detail="На сервере уже 16 игроков")
        db.execute("""INSERT INTO players(room_code,player_id,name,x,y,z,yaw,interior,action,moving,jumping,firing,in_vehicle,updated_at)
                      VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                      ON CONFLICT(room_code,player_id) DO UPDATE SET name=excluded.name,updated_at=excluded.updated_at""",
                   (code, player_id, player_name, 0, 1.7, 13, 0, 0, "idle", 0, 0, 0, 0, now))
        db.execute("UPDATE rooms SET updated_at=? WHERE code=?", (now, code))
        return {"room": room_payload(db, code)}


@app.post("/api/rooms/{code}/state")
def update_state(code: str, body: PlayerState) -> dict:
    code = code.upper()
    if not ROOM_CODE_RE.fullmatch(code):
        raise HTTPException(status_code=404, detail="Неверный код сервера")
    player_id = validate_player_id(body.id)
    if body.event is not None and body.event not in EVENTS:
        raise HTTPException(status_code=422, detail="Неизвестное событие")
    now = time.time()
    name = clean_name(body.name)
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        purge(db, now)
        room = db.execute("SELECT host_id FROM rooms WHERE code=?", (code,)).fetchone()
        if not room:
            raise HTTPException(status_code=404, detail="Сервер не найден")
        db.execute("""INSERT INTO players(room_code,player_id,name,x,y,z,yaw,interior,action,moving,jumping,firing,in_vehicle,updated_at)
                      VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                      ON CONFLICT(room_code,player_id) DO UPDATE SET
                      name=excluded.name,x=excluded.x,y=excluded.y,z=excluded.z,yaw=excluded.yaw,
                      interior=excluded.interior,action=excluded.action,moving=excluded.moving,
                      jumping=excluded.jumping,firing=excluded.firing,in_vehicle=excluded.in_vehicle,
                      updated_at=excluded.updated_at""",
                   (code, player_id, name, body.x, body.y, body.z, body.yaw, int(body.interior), body.action if body.action in {"idle","walk","run","jump","fire","vehicle","interact"} else "idle", int(body.moving), int(body.jumping), int(body.firing), int(body.in_vehicle), now))
        # A stale/reloaded client may re-register only if the room still has capacity.
        active_count = db.execute(
            "SELECT COUNT(*) FROM players WHERE room_code=? AND updated_at>=?",
            (code, now - PLAYER_TTL),
        ).fetchone()[0]
        if active_count > 16:
            raise HTTPException(status_code=409, detail="На сервере уже 16 игроков")
        # Only the current room host can publish/finish an event.
        if player_id == room["host_id"]:
            event = body.event if body.event in EVENTS else None
            db.execute("UPDATE rooms SET event=?,event_left=?,updated_at=? WHERE code=?",
                       (event, max(0.0, body.event_left) if event else 0.0, now, code))
        else:
            db.execute("UPDATE rooms SET updated_at=? WHERE code=?", (now, code))
        return {"ok": True}


@app.get("/api/rooms/{code}/state")
def get_state(code: str, id: str = "") -> dict:
    code = code.upper()
    if not ROOM_CODE_RE.fullmatch(code):
        raise HTTPException(status_code=404, detail="Неверный код сервера")
    now = time.time()
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        purge(db, now)
        room = db.execute("SELECT host_id,event,event_left FROM rooms WHERE code=?", (code,)).fetchone()
        if not room:
            raise HTTPException(status_code=404, detail="Сервер не найден")
        rows = db.execute("SELECT * FROM players WHERE room_code=? AND updated_at>=? AND player_id<>? ORDER BY updated_at DESC LIMIT 16",
                          (code, now - PLAYER_TTL, id)).fetchall()
        return {"players": [player_payload(r) for r in rows], "event": room["event"],
                "event_left": room["event_left"], "host_id": room["host_id"],
                "server_time": now}


class LeaveRoom(BaseModel):
    id: str = Field(min_length=8, max_length=64)


@app.post("/api/rooms/{code}/leave")
def leave_room(code: str, body: LeaveRoom) -> dict:
    code = code.upper()
    if not ROOM_CODE_RE.fullmatch(code):
        raise HTTPException(status_code=404, detail="Неверный код сервера")
    player_id = validate_player_id(body.id)
    now = time.time()
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        room = db.execute("SELECT host_id FROM rooms WHERE code=?", (code,)).fetchone()
        if not room:
            return {"ok": True}
        db.execute("DELETE FROM players WHERE room_code=? AND player_id=?", (code, player_id))
        if room["host_id"] == player_id:
            successor = db.execute(
                "SELECT player_id FROM players WHERE room_code=? ORDER BY updated_at ASC LIMIT 1", (code,)
            ).fetchone()
            if successor:
                db.execute("UPDATE rooms SET host_id=?, updated_at=? WHERE code=?",
                           (successor["player_id"], now, code))
            else:
                db.execute("DELETE FROM rooms WHERE code=?", (code,))
        else:
            db.execute("UPDATE rooms SET updated_at=? WHERE code=?", (now, code))
        return {"ok": True}
