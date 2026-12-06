import itertools
import csv
import io
import json
import math
import os
import secrets
import socket
import sqlite3
import time
import uuid
from datetime import datetime, timedelta
from flask import Flask, jsonify, redirect, render_template, request, send_file, session, url_for
import qrcode
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "cvl_courtflow.db")
PAYMENT_CONFIG_PATH = os.path.join(BASE_DIR, "static", "payment-config.json")


def load_session_secret():
    configured_secret = os.environ.get("DINKCVL_SECRET_KEY")
    if configured_secret:
        return configured_secret

    local_app_data = os.environ.get("LOCALAPPDATA")
    secret_dir = os.path.join(local_app_data, "DINKCVL") if local_app_data else os.path.join(BASE_DIR, "instance")
    os.makedirs(secret_dir, exist_ok=True)
    secret_path = os.path.join(secret_dir, "session.key")
    try:
        with open(secret_path, "x", encoding="ascii") as secret_file:
            secret_file.write(secrets.token_urlsafe(48))
    except FileExistsError:
        pass

    with open(secret_path, "r", encoding="ascii") as secret_file:
        secret = secret_file.read().strip()
    if not secret:
        raise RuntimeError("DINKCVL session key is empty.")
    return secret


app.config.update(
    SECRET_KEY=load_session_secret(),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("DINKCVL_COOKIE_SECURE", "").lower() in ("1", "true", "yes"),
    PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
)


# ==========================================
# DATABASE SETUP (SQLite)
# ==========================================
def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


@app.before_request
def require_admin_login():
    public_endpoints = {
        "static",
        "setup_page",
        "login_page",
        "logout",
        "join_page",
        "api_join_players",
        "api_join",
        "api_checkin_status",
        "player_live_page",
        "api_live_state",
        "payment_page",
    }
    if request.endpoint in public_endpoints:
        return None
    if request.endpoint == "api_payment_options" and request.method == "GET":
        return None
    if session.get("admin_id"):
        return None
    if request.path.startswith("/api/"):
        return jsonify({"error": "Admin login is required for this action."}), 401
    return redirect(url_for("login_page", next=request.full_path))


def init_db():
    conn = get_db()
    cur = conn.cursor()
    cur.executescript(
        """
        CREATE TABLE IF NOT EXISTS settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            mode TEXT DEFAULT 'AUTO_BALANCED',
            court_count INTEGER DEFAULT 2,
            session_fee REAL NOT NULL DEFAULT 0,
            session_started_at REAL,
            game_title TEXT NOT NULL DEFAULT '',
            game_datetime TEXT NOT NULL DEFAULT '',
            game_location TEXT NOT NULL DEFAULT '',
            game_date TEXT NOT NULL DEFAULT '',
            game_start_time TEXT NOT NULL DEFAULT '',
            game_end_time TEXT NOT NULL DEFAULT '',
            game_details TEXT NOT NULL DEFAULT '',
            game_info_saved INTEGER NOT NULL DEFAULT 0
        );
        INSERT OR IGNORE INTO settings (id, mode, court_count) VALUES (1, 'AUTO_BALANCED', 2);

        CREATE TABLE IF NOT EXISTS admins (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            created_at REAL NOT NULL,
            failed_attempts INTEGER NOT NULL DEFAULT 0,
            attempt_window_started_at REAL,
            locked_until REAL
        );

        CREATE TABLE IF NOT EXISTS players (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            rating REAL DEFAULT 3.5,
            status TEXT DEFAULT 'WAITING',
            games_played INTEGER DEFAULT 0,
            wins INTEGER DEFAULT 0,
            losses INTEGER DEFAULT 0,
            point_diff INTEGER DEFAULT 0,
            streak INTEGER DEFAULT 0,
            checked_in_at REAL,
            last_played_at REAL,
            partner_history TEXT DEFAULT '[]',
            opponent_history TEXT DEFAULT '[]',
            locked_partner_id TEXT,
            payment_status TEXT NOT NULL DEFAULT 'UNPAID'
        );

        CREATE TABLE IF NOT EXISTS courts (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            status TEXT DEFAULT 'EMPTY',
            team_a TEXT DEFAULT '[]',
            team_b TEXT DEFAULT '[]',
            started_at REAL
        );

        CREATE TABLE IF NOT EXISTS matches (
            id TEXT PRIMARY KEY,
            court_id INTEGER,
            team_a TEXT,
            team_b TEXT,
            score_a INTEGER,
            score_b INTEGER,
            played_at REAL
        );

        CREATE TABLE IF NOT EXISTS session_archives (
            id TEXT PRIMARY KEY,
            started_at REAL NOT NULL,
            ended_at REAL NOT NULL,
            player_count INTEGER NOT NULL,
            match_count INTEGER NOT NULL,
            fee_per_player REAL NOT NULL,
            amount_collected REAL NOT NULL,
            unpaid_count INTEGER NOT NULL,
            players_json TEXT NOT NULL,
            matches_json TEXT NOT NULL
        );
        """
    )
    settings_columns = {
        row["name"] for row in cur.execute("PRAGMA table_info(settings)").fetchall()
    }
    if "session_fee" not in settings_columns:
        cur.execute("ALTER TABLE settings ADD COLUMN session_fee REAL NOT NULL DEFAULT 0")
    if "session_started_at" not in settings_columns:
        cur.execute("ALTER TABLE settings ADD COLUMN session_started_at REAL")
    if "game_title" not in settings_columns:
        cur.execute("ALTER TABLE settings ADD COLUMN game_title TEXT NOT NULL DEFAULT ''")
    if "game_datetime" not in settings_columns:
        cur.execute("ALTER TABLE settings ADD COLUMN game_datetime TEXT NOT NULL DEFAULT ''")
    if "game_location" not in settings_columns:
        cur.execute("ALTER TABLE settings ADD COLUMN game_location TEXT NOT NULL DEFAULT ''")
    if "game_date" not in settings_columns:
        cur.execute("ALTER TABLE settings ADD COLUMN game_date TEXT NOT NULL DEFAULT ''")
    if "game_start_time" not in settings_columns:
        cur.execute("ALTER TABLE settings ADD COLUMN game_start_time TEXT NOT NULL DEFAULT ''")
    if "game_end_time" not in settings_columns:
        cur.execute("ALTER TABLE settings ADD COLUMN game_end_time TEXT NOT NULL DEFAULT ''")
    if "game_details" not in settings_columns:
        cur.execute("ALTER TABLE settings ADD COLUMN game_details TEXT NOT NULL DEFAULT ''")
    if "game_info_saved" not in settings_columns:
        cur.execute("ALTER TABLE settings ADD COLUMN game_info_saved INTEGER NOT NULL DEFAULT 0")
    cur.execute(
        """UPDATE settings
           SET game_date=substr(game_datetime, 1, 10),
               game_start_time=substr(game_datetime, 12, 5)
           WHERE game_datetime != '' AND game_date = ''"""
    )
    cur.execute(
        """UPDATE settings SET game_info_saved=1
           WHERE game_info_saved=0
             AND (game_title != '' OR game_datetime != '' OR game_location != ''
                  OR game_date != '' OR game_start_time != '' OR game_end_time != ''
                  OR game_details != '')"""
    )
    cur.execute(
        "UPDATE settings SET session_started_at=? WHERE session_started_at IS NULL",
        (time.time(),),
    )
    player_columns = {
        row["name"] for row in cur.execute("PRAGMA table_info(players)").fetchall()
    }
    admin_columns = {
        row["name"] for row in cur.execute("PRAGMA table_info(admins)").fetchall()
    }
    if "failed_attempts" not in admin_columns:
        cur.execute("ALTER TABLE admins ADD COLUMN failed_attempts INTEGER NOT NULL DEFAULT 0")
    if "attempt_window_started_at" not in admin_columns:
        cur.execute("ALTER TABLE admins ADD COLUMN attempt_window_started_at REAL")
    if "locked_until" not in admin_columns:
        cur.execute("ALTER TABLE admins ADD COLUMN locked_until REAL")
    if "locked_partner_id" not in player_columns:
        cur.execute("ALTER TABLE players ADD COLUMN locked_partner_id TEXT")
    if "payment_status" not in player_columns:
        cur.execute(
            "ALTER TABLE players ADD COLUMN payment_status TEXT NOT NULL DEFAULT 'UNPAID'"
        )
    cur.execute(
        "UPDATE players SET payment_status='ONLINE' WHERE payment_status='GCASH'"
    )
    conn.commit()
    sync_courts(conn)
    conn.close()


def sync_courts(conn):
    cur = conn.cursor()
    target = cur.execute("SELECT court_count FROM settings WHERE id=1").fetchone()["court_count"]
    existing = [r["id"] for r in cur.execute("SELECT id FROM courts ORDER BY id").fetchall()]

    for cid in range(1, target + 1):
        if cid not in existing:
            cur.execute("INSERT INTO courts (id, name, status) VALUES (?, ?, 'EMPTY')", (cid, f"Court {cid}"))

    for cid in existing:
        if cid > target:
            c = cur.execute("SELECT status FROM courts WHERE id=?", (cid,)).fetchone()
            if c and c["status"] == "EMPTY":
                cur.execute("DELETE FROM courts WHERE id=?", (cid,))
    conn.commit()


# ==========================================
# MATCHMAKING ALGORITHM
# ==========================================
def score_foursome(p_list, mode, now):
    min_games_bonus = sum((20 - p["games_played"]) * 120 for p in p_list)
    wait_bonus = sum(min((now - (p["last_played_at"] or p["checked_in_at"])) / 60.0, 30) * 8 for p in p_list)

    splits = [
        ([p_list[0], p_list[1]], [p_list[2], p_list[3]]),
        ([p_list[0], p_list[2]], [p_list[1], p_list[3]]),
        ([p_list[0], p_list[3]], [p_list[1], p_list[2]]),
    ]

    best_score = -1e9
    best_a, best_b = [], []
    selected_ids = {player["id"] for player in p_list}

    for team_a, team_b in splits:
        team_a_ids = {player["id"] for player in team_a}
        team_b_ids = {player["id"] for player in team_b}
        invalid_lock = any(
            player["locked_partner_id"] in selected_ids
            and (
                (player["id"] in team_a_ids and player["locked_partner_id"] not in team_a_ids)
                or (player["id"] in team_b_ids and player["locked_partner_id"] not in team_b_ids)
            )
            for player in p_list
        )
        if invalid_lock:
            continue

        penalty = 0.0
        if team_a[0]["id"] in json.loads(team_a[1]["partner_history"]):
            penalty += 250
        if team_b[0]["id"] in json.loads(team_b[1]["partner_history"]):
            penalty += 250

        for pa in team_a:
            opp_hist = json.loads(pa["opponent_history"])
            for pb in team_b:
                if pb["id"] in opp_hist:
                    penalty += 80

        avg_a = (team_a[0]["rating"] + team_a[1]["rating"]) / 2.0
        avg_b = (team_b[0]["rating"] + team_b[1]["rating"]) / 2.0
        skill_gap = abs(avg_a - avg_b)

        penalty += skill_gap * (300 if mode == "AUTO_BALANCED" else 50)
        total = min_games_bonus + wait_bonus - penalty

        if total > best_score:
            best_score = total
            best_a = [p["id"] for p in team_a]
            best_b = [p["id"] for p in team_b]

    return best_score, best_a, best_b


def generate_next_match(conn):
    cur = conn.cursor()
    mode = cur.execute("SELECT mode FROM settings WHERE id=1").fetchone()["mode"]
    all_players = [
        dict(row) for row in cur.execute("SELECT * FROM players").fetchall()
    ]
    players_by_id = {player["id"]: player for player in all_players}
    waiting = [
        player for player in all_players if player["status"] == "WAITING"
    ]
    locked_pairs = []
    blocked_ids = set()

    for player in all_players:
        partner_id = player["locked_partner_id"]
        if not partner_id:
            continue
        partner = players_by_id.get(partner_id)
        if not partner:
            continue
        if player["status"] == "WAITING" and partner["status"] == "WAITING":
            locked_pairs.append((player["id"], partner_id))
        elif player["status"] in ("PENDING", "PAUSED") and partner["status"] == "WAITING":
            blocked_ids.add(partner_id)
        elif player["status"] == "WAITING" and partner["status"] != "WAITING":
            blocked_ids.add(player["id"])
    waiting = [player for player in waiting if player["id"] not in blocked_ids]

    if len(waiting) < 4:
        return None

    waiting.sort(key=lambda p: (p["games_played"], p["last_played_at"] or p["checked_in_at"]))
    pool = waiting[:10]
    pool_ids = {player["id"] for player in pool}
    for first_id, second_id in locked_pairs:
        if first_id in pool_ids and second_id not in pool_ids:
            partner = players_by_id[second_id]
            pool.append(partner)
            pool_ids.add(second_id)
        elif second_id in pool_ids and first_id not in pool_ids:
            partner = players_by_id[first_id]
            pool.append(partner)
            pool_ids.add(first_id)
    now = time.time()
    best = (-1e9, [], [])

    for comb in itertools.combinations(pool, 4):
        chosen = {player["id"] for player in comb}
        if any(
            (first_id in chosen) != (second_id in chosen)
            for first_id, second_id in locked_pairs
        ):
            continue
        sc, ta, tb = score_foursome(list(comb), mode, now)
        if sc > best[0]:
            best = (sc, ta, tb)

    if not best[1] or not best[2]:
        return None
    return {"team_a": best[1], "team_b": best[2]}


def locked_team_assignment_valid(cur, team_a, team_b):
    team_by_player = {
        player_id: "A" for player_id in team_a
    }
    team_by_player.update({player_id: "B" for player_id in team_b})
    selected_ids = set(team_by_player)

    for row in cur.execute("SELECT id, locked_partner_id FROM players").fetchall():
        player_id = row["id"]
        partner_id = row["locked_partner_id"]
        if not partner_id or (player_id not in selected_ids and partner_id not in selected_ids):
            continue
        if player_id not in selected_ids or partner_id not in selected_ids:
            return False
        if team_by_player[player_id] != team_by_player[partner_id]:
            return False
    return True


# ==========================================
# PAGE & API ROUTES
# ==========================================
@app.route("/")
def index():
    return render_template("index.html")


def admin_account_exists():
    conn = get_db()
    exists = conn.execute("SELECT 1 FROM admins WHERE id=1").fetchone() is not None
    conn.close()
    return exists


def safe_next_url(value):
    if value.startswith("/") and not value.startswith(("//", "/\\")):
        return value
    return "/"


@app.route("/setup", methods=["GET", "POST"])
def setup_page():
    if admin_account_exists():
        return redirect("/")
    if request.method == "GET":
        return render_template("setup.html")

    username = str(request.form.get("username", "")).strip()
    password = request.form.get("password", "")
    confirm_password = request.form.get("confirm_password", "")
    if len(username) < 3 or len(username) > 64:
        return render_template("setup.html", error="Username must be 3 to 64 characters.")
    if len(password) < 8:
        return render_template("setup.html", error="Password must be at least 8 characters.")
    if password != confirm_password:
        return render_template("setup.html", error="Passwords do not match.")

    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO admins (id, username, password_hash, created_at) VALUES (1, ?, ?, ?)",
            (username, generate_password_hash(password), time.time()),
        )
        conn.commit()
        admin_id = cur.lastrowid
    except sqlite3.IntegrityError:
        conn.close()
        return redirect(url_for("login_page"))
    conn.close()
    session.clear()
    session["admin_id"] = admin_id
    session["admin_username"] = username
    session.permanent = True
    return redirect("/")


@app.route("/login", methods=["GET", "POST"])
def login_page():
    if not admin_account_exists():
        return redirect(url_for("setup_page"))
    if session.get("admin_id"):
        return redirect(safe_next_url(request.args.get("next", "/")))
    if request.method == "GET":
        return render_template("login.html", next_url=safe_next_url(request.args.get("next", "/")))

    username = str(request.form.get("username", "")).strip()
    password = request.form.get("password", "")
    conn = get_db()
    admin = conn.execute(
        """SELECT id, username, password_hash, failed_attempts,
                  attempt_window_started_at, locked_until
           FROM admins WHERE id=1"""
    ).fetchone()
    now = time.time()
    if admin and admin["locked_until"] and admin["locked_until"] > now:
        conn.close()
        return render_template(
            "login.html",
            error="Too many failed attempts. Try again in 15 minutes.",
            next_url=safe_next_url(request.form.get("next", "/")),
        ), 429

    password_matches = admin and check_password_hash(admin["password_hash"], password)
    username_matches = admin and admin["username"].casefold() == username.casefold()
    if not admin or not (password_matches and username_matches):
        attempts = 0 if not admin else admin["failed_attempts"]
        window_started_at = None if not admin else admin["attempt_window_started_at"]
        if not window_started_at or now - window_started_at >= 15 * 60:
            attempts = 0
            window_started_at = now
        attempts += 1
        locked_until = now + 15 * 60 if attempts >= 5 else None
        if admin:
            conn.execute(
                """UPDATE admins
                   SET failed_attempts=?, attempt_window_started_at=?, locked_until=?
                   WHERE id=?""",
                (attempts, window_started_at, locked_until, admin["id"]),
            )
            conn.commit()
        conn.close()
        error = (
            "Too many failed attempts. Try again in 15 minutes."
            if locked_until
            else "Username or password is incorrect."
        )
        return render_template(
            "login.html",
            error=error,
            next_url=safe_next_url(request.form.get("next", "/")),
        ), 429 if locked_until else 200

    conn.execute(
        """UPDATE admins
           SET failed_attempts=0, attempt_window_started_at=NULL, locked_until=NULL
           WHERE id=?""",
        (admin["id"],),
    )
    conn.commit()
    conn.close()
    session.clear()
    session["admin_id"] = admin["id"]
    session["admin_username"] = admin["username"]
    session.permanent = True
    return redirect(safe_next_url(request.form.get("next", "/")))


@app.route("/account/password", methods=["GET", "POST"])
def account_password():
    if request.method == "GET":
        return render_template("password_change.html")

    current_password = request.form.get("current_password", "")
    new_password = request.form.get("new_password", "")
    confirm_password = request.form.get("confirm_password", "")
    if len(new_password) < 12:
        return render_template(
            "password_change.html",
            error="New password must be at least 12 characters.",
        )
    if new_password != confirm_password:
        return render_template("password_change.html", error="New passwords do not match.")

    conn = get_db()
    admin = conn.execute(
        "SELECT id, password_hash FROM admins WHERE id=?",
        (session.get("admin_id"),),
    ).fetchone()
    if not admin or not check_password_hash(admin["password_hash"], current_password):
        conn.close()
        return render_template("password_change.html", error="Current password is incorrect.")

    conn.execute(
        """UPDATE admins
           SET password_hash=?, failed_attempts=0,
               attempt_window_started_at=NULL, locked_until=NULL
           WHERE id=?""",
        (generate_password_hash(new_password), admin["id"]),
    )
    conn.commit()
    conn.close()
    return render_template("password_change.html", success="Password updated successfully.")


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login_page"))


@app.route("/players")
def players_page():
    return render_template("players.html")


@app.route("/sessions")
def sessions_page():
    return render_template("sessions.html")


@app.route("/api/sessions")
def api_sessions():
    conn = get_db()
    sessions = [
        dict(row) for row in conn.execute(
            """SELECT id, started_at, ended_at, player_count, match_count,
                      fee_per_player, amount_collected, unpaid_count
               FROM session_archives ORDER BY ended_at DESC"""
        ).fetchall()
    ]
    conn.close()
    return jsonify({"sessions": sessions})


@app.route("/api/sessions/<session_id>")
def api_session_details(session_id):
    conn = get_db()
    row = conn.execute(
        "SELECT * FROM session_archives WHERE id=?",
        (session_id,),
    ).fetchone()
    conn.close()
    if not row:
        return jsonify({"error": "Session archive not found."}), 404
    archive = dict(row)
    archive["players"] = json.loads(archive.pop("players_json"))
    archive["matches"] = json.loads(archive.pop("matches_json"))
    return jsonify(archive)


@app.route("/api/sessions/<session_id>", methods=["DELETE"])
def api_delete_session_archive(session_id):
    conn = get_db()
    cursor = conn.execute("DELETE FROM session_archives WHERE id=?", (session_id,))
    conn.commit()
    deleted = cursor.rowcount
    conn.close()
    if not deleted:
        return jsonify({"error": "Session archive not found."}), 404
    return jsonify({"ok": True})


def safe_csv_cell(value):
    text = "" if value is None else str(value)
    if text.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


@app.route("/api/players/export.csv")
def api_export_players():
    conn = get_db()
    rows = conn.execute(
        """SELECT p.id, p.name, p.status, p.games_played, p.wins, p.losses,
                  p.point_diff, p.payment_status,
                  COALESCE(partner.name, (
                      SELECT requester.name FROM players requester
                      WHERE requester.locked_partner_id=p.id LIMIT 1
                  )) AS partner_name,
                  p.checked_in_at, settings.session_fee
           FROM players p
           CROSS JOIN settings
           LEFT JOIN players partner ON partner.id=p.locked_partner_id
           ORDER BY p.name COLLATE NOCASE"""
    ).fetchall()
    conn.close()

    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow([
        "Player", "Status", "Games", "Wins", "Losses", "Point difference",
        "Payment", "Session fee", "Collected amount", "Outstanding amount",
        "Locked teammate", "Checked in",
    ])
    for row in rows:
        checked_in = (
            time.strftime("%Y-%m-%d %H:%M", time.localtime(row["checked_in_at"]))
            if row["checked_in_at"] else ""
        )
        writer.writerow([
            safe_csv_cell(row["name"]),
            row["status"],
            row["games_played"],
            row["wins"],
            row["losses"],
            row["point_diff"],
            row["payment_status"],
            row["session_fee"],
            row["session_fee"] if row["payment_status"] != "UNPAID" else 0,
            row["session_fee"] if row["payment_status"] == "UNPAID" else 0,
            safe_csv_cell(row["partner_name"]),
            checked_in,
        ])

    filename = f"dinkcvl-players-{time.strftime('%Y%m%d')}.csv"
    return send_file(
        io.BytesIO(output.getvalue().encode("utf-8-sig")),
        mimetype="text/csv",
        as_attachment=True,
        download_name=filename,
    )


@app.route("/api/backup/database")
def api_database_backup():
    source = get_db()
    backup = sqlite3.connect(":memory:")
    try:
        source.backup(backup)
        backup_data = backup.serialize()
    finally:
        backup.close()
        source.close()
    filename = f"dinkcvl-backup-{time.strftime('%Y%m%d-%H%M%S')}.sqlite3"
    return send_file(
        io.BytesIO(backup_data),
        mimetype="application/vnd.sqlite3",
        as_attachment=True,
        download_name=filename,
    )


def get_join_url():
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect(("8.8.8.8", 80))
        host_ip = probe.getsockname()[0]
        probe.close()
    except OSError:
        host_ip = socket.gethostbyname(socket.gethostname())
    return f"http://{host_ip}:5000/join"


@app.route("/join")
def join_page():
    return render_template("join.html")


def get_game_details(conn):
    row = conn.execute(
        """SELECT game_title, game_date, game_start_time, game_end_time,
                  game_location, game_details
           FROM settings WHERE id=1"""
    ).fetchone()
    return dict(row)


@app.route("/api/join/players")
def api_join_players():
    conn = get_db()
    players = conn.execute(
        """SELECT p.id, p.name, p.status FROM players p
           WHERE p.status IN ('WAITING', 'PENDING')
             AND p.locked_partner_id IS NULL
             AND NOT EXISTS (
                 SELECT 1 FROM players requester
                 WHERE requester.locked_partner_id = p.id
             )
           ORDER BY name COLLATE NOCASE"""
    ).fetchall()
    game_details = get_game_details(conn)
    conn.close()
    return jsonify({
        "players": [
            {"id": row["id"], "name": row["name"], "status": row["status"]}
            for row in players
        ],
        "event": game_details,
    })


@app.route("/live/<player_id>")
def player_live_page(player_id):
    conn = get_db()
    player = conn.execute(
        "SELECT status FROM players WHERE id=?",
        (player_id,),
    ).fetchone()
    conn.close()
    if not player or player["status"] not in ("WAITING", "STAGED", "PLAYING", "PAUSED"):
        return redirect("/join")
    return render_template("live.html", player_id=player_id)


@app.route("/payment")
def payment_page():
    player_id = request.args.get("player_id", "")
    return render_template("payment.html", player_id=player_id)


@app.route("/api/join", methods=["POST"])
def api_join():
    data = request.get_json(silent=True) or {}
    name = str(data.get("name", "")).strip()
    partner_id = str(data.get("partner_id", "")).strip() or None
    if not name:
        return jsonify({"error": "Player name is required."}), 400

    conn = get_db()
    cur = conn.cursor()
    existing = cur.execute(
        "SELECT * FROM players WHERE lower(name)=lower(?)",
        (name,),
    ).fetchone()
    now = time.time()
    if existing and existing["locked_partner_id"]:
        if partner_id and partner_id != existing["locked_partner_id"]:
            conn.close()
            return jsonify({"error": "Unlock the current partner from the player dashboard before choosing another."}), 409
        partner_id = existing["locked_partner_id"]

    if partner_id:
        partner = cur.execute(
            "SELECT id, status, locked_partner_id FROM players WHERE id=?",
            (partner_id,),
        ).fetchone()
        if not partner or partner["status"] not in ("WAITING", "PENDING"):
            conn.close()
            return jsonify({"error": "That player is not available to lock in."}), 400
        if existing and existing["id"] == partner_id:
            conn.close()
            return jsonify({"error": "You cannot lock in with yourself."}), 400
        if partner["locked_partner_id"] and (
            not existing or partner["locked_partner_id"] != existing["id"]
        ):
            conn.close()
            return jsonify({"error": "That player has already locked in with someone else."}), 409
        incoming_lock = cur.execute(
            "SELECT id FROM players WHERE locked_partner_id=? AND id!=?",
            (partner_id, existing["id"] if existing else ""),
        ).fetchone()
        if incoming_lock:
            conn.close()
            return jsonify({"error": "That player has already been requested by someone else."}), 409

    if existing:
        incoming_lock = cur.execute(
            "SELECT id FROM players WHERE locked_partner_id=?",
            (existing["id"],),
        ).fetchone()
        if incoming_lock and incoming_lock["id"] != partner_id:
            conn.close()
            return jsonify({"error": "Another player has already locked in with you."}), 409

    if existing:
        player_id = existing["id"]
        status = existing["status"]
        if status == "PLAYING":
            conn.close()
            return jsonify({"error": "You are already playing."}), 409
        if status == "STAGED":
            conn.close()
            return jsonify({"error": "You are already staged for a match."}), 409
        cur.execute(
            """UPDATE players SET status='PENDING', last_played_at=?,
               locked_partner_id=? WHERE id=?""",
            (now, partner_id, player_id),
        )
        conn.commit()
        conn.close()
        return jsonify({"ok": True, "id": player_id, "status": "PENDING"})

    row = cur.execute("SELECT MIN(games_played) AS minimum FROM players").fetchone()
    min_games = row["minimum"] if row and row["minimum"] is not None else 0
    player_id = str(uuid.uuid4())[:8]
    cur.execute(
        """INSERT INTO players
           (id, name, rating, status, games_played, checked_in_at, last_played_at, locked_partner_id)
           VALUES (?, ?, 3.5, 'PENDING', ?, ?, ?, ?)""",
        (player_id, name[:80], min_games, now, now, partner_id),
    )
    conn.commit()
    conn.close()
    return jsonify({"ok": True, "id": player_id, "status": "PENDING"})


@app.route("/api/checkin/qr")
def api_checkin_qr():
    join_url = get_join_url()
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=10,
        border=3,
    )
    qr.add_data(join_url)
    qr.make(fit=True)
    image = qr.make_image(fill_color="#101827", back_color="#ffffff")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    buffer.seek(0)
    return send_file(
        buffer,
        mimetype="image/png",
        as_attachment=False,
        download_name="dinkcvl-checkin.png",
    )


@app.route("/api/checkin/info")
def api_checkin_info():
    return jsonify({"join_url": get_join_url()})


PAYMENT_METHODS = [
    {"id": "gcash", "name": "GCash"},
    {"id": "cash", "name": "Cash"},
    {"id": "maya", "name": "Maya"},
    {"id": "maribank", "name": "MariBank"},
    {"id": "seabank", "name": "SeaBank"},
    {"id": "bpi", "name": "BPI"},
    {"id": "bdo", "name": "BDO"},
    {"id": "unionbank", "name": "UnionBank"},
    {"id": "gotyme", "name": "GoTyme"},
    {"id": "other", "name": "Other"},
]


def load_payment_config():
    try:
        with open(PAYMENT_CONFIG_PATH, "r", encoding="utf-8") as file:
            data = json.load(file)
        selected = [method for method in data.get("methods", []) if method in {item["id"] for item in PAYMENT_METHODS}]
        primary = data.get("primary_method")
        if primary not in selected:
            primary = selected[0] if selected else None
        return {"methods": selected, "primary_method": primary}
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {"methods": [], "primary_method": None}


def save_payment_config(methods, primary_method=None):
    os.makedirs(os.path.dirname(PAYMENT_CONFIG_PATH), exist_ok=True)
    if primary_method not in methods:
        primary_method = methods[0] if methods else None
    with open(PAYMENT_CONFIG_PATH, "w", encoding="utf-8") as file:
        json.dump({"methods": methods, "primary_method": primary_method}, file)


@app.route("/api/payment/options", methods=["GET"])
def api_payment_options():
    config = load_payment_config()
    selected = config["methods"]
    payments_dir = os.path.join(BASE_DIR, "static", "payments")
    methods = []
    for item in PAYMENT_METHODS:
        qr_path = os.path.join(payments_dir, f'{item["id"]}.png')
        uploaded = item["id"] != "cash" and os.path.isfile(qr_path)
        methods.append({
            **item,
            "enabled": item["id"] in selected,
            "uploaded": uploaded,
            "qr_url": f'/static/payments/{item["id"]}.png' if uploaded else None,
        })
    return jsonify({"methods": methods, "primary_method": config["primary_method"]})


@app.route("/api/payment/options", methods=["POST"])
def api_save_payment_options():
    data = request.get_json(silent=True) or {}
    requested = data.get("methods", [])
    primary_method = data.get("primary_method")
    valid_ids = {item["id"] for item in PAYMENT_METHODS}
    methods = [method for method in requested if method in valid_ids]
    save_payment_config(methods, primary_method)
    config = load_payment_config()
    return jsonify({"ok": True, "methods": methods, "primary_method": config["primary_method"]})


@app.route("/api/payment/qr/<method_id>", methods=["POST"])
def api_upload_payment_qr(method_id):
    if method_id not in {item["id"] for item in PAYMENT_METHODS}:
        return jsonify({"error": "Invalid payment method."}), 400
    if method_id == "cash":
        return jsonify({"error": "Cash payments do not use a QR code."}), 400
    uploaded = request.files.get("qr")
    if not uploaded or not uploaded.filename:
        return jsonify({"error": "Payment QR image is required."}), 400
    if not uploaded.mimetype.startswith("image/"):
        return jsonify({"error": "Please upload an image file."}), 400

    payments_dir = os.path.join(BASE_DIR, "static", "payments")
    os.makedirs(payments_dir, exist_ok=True)
    uploaded.save(os.path.join(payments_dir, f"{method_id}.png"))
    config = load_payment_config()
    if method_id not in config["methods"]:
        config["methods"].append(method_id)
        save_payment_config(config["methods"])
    return jsonify({"ok": True, "qr_url": f"/static/payments/{method_id}.png"})


@app.route("/api/checkin/status/<player_id>")
def api_checkin_status(player_id):
    conn = get_db()
    player = conn.execute(
        "SELECT id, status FROM players WHERE id=?",
        (player_id,),
    ).fetchone()
    conn.close()
    return jsonify({"player": dict(player) if player else None})


@app.route("/api/live/state")
def api_live_state():
    conn = get_db()
    game_details = get_game_details(conn)
    players = {
        row["id"]: {"name": row["name"], "status": row["status"]}
        for row in conn.execute("SELECT id, name, status FROM players").fetchall()
    }
    courts = []
    for row in conn.execute("SELECT * FROM courts ORDER BY id").fetchall():
        court = dict(row)
        court["team_a"] = json.loads(court["team_a"])
        court["team_b"] = json.loads(court["team_b"])
        courts.append(court)
    conn.close()
    return jsonify({"players": players, "courts": courts, "event": game_details})



@app.route("/api/state")
def api_state():
    conn = get_db()
    cur = conn.cursor()
    settings = dict(cur.execute("SELECT * FROM settings WHERE id=1").fetchone())
    players = {r["id"]: dict(r) for r in cur.execute("SELECT * FROM players").fetchall()}

    courts = []
    for c in cur.execute("SELECT * FROM courts ORDER BY id").fetchall():
        cd = dict(c)
        cd["team_a"] = json.loads(cd["team_a"])
        cd["team_b"] = json.loads(cd["team_b"])
        courts.append(cd)

    matches = []
    for m in cur.execute("SELECT * FROM matches ORDER BY played_at DESC LIMIT 20").fetchall():
        md = dict(m)
        md["team_a"] = json.loads(md["team_a"])
        md["team_b"] = json.loads(md["team_b"])
        matches.append(md)

    conn.close()
    return jsonify({"settings": settings, "players": players, "courts": courts, "matches": matches})


@app.route("/api/settings", methods=["POST"])
def api_settings():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"error": "Settings must be sent as an object."}), 400

    session_fee = None
    if "session_fee" in data:
        try:
            session_fee = float(data["session_fee"])
        except (TypeError, ValueError):
            return jsonify({"error": "Session fee must be a valid amount."}), 400
        if not math.isfinite(session_fee) or session_fee < 0 or session_fee > 1000000:
            return jsonify({"error": "Session fee must be between 0 and 1,000,000."}), 400

    event_updates = {}
    for key, label, maximum in (
        ("game_title", "Game title", 120),
        ("game_date", "Game date", 10),
        ("game_start_time", "Start time", 5),
        ("game_end_time", "End time", 5),
        ("game_location", "Game location", 160),
        ("game_details", "Game details", 500),
    ):
        if key not in data:
            continue
        value = data[key]
        if not isinstance(value, str):
            return jsonify({"error": f"{label} must be text."}), 400
        value = value.strip()
        if len(value) > maximum:
            return jsonify({"error": f"{label} must be {maximum} characters or fewer."}), 400
        event_updates[key] = value

    conn = get_db()
    cur = conn.cursor()
    current_schedule = cur.execute(
        "SELECT game_date, game_start_time, game_end_time FROM settings WHERE id=1"
    ).fetchone()
    game_date = event_updates.get("game_date", current_schedule["game_date"])
    start_time = event_updates.get("game_start_time", current_schedule["game_start_time"])
    end_time = event_updates.get("game_end_time", current_schedule["game_end_time"])
    schedule_changed = any(
        key in event_updates for key in ("game_date", "game_start_time", "game_end_time")
    )
    if schedule_changed and game_date:
        try:
            parsed_date = datetime.strptime(game_date, "%Y-%m-%d")
            if parsed_date.strftime("%Y-%m-%d") != game_date:
                raise ValueError
        except ValueError:
            conn.close()
            return jsonify({"error": "Enter a valid game date."}), 400
    if schedule_changed:
        for value, label in ((start_time, "Start"), (end_time, "End")):
            if not value:
                continue
            try:
                parsed_time = datetime.strptime(value, "%H:%M")
                if parsed_time.strftime("%H:%M") != value:
                    raise ValueError
            except ValueError:
                conn.close()
                return jsonify({"error": f"Enter a valid {label.lower()} time."}), 400
    if schedule_changed and bool(start_time) != bool(end_time):
        conn.close()
        return jsonify({"error": "Enter both start and end times."}), 400
    if schedule_changed and start_time and not game_date:
        conn.close()
        return jsonify({"error": "Choose a game date for the start and end times."}), 400
    if schedule_changed and start_time and end_time and start_time >= end_time:
        conn.close()
        return jsonify({"error": "End time must be later than start time."}), 400

    if "mode" in data:
        cur.execute("UPDATE settings SET mode=? WHERE id=1", (data["mode"],))
    if "court_count" in data:
        cur.execute("UPDATE settings SET court_count=? WHERE id=1", (int(data["court_count"]),))
    if session_fee is not None:
        cur.execute("UPDATE settings SET session_fee=? WHERE id=1", (session_fee,))
    if "game_title" in event_updates:
        cur.execute("UPDATE settings SET game_title=? WHERE id=1", (event_updates["game_title"],))
    if "game_location" in event_updates:
        cur.execute("UPDATE settings SET game_location=? WHERE id=1", (event_updates["game_location"],))
    if "game_details" in event_updates:
        cur.execute("UPDATE settings SET game_details=? WHERE id=1", (event_updates["game_details"],))
    if "game_date" in event_updates:
        cur.execute("UPDATE settings SET game_date=? WHERE id=1", (event_updates["game_date"],))
    if "game_start_time" in event_updates:
        cur.execute("UPDATE settings SET game_start_time=? WHERE id=1", (event_updates["game_start_time"],))
    if "game_end_time" in event_updates:
        cur.execute("UPDATE settings SET game_end_time=? WHERE id=1", (event_updates["game_end_time"],))
    if any(key in event_updates for key in ("game_date", "game_start_time", "game_end_time")):
        legacy_datetime = f"{game_date}T{start_time}" if game_date and start_time else ""
        cur.execute("UPDATE settings SET game_datetime=? WHERE id=1", (legacy_datetime,))
    if event_updates:
        cur.execute("UPDATE settings SET game_info_saved=1 WHERE id=1")
    conn.commit()
    sync_courts(conn)
    conn.close()
    return jsonify({"ok": True})


@app.route("/api/players", methods=["POST"])
def api_add_player():
    data = request.json
    conn = get_db()
    cur = conn.cursor()
    row = cur.execute("SELECT MIN(games_played) as mg FROM players").fetchone()
    min_games = row["mg"] if row and row["mg"] is not None else 0

    pid = str(uuid.uuid4())[:8]
    now = time.time()
    cur.execute(
        """INSERT INTO players (id, name, rating, status, games_played, checked_in_at, last_played_at)
           VALUES (?, ?, ?, 'WAITING', ?, ?, ?)""",
        (pid, data["name"].strip(), float(data.get("rating", 3.5)), min_games, now, now),
    )
    conn.commit()
    conn.close()
    return jsonify({"id": pid})


@app.route("/api/players/demo", methods=["POST"])
def api_demo_players():
    demo = [
        ("Alex M.", 4.0), ("Jamie L.", 3.5), ("Chris P.", 4.25), ("Taylor R.", 3.75),
        ("Jordan K.", 3.5), ("Sam W.", 4.0), ("Casey B.", 3.25), ("Morgan T.", 3.75),
        ("Riley D.", 4.5), ("Drew S.", 3.0), ("Avery N.", 3.5), ("Quinn H.", 4.0),
    ]
    conn = get_db()
    cur = conn.cursor()
    now = time.time()
    for name, rating in demo:
        cur.execute(
            """INSERT INTO players (id, name, rating, status, games_played, checked_in_at, last_played_at)
               VALUES (?, ?, ?, 'WAITING', 0, ?, ?)""",
            (str(uuid.uuid4())[:8], name, rating, now, now),
        )
    conn.commit()
    conn.close()
    return jsonify({"ok": True})


@app.route("/api/players/<pid>/toggle-pause", methods=["POST"])
def api_toggle_pause(pid):
    conn = get_db()
    cur = conn.cursor()
    p = cur.execute("SELECT status FROM players WHERE id=?", (pid,)).fetchone()
    if not p:
        conn.close()
        return jsonify({"error": "Player not found."}), 404
    if p["status"] not in ("WAITING", "PAUSED", "STAGED"):
        conn.close()
        return jsonify({"error": "Only waiting, staged, or paused players can be paused."}), 400

    new_status = "PAUSED" if p["status"] in ("WAITING", "STAGED") else "WAITING"
    cur.execute(
        "UPDATE players SET status=?, last_played_at=? WHERE id=?",
        (new_status, time.time(), pid),
    )
    conn.commit()
    conn.close()
    return jsonify({"ok": True, "status": new_status})


@app.route("/api/players/<pid>", methods=["DELETE"])
def api_delete_player(pid):
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        "DELETE FROM players WHERE id=? AND status IN ('PENDING', 'WAITING', 'PAUSED')",
        (pid,),
    )
    deleted = cur.rowcount > 0
    if deleted:
        cur.execute(
            "UPDATE players SET locked_partner_id=NULL WHERE locked_partner_id=?",
            (pid,),
        )
    conn.commit()
    conn.close()
    if not deleted:
        return jsonify({"error": "Player request not found or cannot be removed."}), 404
    return jsonify({"ok": True})


@app.route("/api/players/<pid>/approve", methods=["POST"])
def api_approve_player(pid):
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        "UPDATE players SET status='WAITING', last_played_at=? WHERE id=? AND status='PENDING'",
        (time.time(), pid),
    )
    approved = cur.rowcount > 0
    conn.commit()
    conn.close()
    if not approved:
        return jsonify({"error": "Pending player request not found."}), 404
    return jsonify({"ok": True, "status": "WAITING"})


@app.route("/api/players/<pid>/payment", methods=["POST"])
def api_update_player_payment(pid):
    data = request.get_json(silent=True) or {}
    payment_status = str(data.get("payment_status", "")).upper()
    if payment_status not in ("UNPAID", "CASH", "ONLINE"):
        return jsonify({"error": "Choose Unpaid, Cash, or Online."}), 400

    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        "UPDATE players SET payment_status=? WHERE id=?",
        (payment_status, pid),
    )
    updated = cur.rowcount > 0
    conn.commit()
    conn.close()
    if not updated:
        return jsonify({"error": "Player not found."}), 404
    return jsonify({"ok": True, "payment_status": payment_status})


@app.route("/api/players/<pid>/lock-partner", methods=["POST"])
def api_lock_player_partner(pid):
    data = request.get_json(silent=True) or {}
    partner_id = str(data.get("partner_id") or "").strip() or None
    conn = get_db()
    cur = conn.cursor()
    player = cur.execute(
        "SELECT id, status, locked_partner_id FROM players WHERE id=?",
        (pid,),
    ).fetchone()
    if not player:
        conn.close()
        return jsonify({"error": "Player not found."}), 404

    related_rows = cur.execute(
        """SELECT id, status FROM players
           WHERE id=? OR locked_partner_id=?""",
        (pid, pid),
    ).fetchall()
    if player["locked_partner_id"]:
        related_rows += cur.execute(
            "SELECT id, status FROM players WHERE id=?",
            (player["locked_partner_id"],),
        ).fetchall()
    if any(row["status"] in ("STAGED", "PLAYING") for row in related_rows):
        conn.close()
        return jsonify({"error": "Lock-ins can only be changed when the players are not staged or playing."}), 409

    if not partner_id:
        cur.execute(
            "UPDATE players SET locked_partner_id=NULL WHERE id=? OR locked_partner_id=?",
            (pid, pid),
        )
        if player["locked_partner_id"]:
            cur.execute(
                "UPDATE players SET locked_partner_id=NULL WHERE id=? AND locked_partner_id=?",
                (player["locked_partner_id"], pid),
            )
        conn.commit()
        conn.close()
        return jsonify({"ok": True, "partner_id": None})

    if partner_id == pid:
        conn.close()
        return jsonify({"error": "A player cannot lock in with themselves."}), 400

    partner = cur.execute(
        "SELECT id, status, locked_partner_id FROM players WHERE id=?",
        (partner_id,),
    ).fetchone()
    if not partner:
        conn.close()
        return jsonify({"error": "Partner not found."}), 404
    if partner["status"] in ("STAGED", "PLAYING"):
        conn.close()
        return jsonify({"error": "Lock-ins can only be changed when the players are not staged or playing."}), 409
    if player["locked_partner_id"] and player["locked_partner_id"] != partner_id:
        conn.close()
        return jsonify({"error": "Unlock the current partner before choosing another."}), 409
    if partner["locked_partner_id"] and partner["locked_partner_id"] != pid:
        conn.close()
        return jsonify({"error": "That player is already locked in with someone else."}), 409

    other_request = cur.execute(
        """SELECT id FROM players
           WHERE locked_partner_id IN (?, ?) AND id NOT IN (?, ?)""",
        (pid, partner_id, pid, partner_id),
    ).fetchone()
    if other_request:
        conn.close()
        return jsonify({"error": "One of these players is already locked in with someone else."}), 409

    cur.execute("UPDATE players SET locked_partner_id=? WHERE id=?", (partner_id, pid))
    cur.execute("UPDATE players SET locked_partner_id=? WHERE id=?", (pid, partner_id))
    conn.commit()
    conn.close()
    return jsonify({"ok": True, "partner_id": partner_id})


@app.route("/api/courts/<int:cid>/auto-stage", methods=["POST"])
def api_auto_stage(cid):
    conn = get_db()
    cur = conn.cursor()
    court = cur.execute("SELECT * FROM courts WHERE id=?", (cid,)).fetchone()
    if not court:
        conn.close()
        return jsonify({"error": "Court not found."}), 404
    if court["status"] == "IN_PROGRESS":
        conn.close()
        return jsonify({"error": "Court is already in progress."}), 400

    staged_ids = []
    paused_ids = []
    if court["status"] == "STAGED":
        staged_ids = json.loads(court["team_a"]) + json.loads(court["team_b"])
        for pid in staged_ids:
            player = cur.execute("SELECT status FROM players WHERE id=?", (pid,)).fetchone()
            if player and player["status"] == "PAUSED":
                paused_ids.append(pid)
            elif player:
                cur.execute("UPDATE players SET status='WAITING' WHERE id=?", (pid,))
            else:
                continue
        for pid in paused_ids:
            if pid in staged_ids:
                staged_ids.remove(pid)
        conn.commit()

    match = generate_next_match(conn)
    if not match:
        if staged_ids:
            for pid in staged_ids:
                cur.execute("UPDATE players SET status='STAGED' WHERE id=?", (pid,))
        if court["status"] == "STAGED":
            team_a = [pid for pid in json.loads(court["team_a"]) if pid not in paused_ids]
            team_b = [pid for pid in json.loads(court["team_b"]) if pid not in paused_ids]
            cur.execute(
                "UPDATE courts SET team_a=?, team_b=? WHERE id=?",
                (json.dumps(team_a), json.dumps(team_b), cid),
            )
            conn.commit()
        conn.close()
        return jsonify({"error": "At least 4 waiting players are required."}), 400

    for pid in match["team_a"] + match["team_b"]:
        cur.execute("UPDATE players SET status='STAGED' WHERE id=?", (pid,))

    cur.execute(
        "UPDATE courts SET status='STAGED', team_a=?, team_b=? WHERE id=?",
        (json.dumps(match["team_a"]), json.dumps(match["team_b"]), cid),
    )
    conn.commit()
    conn.close()
    return jsonify({"ok": True})


@app.route("/api/courts/<int:cid>/teams", methods=["POST"])
def api_update_staged_teams(cid):
    data = request.get_json(silent=True) or {}
    team_a = data.get("team_a")
    team_b = data.get("team_b")
    if not isinstance(team_a, list) or not isinstance(team_b, list):
        return jsonify({"error": "Choose two players for each team."}), 400
    player_ids = team_a + team_b
    if len(team_a) != 2 or len(team_b) != 2 or len(set(player_ids)) != 4:
        return jsonify({"error": "Choose four different players, two per team."}), 400

    conn = get_db()
    cur = conn.cursor()
    court = cur.execute(
        "SELECT * FROM courts WHERE id=?",
        (cid,),
    ).fetchone()
    if not court or court["status"] != "STAGED":
        conn.close()
        return jsonify({"error": "Teams can only be edited before a match starts."}), 400

    current_ids = set(json.loads(court["team_a"]) + json.loads(court["team_b"]))
    other_staged_ids = set()
    for other in cur.execute(
        "SELECT id, team_a, team_b FROM courts WHERE status='STAGED' AND id!=?",
        (cid,),
    ).fetchall():
        other_staged_ids.update(json.loads(other["team_a"]) + json.loads(other["team_b"]))

    for player_id in player_ids:
        player = cur.execute(
            "SELECT status FROM players WHERE id=?",
            (player_id,),
        ).fetchone()
        if not player or player_id in other_staged_ids:
            conn.close()
            return jsonify({"error": "One or more selected players are unavailable."}), 400
        if player["status"] not in ("WAITING", "STAGED") and not (
            player_id in current_ids and player["status"] == "PAUSED"
        ):
            conn.close()
            return jsonify({"error": "Choose only waiting players or players in this staged match."}), 400

    if not locked_team_assignment_valid(cur, team_a, team_b):
        conn.close()
        return jsonify({"error": "Locked partners must be selected together and placed on the same team."}), 400

    for player_id in current_ids - set(player_ids):
        cur.execute(
            "UPDATE players SET status='WAITING' WHERE id=? AND status='STAGED'",
            (player_id,),
        )
    for player_id in player_ids:
        cur.execute(
            "UPDATE players SET status='STAGED' WHERE id=? AND status='WAITING'",
            (player_id,),
        )

    cur.execute(
        "UPDATE courts SET team_a=?, team_b=? WHERE id=?",
        (json.dumps(team_a), json.dumps(team_b), cid),
    )
    conn.commit()
    conn.close()
    return jsonify({"ok": True})


@app.route("/api/courts/<int:cid>/start", methods=["POST"])
def api_start_match(cid):
    conn = get_db()
    cur = conn.cursor()
    court = cur.execute("SELECT * FROM courts WHERE id=?", (cid,)).fetchone()
    if not court or court["status"] != "STAGED":
        conn.close()
        return jsonify({"error": "Court must be staged first."}), 400
    
    player_ids = json.loads(court["team_a"]) + json.loads(court["team_b"])
    for pid in player_ids:
        player = cur.execute("SELECT status FROM players WHERE id=?", (pid,)).fetchone()
        if player and player["status"] == "PAUSED":
            conn.close()
            return jsonify({"error": "A paused player is still in this match. Re-roll first."}), 400

    for pid in player_ids:
        cur.execute("UPDATE players SET status='PLAYING' WHERE id=?", (pid,))

    cur.execute("UPDATE courts SET status='IN_PROGRESS', started_at=? WHERE id=?", (time.time(), cid))
    conn.commit()
    conn.close()
    return jsonify({"ok": True})


@app.route("/api/courts/<int:cid>/clear", methods=["POST"])
def api_clear_court(cid):
    conn = get_db()
    cur = conn.cursor()
    court = cur.execute("SELECT * FROM courts WHERE id=?", (cid,)).fetchone()
    if court:
        for pid in json.loads(court["team_a"]) + json.loads(court["team_b"]):
            cur.execute("UPDATE players SET status='WAITING' WHERE id=?", (pid,))
        cur.execute("UPDATE courts SET status='EMPTY', team_a='[]', team_b='[]', started_at=NULL WHERE id=?", (cid,))
        conn.commit()
    conn.close()
    return jsonify({"ok": True})


@app.route("/api/matches/complete", methods=["POST"])
def api_complete_match():
    data = request.json
    cid = int(data["court_id"])
    score_a = int(data["score_a"])
    score_b = int(data["score_b"])

    conn = get_db()
    cur = conn.cursor()
    court = cur.execute("SELECT * FROM courts WHERE id=?", (cid,)).fetchone()
    if not court or court["status"] != "IN_PROGRESS":
        conn.close()
        return jsonify({"error": "Court is not active."}), 400

    team_a = json.loads(court["team_a"])
    team_b = json.loads(court["team_b"])
    mode = cur.execute("SELECT mode FROM settings WHERE id=1").fetchone()["mode"]
    now = time.time()
    a_won = score_a > score_b

    cur.execute(
        """INSERT INTO matches (id, court_id, team_a, team_b, score_a, score_b, played_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (str(uuid.uuid4())[:8], cid, json.dumps(team_a), json.dumps(team_b), score_a, score_b, now),
    )

    def update_team(t_ids, o_ids, won, diff):
        for i, pid in enumerate(t_ids):
            partner = t_ids[1 - i]
            p = dict(cur.execute("SELECT * FROM players WHERE id=?", (pid,)).fetchone())
            p_hist = (json.loads(p["partner_history"]) + [partner])[-6:]
            o_hist = (json.loads(p["opponent_history"]) + o_ids)[-12:]
            streak = (p["streak"] + 1) if won else 0
            cur.execute(
                """UPDATE players SET status='WAITING', games_played=games_played+1,
                   wins=wins+?, losses=losses+?, point_diff=point_diff+?, streak=?,
                   last_played_at=?, partner_history=?, opponent_history=? WHERE id=?""",
                (1 if won else 0, 0 if won else 1, diff, streak, now, json.dumps(p_hist), json.dumps(o_hist), pid),
            )

    update_team(team_a, team_b, a_won, score_a - score_b)
    update_team(team_b, team_a, not a_won, score_b - score_a)

    if mode == "WINNERS_STAY":
        winners = team_a if a_won else team_b
        waiting = [
            dict(r)
            for r in cur.execute("SELECT * FROM players WHERE status='WAITING'").fetchall()
            if r["id"] not in winners
        ]
        waiting.sort(key=lambda x: (x["games_played"], x["last_played_at"] or x["checked_in_at"]))
        if len(waiting) >= 2:
            challengers = next(
                (
                    [candidate[0]["id"], candidate[1]["id"]]
                    for candidate in itertools.combinations(waiting, 2)
                    if locked_team_assignment_valid(
                        cur, winners, [candidate[0]["id"], candidate[1]["id"]]
                    )
                ),
                None,
            )
            if challengers:
                for pid in winners + challengers:
                    cur.execute("UPDATE players SET status='STAGED' WHERE id=?", (pid,))
                cur.execute(
                    "UPDATE courts SET status='STAGED', team_a=?, team_b=?, started_at=NULL WHERE id=?",
                    (json.dumps(winners), json.dumps(challengers), cid),
                )
                conn.commit()
                conn.close()
                return jsonify({"ok": True})

    cur.execute("UPDATE courts SET status='EMPTY', team_a='[]', team_b='[]', started_at=NULL WHERE id=?", (cid,))
    conn.commit()
    conn.close()
    return jsonify({"ok": True})


@app.route("/api/reset", methods=["POST"])
def api_reset():
    conn = get_db()
    cur = conn.cursor()
    now = time.time()
    session = cur.execute(
        "SELECT session_fee, session_started_at FROM settings WHERE id=1"
    ).fetchone()
    player_rows = cur.execute(
        """SELECT p.id, p.name, p.status, p.games_played, p.wins, p.losses,
                  p.point_diff, p.payment_status, p.locked_partner_id
           FROM players p ORDER BY p.name COLLATE NOCASE"""
    ).fetchall()
    player_names = {row["id"]: row["name"] for row in player_rows}
    players_snapshot = [
        {
            "id": row["id"],
            "name": row["name"],
            "status": row["status"],
            "games_played": row["games_played"],
            "wins": row["wins"],
            "losses": row["losses"],
            "point_diff": row["point_diff"],
            "payment_status": row["payment_status"],
            "locked_partner": player_names.get(row["locked_partner_id"]),
        }
        for row in player_rows
    ]
    match_rows = cur.execute(
        """SELECT id, court_id, team_a, team_b, score_a, score_b, played_at
           FROM matches ORDER BY played_at"""
    ).fetchall()
    matches_snapshot = [
        {
            "id": row["id"],
            "court_id": row["court_id"],
            "team_a": json.loads(row["team_a"]),
            "team_b": json.loads(row["team_b"]),
            "score_a": row["score_a"],
            "score_b": row["score_b"],
            "played_at": row["played_at"],
        }
        for row in match_rows
    ]
    paid_count = sum(player["payment_status"] != "UNPAID" for player in players_snapshot)
    if players_snapshot or matches_snapshot:
        cur.execute(
            """INSERT INTO session_archives
               (id, started_at, ended_at, player_count, match_count, fee_per_player,
                amount_collected, unpaid_count, players_json, matches_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                str(uuid.uuid4()),
                session["session_started_at"] or now,
                now,
                len(players_snapshot),
                len(matches_snapshot),
                session["session_fee"],
                paid_count * session["session_fee"],
                len(players_snapshot) - paid_count,
                json.dumps(players_snapshot),
                json.dumps(matches_snapshot),
            ),
        )
    cur.execute("DELETE FROM players")
    cur.execute("DELETE FROM matches")
    cur.execute(
        "UPDATE courts SET status='EMPTY', team_a='[]', team_b='[]', started_at=NULL"
    )
    cur.execute(
        "UPDATE settings SET session_fee=0, session_started_at=? WHERE id=1",
        (now,),
    )
    conn.commit()
    conn.close()
    return jsonify({"ok": True})


if __name__ == "__main__":
    init_db()
    app.run(host="0.0.0.0", debug=True, port=5000)