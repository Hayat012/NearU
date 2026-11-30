from werkzeug.utils import secure_filename
from flask import Flask, render_template, request, redirect, url_for, session
import os
import random
from datetime import date, datetime
import smtplib
from email.message import EmailMessage

import psycopg
from psycopg.rows import dict_row
from dotenv import load_dotenv
from werkzeug.security import generate_password_hash, check_password_hash

load_dotenv()

# Neon PostgreSQL connection
DATABASE_URL = os.getenv("DATABASE_URL")
if not DATABASE_URL:
    raise RuntimeError(
        "DATABASE_URL is missing. Add your Neon connection string to the .env file."
    )

SENDER_EMAIL = os.getenv("NEARU_EMAIL")
SENDER_PASSWORD = os.getenv("NEARU_APP_PASSWORD")

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "local-development-key-change-before-deploy")

CATEGORIES = ["Tutor", "Part-time Job", "PG-Hostel", "Other"]


def get_db_connection():
    """Create a new Neon PostgreSQL connection for one operation."""
    return psycopg.connect(DATABASE_URL, row_factory=dict_row)


def days_ago(date_str):
    if not date_str:
        return "Unknown"

    d = date.fromisoformat(str(date_str)[:10])
    today = date.today()
    diff = (today - d).days

    if diff <= 0:
        return "Today"
    if diff == 1:
        return "Yesterday"
    return f"{diff} days ago"


def send_verification_email(to_email, verification_code):
    print("SENDER EMAIL:", SENDER_EMAIL)
    print("APP PASSWORD EXISTS:", bool(SENDER_PASSWORD))

    try:
        if not SENDER_EMAIL or not SENDER_PASSWORD:
            raise RuntimeError("NEARU_EMAIL or NEARU_APP_PASSWORD is missing in .env")

        msg = EmailMessage()
        msg["Subject"] = "NearU - Email Verification Code"
        msg["From"] = SENDER_EMAIL
        msg["To"] = to_email
        msg.set_content(
            f"""Hello,

Your NearU verification code is:

{verification_code}

Please enter this code on the NearU verification page.

Thank you,
NearU Team
"""
        )

        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20) as smtp:
            smtp.login(SENDER_EMAIL, SENDER_PASSWORD)
            smtp.send_message(msg)

        print("VERIFICATION EMAIL SENT SUCCESSFULLY")
        return True

    except Exception as e:
        print("EMAIL ERROR:", str(e))
        return False


@app.route("/")
def intro():
    if "user_id" in session:
        return redirect(url_for("index"))
    return render_template("intro.html")


@app.route("/home")
def index():
    if "user_id" not in session:
        return redirect(url_for("login"))

    user_id = session["user_id"]
    search = request.args.get("search", "").strip().lower()
    category = request.args.get("category", "All")
    sort = request.args.get("sort", "newest")

    with get_db_connection() as conn:
        profile = conn.execute(
            "SELECT * FROM profiles WHERE user_id = %s",
            (user_id,)
        ).fetchone()

        listings = conn.execute(
            "SELECT * FROM listings"
        ).fetchall()

        profiles = conn.execute(
            "SELECT user_id, name, profile_photo FROM profiles"
        ).fetchall()

    profile_map = {p["user_id"]: p for p in profiles}

    for listing in listings:
        poster = profile_map.get(listing.get("user_id"), {})
        listing["poster_name"] = poster.get("name") or "Unknown User"
        listing["poster_photo"] = poster.get("profile_photo")

    if category != "All":
        listings = [l for l in listings if l.get("category") == category]

    if search:
        listings = [
            l for l in listings
            if search in (l.get("title") or "").lower()
            or search in (l.get("location") or "").lower()
            or search in (l.get("description") or "").lower()
        ]

    if sort == "price":
        listings.sort(key=lambda x: float(x.get("price") or 0))
    else:
        listings.sort(
            key=lambda x: x.get("posted_date") or "",
            reverse=True
        )

    for listing in listings:
        listing["posted_ago"] = days_ago(listing.get("posted_date"))

    stats = {
        "tutors": len([l for l in listings if l.get("category") == "Tutor"]),
        "jobs": len([l for l in listings if l.get("category") == "Part-time Job"]),
        "rooms": len([l for l in listings if l.get("category") == "PG-Hostel"])
    }

    return render_template(
        "index.html",
        listings=listings,
        categories=CATEGORIES,
        stats=stats,
        search=search,
        active_category=category,
        active_sort=sort,
        profile=profile
    )


@app.route("/signup", methods=["GET", "POST"])
def signup():
    if request.method == "POST":
        name = request.form["name"].strip()
        email = request.form["email"].strip().lower()
        password = request.form["password"]
        confirm_password = request.form["confirm_password"]

        if password != confirm_password:
            return "Passwords do not match!"

        verification_code = str(random.randint(100000, 999999))
        password_hash = generate_password_hash(password)

        try:
            with get_db_connection() as conn:
                existing_user = conn.execute(
                    "SELECT id FROM users WHERE LOWER(email) = LOWER(%s)",
                    (email,)
                ).fetchone()

                if existing_user:
                    return "Email already registered!"

                new_user = conn.execute(
                    """
                    INSERT INTO users
                        (name, email, password_hash, email_verified, verification_code)
                    VALUES (%s, %s, %s, %s, %s)
                    RETURNING id
                    """,
                    (name, email, password_hash, False, verification_code)
                ).fetchone()

                user_id = new_user["id"]

                conn.execute(
                    "INSERT INTO profiles (user_id, name) VALUES (%s, %s)",
                    (user_id, name)
                )

        except psycopg.errors.UniqueViolation:
            return "Email already registered!"

        send_verification_email(email, verification_code)
        return redirect(url_for("verify_email", email=email))

    return render_template("signup.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form["email"].strip().lower()
        password = request.form["password"]

        with get_db_connection() as conn:
            user = conn.execute(
                "SELECT * FROM users WHERE LOWER(email) = LOWER(%s)",
                (email,)
            ).fetchone()

        if not user:
            return "Invalid email or password!"

        if not check_password_hash(user["password_hash"], password):
            return "Invalid email or password!"

        if not user["email_verified"]:
            return "Please verify your email first!"

        session["user_id"] = user["id"]
        return redirect(url_for("index"))

    return render_template("login.html")


@app.route("/verify-email", methods=["GET", "POST"])
def verify_email():
    if request.method == "POST":
        email = request.form["email"].strip().lower()
        code = request.form["code"].strip()

        with get_db_connection() as conn:
            user = conn.execute(
                "SELECT * FROM users WHERE LOWER(email) = LOWER(%s)",
                (email,)
            ).fetchone()

            if not user:
                return "User not found!"

            if user["verification_code"] != code:
                return "Invalid verification code!"

            conn.execute(
                """
                UPDATE users
                SET email_verified = TRUE, verification_code = NULL
                WHERE id = %s
                """,
                (user["id"],)
            )

        return redirect(url_for("dashboard"))

    email = request.args.get("email", "")
    return render_template("verify_email.html", email=email)


@app.route("/add", methods=["POST"])
def add_listing():
    if "user_id" not in session:
        return redirect(url_for("login"))

    with get_db_connection() as conn:
        conn.execute(
            """
            INSERT INTO listings
                (user_id, title, category, description, location, price,
                 price_unit, contact, posted_date)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                session["user_id"],
                request.form["title"],
                request.form["category"],
                request.form.get("description", ""),
                request.form["location"],
                int(request.form.get("price") or 0),
                request.form.get("price_unit", ""),
                request.form["contact"],
                date.today().isoformat()
            )
        )

    return redirect(url_for("index"))


@app.route("/edit/<int:listing_id>", methods=["GET", "POST"])
def edit_listing(listing_id):
    if "user_id" not in session:
        return redirect(url_for("login"))

    user_id = session["user_id"]

    with get_db_connection() as conn:
        listing = conn.execute(
            "SELECT * FROM listings WHERE id = %s",
            (listing_id,)
        ).fetchone()

        if not listing:
            return redirect(url_for("index"))

        if listing["user_id"] != user_id:
            return "You are not allowed to edit this listing!", 403

        if request.method == "POST":
            conn.execute(
                """
                UPDATE listings
                SET title = %s, category = %s, description = %s,
                    location = %s, price = %s, price_unit = %s, contact = %s
                WHERE id = %s AND user_id = %s
                """,
                (
                    request.form["title"].strip(),
                    request.form["category"].strip(),
                    request.form.get("description", "").strip(),
                    request.form["location"].strip(),
                    int(request.form.get("price") or 0),
                    request.form.get("price_unit", ""),
                    request.form["contact"].strip(),
                    listing_id,
                    user_id
                )
            )
            return redirect(url_for("index"))

    return render_template("edit_listing.html", listing=listing)


@app.route("/delete/<int:listing_id>", methods=["POST"])
def delete_listing(listing_id):
    if "user_id" not in session:
        return redirect(url_for("login"))

    user_id = session["user_id"]

    with get_db_connection() as conn:
        listing = conn.execute(
            "SELECT id, user_id FROM listings WHERE id = %s",
            (listing_id,)
        ).fetchone()

        if not listing:
            return redirect(url_for("index"))

        if listing["user_id"] != user_id:
            return "You are not allowed to delete this listing!", 403

        conn.execute(
            "DELETE FROM listings WHERE id = %s AND user_id = %s",
            (listing_id, user_id)
        )

    return redirect(url_for("index"))


@app.route("/chat/<int:user_id>")
def chat(user_id):
    if "user_id" not in session:
        return redirect(url_for("login"))

    current_user = session["user_id"]

    with get_db_connection() as conn:
        other_user = conn.execute(
            "SELECT id, name FROM users WHERE id = %s",
            (user_id,)
        ).fetchone()

        if not other_user:
            return redirect(url_for("index"))

        profile = conn.execute(
            "SELECT name, profile_photo FROM profiles WHERE user_id = %s",
            (user_id,)
        ).fetchone()

        if profile:
            other_user["name"] = profile.get("name") or other_user.get("name")
            other_user["profile_photo"] = profile.get("profile_photo")
        else:
            other_user["profile_photo"] = None

        messages = conn.execute(
            """
            SELECT * FROM messages
            WHERE (sender_id = %s AND receiver_id = %s)
               OR (sender_id = %s AND receiver_id = %s)
            ORDER BY sent_at ASC NULLS FIRST, id ASC
            """,
            (current_user, user_id, user_id, current_user)
        ).fetchall()

    return render_template(
        "chat.html",
        other_user=other_user,
        messages=messages
    )


@app.route("/messages", endpoint="messages")
def messages_inbox():
    if "user_id" not in session:
        return redirect(url_for("login"))

    current_user = session["user_id"]

    with get_db_connection() as conn:
        all_messages = conn.execute(
            """
            SELECT * FROM messages
            WHERE sender_id = %s OR receiver_id = %s
            ORDER BY id DESC
            """,
            (current_user, current_user)
        ).fetchall()

        latest_by_user = {}
        for message in all_messages:
            if message["sender_id"] == current_user:
                other_id = message["receiver_id"]
            else:
                other_id = message["sender_id"]

            if other_id not in latest_by_user:
                latest_by_user[other_id] = message

        user_ids = list(latest_by_user.keys())
        chats = []

        if user_ids:
            users = conn.execute(
                "SELECT id, name FROM users WHERE id = ANY(%s)",
                (user_ids,)
            ).fetchall()

            profiles = conn.execute(
                """
                SELECT user_id, name, profile_photo
                FROM profiles WHERE user_id = ANY(%s)
                """,
                (user_ids,)
            ).fetchall()

            users_map = {user["id"]: user for user in users}
            profiles_map = {profile["user_id"]: profile for profile in profiles}

            for other_id, message in latest_by_user.items():
                user = users_map.get(other_id, {})
                profile = profiles_map.get(other_id, {})

                chats.append({
                    "id": other_id,
                    "name": profile.get("name") or user.get("name", "Unknown User"),
                    "profile_photo": profile.get("profile_photo"),
                    "message": (
                        "🎤 Voice message"
                        if message.get("message_type") == "audio"
                        else message.get("message", "")
                    ),
                    "sent_at": message.get("sent_at")
                })

    return render_template("messages.html", chats=chats)


@app.route("/send_message/<int:user_id>", methods=["POST"])
def send_message(user_id):
    if "user_id" not in session:
        return redirect(url_for("login"))

    current_user = session["user_id"]
    message = request.form.get("message", "").strip()

    if not message:
        return redirect(url_for("chat", user_id=user_id))

    with get_db_connection() as conn:
        conn.execute(
            """
            INSERT INTO messages
                (sender_id, receiver_id, message, message_type, audio_file, sent_at)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (current_user, user_id, message, "text", None, datetime.now())
        )

    return redirect(url_for("chat", user_id=user_id))


@app.route("/send_voice/<int:user_id>", methods=["POST"])
def send_voice(user_id):
    if "user_id" not in session:
        return redirect(url_for("login"))

    current_user = session["user_id"]
    audio = request.files.get("audio")

    if not audio or not audio.filename:
        return {"success": False, "message": "Audio not received"}, 400

    extension = os.path.splitext(audio.filename)[1] or ".webm"
    filename = (
        f"voice_{current_user}_{user_id}_"
        f"{int(datetime.now().timestamp() * 1000)}{extension}"
    )

    upload_folder = os.path.join(
        app.root_path, "static", "uploads", "voice"
    )
    os.makedirs(upload_folder, exist_ok=True)

    audio_path = os.path.join(upload_folder, filename)
    audio.save(audio_path)

    audio_file = "uploads/voice/" + filename

    with get_db_connection() as conn:
        conn.execute(
            """
            INSERT INTO messages
                (sender_id, receiver_id, message, message_type, audio_file, sent_at)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (current_user, user_id, "", "audio", audio_file, datetime.now())
        )

    return {"success": True, "audio_file": audio_file}


@app.route("/dashboard")
def dashboard():
    if "user_id" not in session:
        return redirect(url_for("login"))
    return render_template("dashboard.html")


@app.route("/profile", methods=["GET", "POST"])
def profile():
    if "user_id" not in session:
        return redirect(url_for("login"))

    user_id = session["user_id"]

    if request.method == "POST":
        print("\n========== PROFILE POST ==========")

        name = request.form.get("name", "").strip()
        about = request.form.get("about", "").strip()
        location = request.form.get("location", "").strip()
        skills = request.form.get("skills", "").strip()
        experience = request.form.get("experience", "").strip()

        latitude = request.form.get("latitude")
        longitude = request.form.get("longitude")

        print("RAW LATITUDE:", latitude)
        print("RAW LONGITUDE:", longitude)

        try:
            latitude = float(latitude) if latitude else None
            longitude = float(longitude) if longitude else None
        except (ValueError, TypeError):
            latitude = None
            longitude = None

        print("GPS LATITUDE:", latitude)
        print("GPS LONGITUDE:", longitude)

        photo = request.files.get("profile_photo")
        profile_photo = None

        with get_db_connection() as conn:
            existing_profile = conn.execute(
                "SELECT * FROM profiles WHERE user_id = %s",
                (user_id,)
            ).fetchone()

            if existing_profile:
                profile_photo = existing_profile.get("profile_photo")

            if photo and photo.filename:
                filename = secure_filename(photo.filename)
                upload_folder = os.path.join(
                    app.root_path, "static", "uploads"
                )
                os.makedirs(upload_folder, exist_ok=True)

                photo_path = os.path.join(upload_folder, filename)
                photo.save(photo_path)
                profile_photo = "uploads/" + filename

            conn.execute(
                """
                INSERT INTO profiles
                    (user_id, name, about, location, latitude, longitude,
                     skills, experience, profile_photo)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (user_id) DO UPDATE SET
                    name = EXCLUDED.name,
                    about = EXCLUDED.about,
                    location = EXCLUDED.location,
                    latitude = EXCLUDED.latitude,
                    longitude = EXCLUDED.longitude,
                    skills = EXCLUDED.skills,
                    experience = EXCLUDED.experience,
                    profile_photo = EXCLUDED.profile_photo
                """,
                (
                    user_id, name, about, location, latitude, longitude,
                    skills, experience, profile_photo
                )
            )

            conn.execute(
                "UPDATE users SET name = %s WHERE id = %s",
                (name, user_id)
            )

        print("SAVED LATITUDE:", latitude)
        print("SAVED LONGITUDE:", longitude)
        print("================================\n")

        return redirect(url_for("index"))

    with get_db_connection() as conn:
        profile_data = conn.execute(
            "SELECT * FROM profiles WHERE user_id = %s",
            (user_id,)
        ).fetchone()

        user = conn.execute(
            "SELECT name, email FROM users WHERE id = %s",
            (user_id,)
        ).fetchone()

    edit_mode = request.args.get("edit") == "1"

    return render_template(
        "profile.html",
        profile=profile_data,
        user=user,
        edit_mode=edit_mode
    )


@app.route("/logout")
def logout():
    session.pop("user_id", None)
    return redirect(url_for("intro"))


if __name__ == "__main__":
    app.run(debug=True)
