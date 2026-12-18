"""IronBox Fitness - rezervační systém (maturitní práce). Flask + SQLite."""
import csv
import io
import os
import secrets
import sqlite3
from collections import Counter
from datetime import date, datetime, timedelta
from functools import wraps
from urllib.parse import urlparse

from flask import (Response, Flask, flash, g, redirect, render_template, request,
                   session, url_for, abort)
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE, "ironbox.db")


def load_secret_key():
    """SECRET_KEY z prostředí (Render ho generuje). Lokálně se náhodný klíč
    jednou vytvoří a uloží do souboru .secret_key (není ve verzování)."""
    key = os.environ.get("SECRET_KEY")
    if key:
        return key
    path = os.path.join(BASE, ".secret_key")
    try:
        with open(path) as f:
            key = f.read().strip()
        if key:
            return key
    except OSError:
        pass
    key = secrets.token_hex(32)
    try:
        with open(path, "w") as f:
            f.write(key)
    except OSError:
        pass  # např. jen pro čtení: klíč platí do restartu
    return key


app.secret_key = load_secret_key()
app.config.update(SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_HTTPONLY=True)
FMT = "%Y-%m-%d %H:%M"
DNY = ["Po", "Út", "St", "Čt", "Pá", "So", "Ne"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  email TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  is_admin INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS classes(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL, description TEXT, emoji TEXT);
CREATE TABLE IF NOT EXISTS sessions(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  class_id INTEGER NOT NULL REFERENCES classes(id),
  trainer TEXT NOT NULL,
  starts_at TEXT NOT NULL,
  capacity INTEGER NOT NULL CHECK(capacity > 0));
CREATE TABLE IF NOT EXISTS bookings(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  created_at TEXT NOT NULL,
  UNIQUE(user_id, session_id));
CREATE TABLE IF NOT EXISTS waitlist(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  UNIQUE(user_id, session_id));
CREATE TABLE IF NOT EXISTS ratings(
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  stars INTEGER NOT NULL CHECK(stars BETWEEN 1 AND 5),
  PRIMARY KEY(user_id, session_id));
CREATE TABLE IF NOT EXISTS notifications(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  text TEXT NOT NULL, created_at TEXT NOT NULL, seen INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL, email TEXT NOT NULL, body TEXT NOT NULL, created_at TEXT NOT NULL);
"""


def csrf():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


app.jinja_env.globals["csrf"] = csrf


@app.before_request
def csrf_protect():
    if request.method == "POST":
        sent = request.form.get("csrf", "").encode()
        if not session.get("csrf") or not secrets.compare_digest(sent, session["csrf"].encode()):
            abort(400)


DEFAULT_ADMIN_PW = "admin123"


@app.before_request
def force_admin_password_change():
    """Dokud má admin výchozí heslo, nepustí ho do administrace."""
    if request.endpoint and request.endpoint.startswith("admin") and session.get("uid"):
        u = current_user()
        if u and u["is_admin"] and check_password_hash(u["password_hash"], DEFAULT_ADMIN_PW):
            flash("Nejdřív změň výchozí heslo administrátora.", "err")
            return redirect(url_for("profile"))


def back(default):
    """Přesměrování zpět, ale jen na adresu v naší aplikaci (ochrana před open redirect)."""
    ref = request.referrer
    if ref:
        p = urlparse(ref)
        if p.netloc == request.host:
            return ref
    return url_for(default)


@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
def error(e):
    return render_template("error.html", e=e), e.code


def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys=ON")
    return g.db


@app.teardown_appcontext
def close_db(_):
    d = g.pop("db", None)
    if d:
        d.close()


CLASSES = [  # (název, popis, emoji, klíč obrázku)
    ("CrossFit", "Intenzivní funkční trénink pro všechny úrovně.", "🏋️", "crossfit"),
    ("Silový trénink", "Základní cviky s velkými činkami pod vedením trenéra.", "💪", "silovy"),
    ("HIIT", "Krátký intervalový trénink na 45 minut.", "🔥", "hiit"),
    ("Jóga a mobilita", "Protažení, uvolnění a regenerace.", "🧘", "joga"),
    ("Spinning", "Jízda na kole v rytmu hudby, skvělé na kondici a vytrvalost.", "🚴", "spinning"),
    ("Box", "Základy boxu, práce na pytli a kondiční kombinace pro začátečníky.", "🥊", "box"),
    ("Pilates", "Posilování středu těla, správné držení a pohyblivost páteře.", "🤸", "pilates"),
    ("Zumba", "Taneční lekce plná latinskoamerických rytmů, bez nutnosti umět tančit.", "💃", "zumba"),
]
ART = {n: k for n, _, _, k in CLASSES}
# týdenní vzor: den (0 = pondělí) -> (lekce, trenér, hodina, minuta, kapacita)
PLAN = {
    0: [("Jóga a mobilita", "Eva Dvořáková", 7, 0, 15), ("Silový trénink", "Petr Novák", 17, 0, 10),
        ("Spinning", "Tomáš Kříž", 18, 30, 14)],
    1: [("CrossFit", "Martin Beneš", 6, 30, 12), ("HIIT", "Jana Svobodová", 17, 0, 12),
        ("Pilates", "Lucie Horáková", 18, 30, 12)],
    2: [("Box", "Tomáš Kříž", 17, 0, 12), ("Zumba", "Lucie Horáková", 18, 30, 20),
        ("Silový trénink", "Martin Beneš", 19, 30, 10)],
    3: [("Spinning", "Tomáš Kříž", 6, 30, 14), ("CrossFit", "Petr Novák", 17, 30, 12),
        ("Jóga a mobilita", "Eva Dvořáková", 19, 0, 15)],
    4: [("HIIT", "Jana Svobodová", 7, 0, 12), ("Pilates", "Lucie Horáková", 16, 30, 12),
        ("Box", "Tomáš Kříž", 18, 0, 12)],
    5: [("CrossFit", "Martin Beneš", 9, 0, 12), ("Zumba", "Lucie Horáková", 10, 30, 20),
        ("Jóga a mobilita", "Eva Dvořáková", 12, 0, 15)],
    6: [("Silový trénink", "Petr Novák", 10, 0, 10), ("Pilates", "Lucie Horáková", 11, 30, 12)],
}


def init_db():
    con = sqlite3.connect(DB)
    con.executescript(SCHEMA)
    try:  # migrace starších databází
        con.execute("ALTER TABLE users ADD COLUMN credits INTEGER NOT NULL DEFAULT 5")
    except sqlite3.OperationalError:
        pass
    # ukázková data: chybějící lekce se doplní, termíny se vygenerují, když jich je málo
    for n, d, e, _ in CLASSES:
        if not con.execute("SELECT 1 FROM classes WHERE name=?", (n,)).fetchone():
            con.execute("INSERT INTO classes(name,description,emoji) VALUES(?,?,?)", (n, d, e))
    now = datetime.now().strftime(FMT)
    if con.execute("SELECT COUNT(*) FROM sessions WHERE starts_at>?", (now,)).fetchone()[0] < 10:
        cid = {r[1]: r[0] for r in con.execute("SELECT id,name FROM classes")}
        day0 = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        for k in range(1, 22):  # tři týdny dopředu
            day = day0 + timedelta(days=k)
            for name, trainer, h, m, cap in PLAN[day.weekday()]:
                t = day.replace(hour=h, minute=m).strftime(FMT)
                if not con.execute("SELECT 1 FROM sessions WHERE class_id=? AND starts_at=?",
                                   (cid[name], t)).fetchone():
                    con.execute("INSERT INTO sessions(class_id,trainer,starts_at,capacity) VALUES(?,?,?,?)",
                                (cid[name], trainer, t, cap))
    if not con.execute("SELECT 1 FROM users").fetchone():
        con.execute("INSERT INTO users(name,email,password_hash,is_admin) VALUES(?,?,?,1)",
                    ("Admin", "admin@ironbox.cz", generate_password_hash("admin123")))
    con.commit()
    con.close()


@app.template_filter("art")
def art_key(name):
    """Klíč obrázku lekce (crossfit, silovy, ...); neznámé lekce dostanou výchozí vzhled."""
    return ART.get(name, "default")


@app.template_filter("slug")
def slug(s):
    import unicodedata
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return "-".join(s.lower().split())


@app.template_filter("fmt")
def fmt(s):
    d = datetime.strptime(s, FMT)
    return f"{DNY[d.weekday()]} {d.day}. {d.month}. {d:%H:%M}"


@app.context_processor
def inject_user():
    u = current_user()
    notes = []
    if u:
        notes = db().execute("SELECT text FROM notifications WHERE user_id=? AND seen=0 ORDER BY id",
                             (u["id"],)).fetchall()
        if notes:
            db().execute("UPDATE notifications SET seen=1 WHERE user_id=?", (u["id"],))
            db().commit()
    return {"user": u, "notes": notes}


def current_user():
    uid = session.get("uid")
    if not uid:
        return None
    return db().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()


def login_required(admin=False):
    def deco(f):
        @wraps(f)
        def wrap(*a, **kw):
            u = current_user()
            if not u:
                flash("Nejdřív se přihlaš.", "err")
                return redirect(url_for("login"))
            if admin and not u["is_admin"]:
                abort(403)
            return f(*a, **kw)
        return wrap
    return deco


SESSION_SQL = """
SELECT s.*, c.name AS cname, c.emoji,
  (SELECT COUNT(*) FROM bookings b WHERE b.session_id=s.id) AS taken,
  (SELECT COUNT(*) FROM bookings b WHERE b.session_id=s.id AND b.user_id=?1) AS mine,
  (SELECT COUNT(*) FROM waitlist w WHERE w.session_id=s.id AND w.user_id=?1) AS wl
FROM sessions s JOIN classes c ON c.id=s.class_id
WHERE s.starts_at > ?2 {extra} ORDER BY s.starts_at"""


@app.route("/")
def index():
    uid = session.get("uid", 0)
    cid = request.args.get("lekce", type=int)
    extra, args = ("AND s.class_id=?3", [uid, datetime.now().strftime(FMT), cid]) if cid \
        else ("", [uid, datetime.now().strftime(FMT)])
    sessions = db().execute(SESSION_SQL.format(extra=extra), args).fetchall()
    classes = db().execute("""SELECT c.*,
        (SELECT ROUND(AVG(r.stars),1) FROM ratings r JOIN sessions s ON s.id=r.session_id WHERE s.class_id=c.id) AS avg_rating,
        (SELECT COUNT(*) FROM ratings r JOIN sessions s ON s.id=r.session_id WHERE s.class_id=c.id) AS n_rating
        FROM classes c""").fetchall()
    q = lambda sql: db().execute(sql).fetchone()[0]
    stats = dict(classes=q("SELECT COUNT(*) FROM classes"),
                 trainers=q("SELECT COUNT(DISTINCT trainer) FROM sessions"),
                 sessions=q("SELECT COUNT(*) FROM sessions WHERE starts_at > '%s'" % datetime.now().strftime(FMT)),
                 members=q("SELECT COUNT(*) FROM users"))
    trainers = db().execute("""SELECT s.trainer AS name, COUNT(*) AS n,
        GROUP_CONCAT(DISTINCT c.name) AS classes
        FROM sessions s JOIN classes c ON c.id=s.class_id GROUP BY s.trainer ORDER BY n DESC""").fetchall()
    return render_template("index.html", sessions=sessions, classes=classes, cid=cid, stats=stats,
                           trainers=trainers)


@app.route("/lekce/<int:cid>")
def class_detail(cid):
    c = db().execute("""SELECT c.*,
        (SELECT ROUND(AVG(r.stars),1) FROM ratings r JOIN sessions s ON s.id=r.session_id WHERE s.class_id=c.id) AS avg_rating,
        (SELECT COUNT(*) FROM ratings r JOIN sessions s ON s.id=r.session_id WHERE s.class_id=c.id) AS n_rating
        FROM classes c WHERE c.id=?""", (cid,)).fetchone() or abort(404)
    sessions = db().execute(SESSION_SQL.format(extra="AND s.class_id=?3"),
                            (session.get("uid", 0), datetime.now().strftime(FMT), cid)).fetchall()
    trainers = sorted({s["trainer"] for s in sessions})
    idx = [r["id"] for r in db().execute("SELECT id FROM classes ORDER BY id")].index(cid)
    return render_template("lekce.html", c=c, sessions=sessions, trainers=trainers, idx=idx)


@app.route("/tyden")
def week():
    off = min(max(request.args.get("t", 0, type=int), 0), 8)
    today = date.today()
    monday = today - timedelta(days=today.weekday()) + timedelta(weeks=off)
    start = monday.strftime("%Y-%m-%d 00:00")
    end = (monday + timedelta(days=7)).strftime("%Y-%m-%d 00:00")
    rows = db().execute(SESSION_SQL.format(extra="AND s.starts_at>=?3 AND s.starts_at<?4"),
                        (session.get("uid", 0), datetime.now().strftime(FMT), start, end)).fetchall()
    days = []
    for i in range(7):
        d = monday + timedelta(days=i)
        key = d.strftime("%Y-%m-%d")
        days.append(dict(name=DNY[i], date=d, today=(d == today),
                         sessions=[r for r in rows if r["starts_at"].startswith(key)]))
    return render_template("tyden.html", days=days, off=off, monday=monday,
                           sunday=monday + timedelta(days=6))


@app.route("/registrace", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form["name"].strip()
        email = request.form["email"].strip().lower()
        pw = request.form["password"]
        if not name or "@" not in email or len(pw) < 6:
            flash("Vyplň jméno, platný e-mail a heslo (min. 6 znaků).", "err")
        elif db().execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
            flash("Tento e-mail už je registrovaný.", "err")
        else:
            cur = db().execute("INSERT INTO users(name,email,password_hash) VALUES(?,?,?)",
                               (name, email, generate_password_hash(pw)))
            db().commit()
            session["uid"] = cur.lastrowid
            flash("Účet vytvořen, vítej!", "ok")
            return redirect(url_for("index"))
    return render_template("auth.html", register=True)


@app.route("/prihlaseni", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        u = db().execute("SELECT * FROM users WHERE email=?",
                         (request.form["email"].strip().lower(),)).fetchone()
        if u and check_password_hash(u["password_hash"], request.form["password"]):
            session["uid"] = u["id"]
            return redirect(url_for("index"))
        flash("Špatný e-mail nebo heslo.", "err")
    return render_template("auth.html", register=False)


@app.route("/odhlasit")
def logout():
    session.clear()
    return redirect(url_for("index"))


@app.route("/rezervovat/<int:sid>", methods=["POST"])
@login_required()
def book(sid):
    s = db().execute(SESSION_SQL.format(extra="AND s.id=?3"),
                     (session["uid"], datetime.now().strftime(FMT), sid)).fetchone()
    if not s:
        flash("Lekce neexistuje nebo už proběhla.", "err")
    elif s["mine"]:
        flash("Na tuto lekci už jsi rezervovaný.", "err")
    elif s["taken"] >= s["capacity"]:
        flash("Lekce je plná – můžeš se zapsat na čekací listinu.", "err")
    elif current_user()["credits"] < 1:
        flash("Nemáš dostatek kreditů. Kredity ti dobije recepce.", "err")
    else:
        # Kontrola kapacity a vložení rezervace jsou jeden SQL příkaz, takže se
        # lekce nemůže přeplnit ani při dvou současných požadavcích.
        try:
            ins = db().execute("""INSERT INTO bookings(user_id,session_id,created_at)
                SELECT ?1, ?2, ?3
                WHERE (SELECT COUNT(*) FROM bookings WHERE session_id=?2)
                    < (SELECT capacity FROM sessions WHERE id=?2)""",
                               (session["uid"], sid, datetime.now().strftime(FMT)))
            pay = db().execute("UPDATE users SET credits=credits-1 WHERE id=? AND credits>=1",
                               (session["uid"],)) if ins.rowcount else None
        except sqlite3.IntegrityError:
            db().rollback()
            flash("Na tuto lekci už jsi rezervovaný.", "err")
        else:
            if not ins.rowcount:
                db().rollback()
                flash("Lekce je plná – můžeš se zapsat na čekací listinu.", "err")
            elif not pay.rowcount:
                db().rollback()
                flash("Nemáš dostatek kreditů. Kredity ti dobije recepce.", "err")
            else:
                db().execute("DELETE FROM waitlist WHERE user_id=? AND session_id=?",
                             (session["uid"], sid))
                db().commit()
                flash(f"Rezervace potvrzena: {s['cname']}, {fmt(s['starts_at'])}.", "ok")
    return redirect(back("index"))


@app.route("/zrusit/<int:sid>", methods=["POST"])
@login_required()
def cancel(sid):
    s = db().execute("SELECT starts_at FROM sessions WHERE id=?", (sid,)).fetchone()
    if s and datetime.strptime(s["starts_at"], FMT) - datetime.now() < timedelta(hours=2):
        flash("Rezervaci lze zrušit nejpozději 2 hodiny před začátkem.", "err")
        return redirect(back("my"))
    cur = db().execute("DELETE FROM bookings WHERE user_id=? AND session_id=?", (session["uid"], sid))
    if cur.rowcount:
        db().execute("UPDATE users SET credits=credits+1 WHERE id=?", (session["uid"],))
        promote(sid)
    db().commit()
    flash("Rezervace zrušena, kredit vrácen.", "ok")
    return redirect(back("my"))


@app.route("/moje")
@login_required()
def my():
    rows = db().execute("""SELECT s.*, c.name AS cname, c.emoji FROM bookings b
        JOIN sessions s ON s.id=b.session_id JOIN classes c ON c.id=s.class_id
        WHERE b.user_id=? ORDER BY s.starts_at""", (session["uid"],)).fetchall()
    now = datetime.now().strftime(FMT)
    wait = db().execute("""SELECT s.*, c.name AS cname, c.emoji FROM waitlist w
        JOIN sessions s ON s.id=w.session_id JOIN classes c ON c.id=s.class_id
        WHERE w.user_id=? AND s.starts_at>? ORDER BY s.starts_at""",
                        (session["uid"], now)).fetchall()
    rated = {r["session_id"]: r["stars"] for r in
             db().execute("SELECT session_id, stars FROM ratings WHERE user_id=?", (session["uid"],))}
    past = [r for r in rows if r["starts_at"] <= now]
    fav = Counter(r["cname"] for r in past).most_common(1)
    mystats = dict(done=len(past), fav=fav[0][0] if fav else "–",
                   rated=len(rated))
    return render_template("my.html", rated=rated, wait=wait, upcoming=[r for r in rows if r["starts_at"] > now],
                           past=past, mystats=mystats)


@app.route("/admin", methods=["GET", "POST"])
@login_required(admin=True)
def admin():
    if request.method == "POST":
        try:
            start = datetime.strptime(request.form["starts_at"], "%Y-%m-%dT%H:%M")
            cap = int(request.form["capacity"])
            weeks = min(max(int(request.form.get("repeat", 1)), 1), 12)
            assert cap > 0 and request.form["trainer"].strip()
        except (ValueError, AssertionError):
            flash("Neplatná data formuláře.", "err")
        else:
            for i in range(weeks):
                db().execute("INSERT INTO sessions(class_id,trainer,starts_at,capacity) VALUES(?,?,?,?)",
                             (request.form["class_id"], request.form["trainer"].strip(),
                              (start + timedelta(weeks=i)).strftime(FMT), cap))
            db().commit()
            flash(f"Přidáno termínů: {weeks}.", "ok")
        return redirect(url_for("admin"))
    classes = db().execute("SELECT * FROM classes").fetchall()
    rows = db().execute("""SELECT s.*, c.name AS cname,
        (SELECT GROUP_CONCAT(u.name, ', ') FROM bookings b JOIN users u ON u.id=b.user_id
         WHERE b.session_id=s.id) AS people
        FROM sessions s JOIN classes c ON c.id=s.class_id ORDER BY s.starts_at""").fetchall()
    users = db().execute("""SELECT u.*, (SELECT COUNT(*) FROM bookings b WHERE b.user_id=u.id) AS n
        FROM users u ORDER BY u.id""").fetchall()
    msgs = db().execute("SELECT * FROM messages ORDER BY id DESC LIMIT 20").fetchall()
    one = lambda sql: db().execute(sql).fetchone()[0]
    cap, bk = one("SELECT COALESCE(SUM(capacity),0) FROM sessions"), one("SELECT COUNT(*) FROM bookings")
    stats = dict(bookings=bk, fill=round(100 * bk / cap) if cap else 0,
                 avg=one("SELECT ROUND(AVG(stars),1) FROM ratings"),
                 popular=db().execute("""SELECT c.emoji, c.name, COUNT(b.id) AS n,
                   (SELECT ROUND(AVG(r.stars),1) FROM ratings r JOIN sessions s2 ON s2.id=r.session_id WHERE s2.class_id=c.id) AS avg
                   FROM classes c LEFT JOIN sessions s ON s.class_id=c.id LEFT JOIN bookings b ON b.session_id=s.id
                   GROUP BY c.id ORDER BY n DESC""").fetchall())
    return render_template("admin.html", classes=classes, rows=rows, users=users, msgs=msgs, stats=stats)


@app.route("/admin/smazat/<int:sid>", methods=["POST"])
@login_required(admin=True)
def admin_delete(sid):
    db().execute("UPDATE users SET credits=credits+1 WHERE id IN (SELECT user_id FROM bookings WHERE session_id=?)", (sid,))
    db().execute("DELETE FROM sessions WHERE id=?", (sid,))
    db().commit()
    return redirect(url_for("admin"))


@app.route("/kontakt", methods=["POST"])
def contact():
    n, e, m = (request.form.get(k, "").strip() for k in ("name", "email", "message"))
    if not n or "@" not in e or len(m) < 5:
        flash("Vyplň jméno, e-mail a zprávu.", "err")
    else:
        db().execute("INSERT INTO messages(name,email,body,created_at) VALUES(?,?,?,?)",
                     (n, e, m, datetime.now().strftime(FMT)))
        db().commit()
        flash("Zpráva odeslána, ozveme se.", "ok")
    return redirect(url_for("index") + "#kontakt")


@app.route("/profil", methods=["GET", "POST"])
@login_required()
def profile():
    u = current_user()
    if request.method == "POST":
        name, old, new = request.form["name"].strip(), request.form["old"], request.form["new"]
        if not name:
            flash("Jméno nesmí být prázdné.", "err")
        elif new and not check_password_hash(u["password_hash"], old):
            flash("Staré heslo nesouhlasí.", "err")
        elif new and len(new) < 6:
            flash("Nové heslo musí mít aspoň 6 znaků.", "err")
        else:
            db().execute("UPDATE users SET name=? WHERE id=?", (name, u["id"]))
            if new:
                db().execute("UPDATE users SET password_hash=? WHERE id=?",
                             (generate_password_hash(new), u["id"]))
            db().commit()
            flash("Profil uložen.", "ok")
        return redirect(url_for("profile"))
    return render_template("profile.html")


@app.route("/admin/lekce", methods=["POST"])
@login_required(admin=True)
def admin_class():
    n = request.form["name"].strip()
    if n:
        db().execute("INSERT INTO classes(name,description,emoji) VALUES(?,?,?)",
                     (n, request.form["description"].strip(), request.form["emoji"].strip() or "🏃"))
        db().commit()
        flash("Lekce přidána.", "ok")
    return redirect(url_for("admin"))


@app.route("/admin/lekce/smazat/<int:cid>", methods=["POST"])
@login_required(admin=True)
def admin_class_delete(cid):
    if db().execute("SELECT 1 FROM sessions WHERE class_id=?", (cid,)).fetchone():
        flash("Lekce má termíny, nejdřív je smaž.", "err")
    else:
        db().execute("DELETE FROM classes WHERE id=?", (cid,))
        db().commit()
        flash("Lekce smazána.", "ok")
    return redirect(url_for("admin"))


@app.route("/admin/upravit/<int:sid>", methods=["GET", "POST"])
@login_required(admin=True)
def admin_edit(sid):
    s = db().execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone() or abort(404)
    taken = db().execute("SELECT COUNT(*) FROM bookings WHERE session_id=?", (sid,)).fetchone()[0]
    if request.method == "POST":
        try:
            start = datetime.strptime(request.form["starts_at"], "%Y-%m-%dT%H:%M").strftime(FMT)
            cap = int(request.form["capacity"])
            assert cap >= max(taken, 1) and request.form["trainer"].strip()
        except (ValueError, AssertionError):
            flash(f"Neplatná data (kapacita nesmí být menší než počet rezervací: {taken}).", "err")
            return redirect(url_for("admin_edit", sid=sid))
        db().execute("UPDATE sessions SET class_id=?, trainer=?, starts_at=?, capacity=? WHERE id=?",
                     (request.form["class_id"], request.form["trainer"].strip(), start, cap, sid))
        db().commit()
        promote(sid)
        flash("Termín upraven.", "ok")
        return redirect(url_for("admin"))
    classes = db().execute("SELECT * FROM classes").fetchall()
    return render_template("edit.html", s=s, classes=classes,
                           dt=datetime.strptime(s["starts_at"], FMT).strftime("%Y-%m-%dT%H:%M"))


def promote(sid):
    """Uvolněné místo dostane první z čekací listiny, který má kredit."""
    d = db()
    while True:
        cap = d.execute("SELECT s.capacity, s.starts_at, c.name FROM sessions s JOIN classes c ON c.id=s.class_id WHERE s.id=?", (sid,)).fetchone()
        taken = d.execute("SELECT COUNT(*) FROM bookings WHERE session_id=?", (sid,)).fetchone()[0]
        if not cap or taken >= cap["capacity"]:
            break
        w = d.execute("""SELECT w.id, w.user_id FROM waitlist w JOIN users u ON u.id=w.user_id
            WHERE w.session_id=? AND u.credits>=1 ORDER BY w.id LIMIT 1""", (sid,)).fetchone()
        if not w:
            break
        d.execute("DELETE FROM waitlist WHERE id=?", (w["id"],))
        d.execute("INSERT OR IGNORE INTO bookings(user_id,session_id,created_at) VALUES(?,?,?)",
                  (w["user_id"], sid, datetime.now().strftime(FMT)))
        d.execute("UPDATE users SET credits=credits-1 WHERE id=?", (w["user_id"],))
        d.execute("INSERT INTO notifications(user_id,text,created_at) VALUES(?,?,?)",
                  (w["user_id"], f"Uvolnilo se místo – byl jsi přihlášen na lekci {cap['name']}, {fmt(cap['starts_at'])}.",
                   datetime.now().strftime(FMT)))
    d.commit()


@app.route("/cekacka/<int:sid>", methods=["POST"])
@login_required()
def waitlist_join(sid):
    uid = session["uid"]
    s = db().execute("SELECT starts_at FROM sessions WHERE id=?", (sid,)).fetchone()
    if not s or s["starts_at"] <= datetime.now().strftime(FMT):
        flash("Lekce neexistuje nebo už proběhla.", "err")
    elif db().execute("SELECT 1 FROM bookings WHERE user_id=? AND session_id=?", (uid, sid)).fetchone():
        flash("Na tuto lekci už jsi rezervovaný.", "err")
    else:
        db().execute("INSERT OR IGNORE INTO waitlist(user_id,session_id) VALUES(?,?)", (uid, sid))
        db().commit()
        flash("Jsi na čekací listině. Uvolní-li se místo, přihlásíme tě automaticky (je třeba mít kredit).", "ok")
    return redirect(back("index"))


@app.route("/cekacka/zrusit/<int:sid>", methods=["POST"])
@login_required()
def waitlist_leave(sid):
    db().execute("DELETE FROM waitlist WHERE user_id=? AND session_id=?", (session["uid"], sid))
    db().commit()
    flash("Odebrán z čekací listiny.", "ok")
    return redirect(back("my"))


@app.route("/admin/kredity/<int:uid>", methods=["POST"])
@login_required(admin=True)
def admin_credits(uid):
    try:
        n = int(request.form["amount"])
    except ValueError:
        n = 0
    db().execute("UPDATE users SET credits=MAX(credits+?,0) WHERE id=?", (n, uid))
    db().commit()
    flash("Kredity upraveny.", "ok")
    return redirect(url_for("admin"))


@app.route("/admin/export/<int:sid>")
@login_required(admin=True)
def admin_export(sid):
    rows = db().execute("""SELECT u.name, u.email, b.created_at FROM bookings b
        JOIN users u ON u.id=b.user_id WHERE b.session_id=? ORDER BY b.id""", (sid,)).fetchall()
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Jméno", "E-mail", "Rezervováno"])
    w.writerows([tuple(r) for r in rows])
    return Response("\ufeff" + buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=prezentka-{sid}.csv"})


@app.route("/hodnotit/<int:sid>", methods=["POST"])
@login_required()
def rate(sid):
    try:
        stars = int(request.form["stars"])
        assert 1 <= stars <= 5
    except (ValueError, AssertionError, KeyError):
        flash("Neplatné hodnocení.", "err")
        return redirect(url_for("my"))
    ok = db().execute("""SELECT 1 FROM bookings b JOIN sessions s ON s.id=b.session_id
        WHERE b.user_id=? AND b.session_id=? AND s.starts_at<=?""",
                      (session["uid"], sid, datetime.now().strftime(FMT))).fetchone()
    if not ok:
        flash("Hodnotit lze jen proběhlou lekci, na kterou jsi byl přihlášen.", "err")
    else:
        db().execute("""INSERT INTO ratings(user_id,session_id,stars) VALUES(?,?,?)
            ON CONFLICT(user_id,session_id) DO UPDATE SET stars=excluded.stars""", (session["uid"], sid, stars))
        db().commit()
        flash("Díky za hodnocení!", "ok")
    return redirect(url_for("my"))


@app.route("/moje.ics")
@login_required()
def my_ics():
    rows = db().execute("""SELECT s.*, c.name AS cname FROM bookings b JOIN sessions s ON s.id=b.session_id
        JOIN classes c ON c.id=s.class_id WHERE b.user_id=? AND s.starts_at>? ORDER BY s.starts_at""",
                        (session["uid"], datetime.now().strftime(FMT))).fetchall()
    L = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//IronBox//CS"]
    for r in rows:
        st = datetime.strptime(r["starts_at"], FMT)
        L += ["BEGIN:VEVENT", f"UID:ironbox-{r['id']}@ironbox", f"DTSTAMP:{datetime.now():%Y%m%dT%H%M%S}",
              f"DTSTART:{st:%Y%m%dT%H%M%S}", f"DTEND:{st + timedelta(hours=1):%Y%m%dT%H%M%S}",
              f"SUMMARY:{r['cname']} ({r['trainer']})", "LOCATION:IronBox Fitness\\, Sportovní 12\\, Jablunkov",
              "END:VEVENT"]
    L.append("END:VCALENDAR")
    return Response("\r\n".join(L), mimetype="text/calendar",
                    headers={"Content-Disposition": "attachment; filename=moje-lekce.ics"})


init_db()
if __name__ == "__main__":
    # ladicí režim jen na vyžádání: FLASK_DEBUG=1 (na serveru běží gunicorn)
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1")
