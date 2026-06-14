import asyncio
import json
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import uuid
import wave
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from functools import wraps
from logging.handlers import RotatingFileHandler
from pathlib import Path
from threading import Lock

import numpy as np
from flask import (
    Flask,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

from backend.ai_service import AIGenerationError, LectureAIService, PLACEHOLDER_VALUES
from backend.pdf_builder import build_learning_pdf


ROOT_DIR = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = ROOT_DIR / "templates"
STATIC_DIR = ROOT_DIR / "static"
UPLOAD_DIR = ROOT_DIR / "uploads"
OUTPUT_DIR = ROOT_DIR / "outputs"
AUDIO_DIR = OUTPUT_DIR / "audio"
PDF_DIR = OUTPUT_DIR / "pdf"
LOG_DIR = ROOT_DIR / "logs"
DATABASE_PATH = ROOT_DIR / "app.db"

try:
    from dotenv import load_dotenv

    load_dotenv(ROOT_DIR / ".env")
except ImportError:
    pass


def env_flag(name, default=False):
    raw_value = os.getenv(name)
    if raw_value is None:
        return default
    return raw_value.strip().lower() in {"1", "true", "yes", "on"}


def resolve_whisper_model_name():
    configured = os.getenv("WHISPER_MODEL", os.getenv("OPENAI_WHISPER_MODEL", "base")).strip()
    return "base" if configured == "whisper-1" else configured or "base"


ALLOWED_EXTENSIONS = {"mp4"}
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", os.getenv("MAX_CONTENT_LENGTH_MB", "2048")))
WHISPER_MODEL_NAME = resolve_whisper_model_name()
DEMO_MODE = env_flag("LECTUREAI_DEMO_MODE", default=False)

STATUS_QUEUED = "Queued"
STATUS_PROCESSING = "Processing"
STATUS_PROCESSED = "Processed"
STATUS_FAILED = "Failed"

PROCESSING_STAGES = {
    "extract": "Extracting audio with FFmpeg",
    "transcribe": "Transcribing audio with Whisper",
    "clean": "Cleaning transcript with OpenAI",
    "summary": "Generating summary with OpenAI",
    "quiz": "Generating quiz with OpenAI",
    "pdf": "Preparing PDF",
}

STAGE_PROGRESS = {
    "Queued": 5,
    PROCESSING_STAGES["extract"]: 15,
    PROCESSING_STAGES["transcribe"]: 35,
    PROCESSING_STAGES["clean"]: 52,
    PROCESSING_STAGES["summary"]: 68,
    PROCESSING_STAGES["quiz"]: 84,
    PROCESSING_STAGES["pdf"]: 94,
    "Processed": 100,
    "Processing failed": 100,
}

_WHISPER_MODEL = None
_WHISPER_LOCK = Lock()
_DB_INITIALIZED = False
_DB_INIT_LOCK = Lock()
_ACTIVE_JOBS = {}
_ACTIVE_JOBS_LOCK = Lock()
_EXECUTOR = ThreadPoolExecutor(max_workers=max(1, int(os.getenv("LECTUREAI_WORKERS", "2"))))

for directory in (UPLOAD_DIR, OUTPUT_DIR, AUDIO_DIR, PDF_DIR, LOG_DIR):
    directory.mkdir(parents=True, exist_ok=True)

app = Flask(
    __name__,
    template_folder=str(TEMPLATE_DIR),
    static_folder=str(STATIC_DIR),
)
app.config["SECRET_KEY"] = os.getenv("FLASK_SECRET_KEY", "dev-secret-change-me")
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_MB * 1024 * 1024


def configure_logging():
    app.logger.setLevel(logging.INFO)
    if any(isinstance(handler, RotatingFileHandler) for handler in app.logger.handlers):
        return
    log_path = LOG_DIR / "lectureai.log"
    handler = RotatingFileHandler(log_path, maxBytes=1_000_000, backupCount=5, encoding="utf-8")
    handler.setLevel(logging.INFO)
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s")
    )
    app.logger.addHandler(handler)


configure_logging()


class ProcessingError(RuntimeError):
    """User-safe processing failure."""


class Processor:
    def __init__(self, video_id, original_filename, stored_filename, job_id, db_path=DATABASE_PATH):
        self.video_id = video_id
        self.original_filename = original_filename
        self.stored_filename = stored_filename
        self.job_id = job_id
        self.video_path = UPLOAD_DIR / stored_filename
        self.audio_path = AUDIO_DIR / f"{Path(stored_filename).stem}.wav"
        self.pdf_filename = f"{Path(stored_filename).stem}_learning_material.pdf"
        self.pdf_path = PDF_DIR / self.pdf_filename
        self.db_path = db_path
        self.ai_service = LectureAIService(demo_mode=DEMO_MODE)

    def run(self):
        asyncio.run(self.run_async())

    async def run_async(self):
        app.logger.info("lecture_id=%s job_id=%s pipeline_started", self.video_id, self.job_id)
        self.update_video(STATUS_PROCESSING, PROCESSING_STAGES["extract"])
        self.extract_audio()

        self.update_video(STATUS_PROCESSING, PROCESSING_STAGES["transcribe"])
        raw_transcript = self.transcribe()
        if not raw_transcript:
            raise ProcessingError("Whisper returned an empty transcript. Try a clearer lecture recording.")

        lecture_title = title_from_filename(self.original_filename)

        self.update_video(STATUS_PROCESSING, PROCESSING_STAGES["clean"])
        try:
            cleaned_transcript = await self.ai_service.clean_transcript(raw_transcript, lecture_title)
        except AIGenerationError as error:
            raise ProcessingError(str(error)) from error

        if not cleaned_transcript:
            raise ProcessingError("Transcript cleaning returned no usable content.")

        self.update_video(STATUS_PROCESSING, PROCESSING_STAGES["summary"])
        try:
            summary_data = await self.ai_service.generate_summary(cleaned_transcript, lecture_title)
        except AIGenerationError as error:
            raise ProcessingError(str(error)) from error

        self.update_video(STATUS_PROCESSING, PROCESSING_STAGES["quiz"])
        try:
            quiz_items = await self.ai_service.generate_quiz(cleaned_transcript, lecture_title)
        except AIGenerationError as error:
            raise ProcessingError(str(error)) from error

        self.update_video(STATUS_PROCESSING, PROCESSING_STAGES["pdf"])
        build_learning_pdf(
            self.pdf_path,
            lecture_title,
            cleaned_transcript,
            summary_data,
            quiz_items,
        )

        self.save_result(
            transcript_text=cleaned_transcript,
            summary_data=summary_data,
            concepts=summary_data.get("key_concepts", []),
            quiz_items=quiz_items,
        )
        self.update_video(STATUS_PROCESSED, "Processed", clear_error=True)
        app.logger.info("lecture_id=%s job_id=%s pipeline_completed", self.video_id, self.job_id)

    def update_video(self, status, stage, error_message=None, clear_error=False):
        error_value = None if clear_error else error_message
        app.logger.info(
            "lecture_id=%s job_id=%s status=%s stage=%s",
            self.video_id,
            self.job_id,
            status,
            stage,
        )
        with create_connection(self.db_path) as db:
            db.execute(
                """
                UPDATE videos
                SET status = ?, processing_stage = ?, error_message = ?, job_id = ?, updated_at = ?
                WHERE id = ?
                """,
                (status, stage, error_value, self.job_id, utc_now(), self.video_id),
            )
            db.commit()

    def save_result(self, transcript_text, summary_data, concepts, quiz_items):
        now = utc_now()
        with create_connection(self.db_path) as db:
            db.execute(
                """
                INSERT INTO results
                    (video_id, transcript_text, summary_json, concepts_json, quiz_json, pdf_filename, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(video_id) DO UPDATE SET
                    transcript_text = excluded.transcript_text,
                    summary_json = excluded.summary_json,
                    concepts_json = excluded.concepts_json,
                    quiz_json = excluded.quiz_json,
                    pdf_filename = excluded.pdf_filename,
                    updated_at = excluded.updated_at
                """,
                (
                    self.video_id,
                    transcript_text,
                    json.dumps(summary_data, ensure_ascii=False),
                    json.dumps(concepts, ensure_ascii=False),
                    json.dumps(quiz_items, ensure_ascii=False),
                    self.pdf_filename,
                    now,
                    now,
                ),
            )
            db.commit()

    def extract_audio(self):
        if DEMO_MODE:
            self.audio_path.write_bytes(b"")
            return

        ffmpeg_binary = resolve_ffmpeg_binary()
        if not ffmpeg_binary:
            raise ProcessingError(
                "FFmpeg was not found. Install FFmpeg, add it to PATH, or install imageio-ffmpeg."
            )
        if not self.video_path.exists():
            raise ProcessingError("Uploaded video file is missing.")

        command = [
            ffmpeg_binary,
            "-y",
            "-i",
            str(self.video_path),
            "-vn",
            "-acodec",
            "pcm_s16le",
            "-ar",
            "16000",
            "-ac",
            "1",
            str(self.audio_path),
        ]
        startupinfo = None
        if os.name == "nt":
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW

        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            startupinfo=startupinfo,
            timeout=int(os.getenv("FFMPEG_TIMEOUT_SECONDS", "7200")),
            check=False,
        )
        if completed.returncode != 0:
            details = (completed.stderr or completed.stdout or "").strip().splitlines()
            tail = details[-1] if details else "FFmpeg could not extract audio."
            raise ProcessingError(f"Audio extraction failed: {tail[:220]}")

    def transcribe(self):
        if DEMO_MODE:
            return make_demo_transcript(self.original_filename)

        try:
            import whisper
        except ImportError as error:
            raise ProcessingError(
                "Whisper is not installed. Run pip install openai-whisper."
            ) from error

        model = load_whisper_model(whisper)
        try:
            audio = load_pcm_waveform(self.audio_path)
            result = model.transcribe(audio, fp16=False, verbose=False)
        except Exception as error:
            raise ProcessingError(f"Whisper transcription failed: {str(error)[:220]}") from error

        transcript = normalize_space(result.get("text", ""))
        if not transcript:
            raise ProcessingError("Whisper did not detect speech in this video.")
        return transcript


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def normalize_space(text):
    return re.sub(r"\s+", " ", str(text or "")).strip()


def title_from_filename(filename):
    stem = Path(filename).stem
    cleaned = re.sub(r"[_-]+", " ", stem)
    return normalize_space(cleaned).title() or "Lecture"


def make_demo_transcript(filename):
    topic = title_from_filename(filename)
    return (
        f"This lecture introduces {topic}. The instructor explains the main definition, "
        f"why the topic matters, and how the idea is used in practical study or project work. "
        f"Students should focus on the core vocabulary, the workflow, the examples, and the "
        f"revision points that appear near the end of the lecture."
    )


def resolve_ffmpeg_binary():
    configured = os.getenv("FFMPEG_BINARY")
    if configured and Path(configured).exists():
        return configured

    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg

    try:
        import imageio_ffmpeg

        bundled = imageio_ffmpeg.get_ffmpeg_exe()
        if bundled and Path(bundled).exists():
            return bundled
    except Exception:
        return None

    return None


def load_pcm_waveform(audio_path):
    try:
        with wave.open(str(audio_path), "rb") as wav_file:
            sample_width = wav_file.getsampwidth()
            channel_count = wav_file.getnchannels()
            frame_rate = wav_file.getframerate()
            raw_frames = wav_file.readframes(wav_file.getnframes())
    except Exception as error:
        raise ProcessingError(f"Generated WAV file could not be read: {str(error)[:220]}") from error

    if sample_width != 2:
        raise ProcessingError("Generated WAV file is not 16-bit PCM.")
    if frame_rate != 16000:
        raise ProcessingError(f"Generated WAV file has unsupported sample rate {frame_rate}Hz.")

    audio = np.frombuffer(raw_frames, dtype=np.int16).astype(np.float32) / 32768.0
    if channel_count > 1:
        audio = audio.reshape(-1, channel_count).mean(axis=1)
    return audio


def load_whisper_model(whisper_module):
    global _WHISPER_MODEL
    with _WHISPER_LOCK:
        if _WHISPER_MODEL is None:
            _WHISPER_MODEL = whisper_module.load_model(WHISPER_MODEL_NAME)
    return _WHISPER_MODEL


def create_connection(db_path=DATABASE_PATH):
    connection = sqlite3.connect(db_path, timeout=30, check_same_thread=False)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout = 30000")
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def get_db():
    if "db" not in g:
        g.db = create_connection()
    return g.db


@app.teardown_appcontext
def close_db(_error=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    global _DB_INITIALIZED
    with create_connection() as db:
        db.execute("PRAGMA journal_mode = WAL")
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS videos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                original_filename TEXT NOT NULL,
                stored_filename TEXT NOT NULL,
                job_id TEXT,
                status TEXT NOT NULL,
                processing_stage TEXT NOT NULL,
                error_message TEXT,
                uploaded_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users (id)
            )
            """
        )
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                video_id INTEGER NOT NULL UNIQUE,
                transcript_text TEXT,
                summary_json TEXT NOT NULL,
                concepts_json TEXT NOT NULL,
                quiz_json TEXT NOT NULL,
                pdf_filename TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (video_id) REFERENCES videos (id)
            )
            """
        )
        ensure_column(db, "videos", "job_id", "TEXT")
        ensure_column(db, "results", "transcript_text", "TEXT")
        db.execute("CREATE INDEX IF NOT EXISTS idx_videos_job_id ON videos (job_id)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_videos_user_status ON videos (user_id, status)")
        db.execute(
            """
            UPDATE videos
            SET status = ?, processing_stage = ?, error_message = ?, updated_at = ?
            WHERE status IN (?, ?)
            """,
            (
                STATUS_FAILED,
                "Processing failed",
                "Processing was interrupted. Please retry this lecture.",
                utc_now(),
                STATUS_QUEUED,
                STATUS_PROCESSING,
            ),
        )
        db.commit()
    _DB_INITIALIZED = True


def ensure_column(db, table_name, column_name, column_definition):
    columns = {row["name"] for row in db.execute(f"PRAGMA table_info({table_name})").fetchall()}
    if column_name not in columns:
        try:
            db.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_definition}")
        except sqlite3.OperationalError as error:
            if "duplicate column name" not in str(error).lower():
                raise


def ensure_db_initialized():
    if _DB_INITIALIZED:
        return
    with _DB_INIT_LOCK:
        if not _DB_INITIALIZED:
            init_db()


@app.before_request
def ensure_database_for_request():
    ensure_db_initialized()


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def login_required(view):
    @wraps(view)
    def wrapped_view(*args, **kwargs):
        if session.get("user_id") is None:
            flash("Please log in to continue.", "error")
            return redirect(url_for("login"))
        return view(*args, **kwargs)

    return wrapped_view


def get_current_user():
    user_id = session.get("user_id")
    if not user_id:
        return None
    return get_db().execute(
        "SELECT id, name, email FROM users WHERE id = ?",
        (user_id,),
    ).fetchone()


def get_user_video(video_id):
    return get_db().execute(
        """
        SELECT *
        FROM videos
        WHERE id = ? AND user_id = ?
        """,
        (video_id, session["user_id"]),
    ).fetchone()


def get_user_video_by_job(job_id):
    return get_db().execute(
        """
        SELECT *
        FROM videos
        WHERE job_id = ? AND user_id = ?
        """,
        (job_id, session["user_id"]),
    ).fetchone()


def get_video_result(video_id):
    return get_db().execute(
        "SELECT * FROM results WHERE video_id = ?",
        (video_id,),
    ).fetchone()


def load_json_value(value, default=None):
    if not value:
        return default
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return default


def normalize_string_list(values):
    items = []
    seen = set()
    for value in values or []:
        cleaned = normalize_space(value)
        key = cleaned.lower()
        if not cleaned or key in seen:
            continue
        items.append(cleaned)
        seen.add(key)
    return items


def normalize_definition_items(values):
    definitions = []
    for value in values or []:
        if not isinstance(value, dict):
            continue
        term = normalize_space(value.get("term", ""))
        definition = normalize_space(value.get("definition", ""))
        if term and definition:
            definitions.append({"term": term, "definition": definition})
    return definitions


def normalize_summary_for_view(summary_json, concepts_json):
    summary_payload = load_json_value(summary_json, default={})
    concept_items = normalize_string_list(load_json_value(concepts_json, default=[]))

    if isinstance(summary_payload, list):
        return {
            "key_concepts": concept_items,
            "short_explanation": normalize_string_list(summary_payload),
            "important_definitions": [],
        }

    if not isinstance(summary_payload, dict):
        return {
            "key_concepts": concept_items,
            "short_explanation": [],
            "important_definitions": [],
        }

    short_explanation = summary_payload.get("short_explanation", [])
    if isinstance(short_explanation, str):
        short_explanation = [short_explanation]

    key_concepts = normalize_string_list(summary_payload.get("key_concepts", [])) or concept_items
    definitions = normalize_definition_items(summary_payload.get("important_definitions", []))

    return {
        "key_concepts": key_concepts,
        "short_explanation": normalize_string_list(short_explanation),
        "important_definitions": definitions,
    }


def strip_option_prefix(text):
    cleaned = normalize_space(text)
    return normalize_space(re.sub(r"^[A-Da-d][\)\].:\s-]+", "", cleaned))


def resolve_answer_key(answer_value, option_items):
    answer_text = normalize_space(answer_value)
    label_match = re.match(r"^\s*([A-D])(?:[\)\].:\s-]|$)", answer_text, re.IGNORECASE)
    if label_match:
        return label_match.group(1).upper()

    stripped_answer = strip_option_prefix(answer_text).lower()
    for option in option_items:
        if stripped_answer == option["text"].lower():
            return option["id"]
    return None


def normalize_quiz_for_view(quiz_json):
    payload = load_json_value(quiz_json, default=[])
    if not isinstance(payload, list):
        return []

    quiz_items = []
    for item in payload:
        if not isinstance(item, dict):
            continue

        question = normalize_space(item.get("question", ""))
        raw_options = item.get("options", [])
        if not question or not isinstance(raw_options, list) or len(raw_options) != 4:
            continue

        option_items = []
        for index, raw_option in enumerate(raw_options):
            label = "ABCD"[index]
            if isinstance(raw_option, dict):
                option_id = normalize_space(raw_option.get("id", label)).upper()[:1] or label
                option_text = strip_option_prefix(raw_option.get("text", ""))
            else:
                option_id = label
                option_text = strip_option_prefix(raw_option)
            if option_id not in {"A", "B", "C", "D"} or not option_text:
                option_items = []
                break
            option_items.append({"id": option_id, "text": option_text})

        if len(option_items) != 4:
            continue

        answer_key = normalize_space(item.get("answer", ""))
        if answer_key in {"A", "B", "C", "D"}:
            resolved_answer = answer_key
        else:
            resolved_answer = resolve_answer_key(answer_key, option_items)

        if not resolved_answer:
            continue

        answer_text = next(
            (option["text"] for option in option_items if option["id"] == resolved_answer),
            "",
        )
        quiz_items.append(
            {
                "question": question,
                "options": option_items,
                "answer": resolved_answer,
                "answer_text": answer_text,
            }
        )

    return quiz_items


def is_ai_ready():
    api_key = os.getenv("OPENAI_API_KEY", "").strip().lower()
    return DEMO_MODE or api_key not in PLACEHOLDER_VALUES


def openai_config_message():
    if is_ai_ready():
        return ""
    return "OpenAI API key is missing. Add OPENAI_API_KEY to .env, then restart the server."


def user_safe_error_message(message):
    lowered = normalize_space(message).lower()
    if "openai" in lowered and ("not configured" in lowered or "api key" in lowered):
        return openai_config_message()
    if "ffmpeg" in lowered:
        return "Audio extraction failed because FFmpeg is not available or could not read this video."
    if "whisper" in lowered:
        return "Transcription failed. Please try a clearer MP4 file with audible speech."
    if "empty transcript" in lowered or "did not detect speech" in lowered:
        return "No clear speech was detected in this video. Try another lecture recording."
    if "summary" in lowered:
        return "Summary generation failed. Please retry after a moment."
    if "quiz" in lowered:
        return "Quiz generation failed. Please retry after a moment."
    return "Processing failed. Please retry after checking your video and configuration."


def progress_for(stage, status):
    if status == STATUS_FAILED:
        return 100
    if status == STATUS_QUEUED:
        return STAGE_PROGRESS["Queued"]
    return STAGE_PROGRESS.get(stage, 10)


def start_processing(video_id, original_filename, stored_filename, job_id=None):
    with _ACTIVE_JOBS_LOCK:
        existing_job_id = _ACTIVE_JOBS.get(video_id)
        if existing_job_id:
            app.logger.info(
                "lecture_id=%s duplicate_start_ignored existing_job_id=%s",
                video_id,
                existing_job_id,
            )
            return existing_job_id

        job_id = job_id or uuid.uuid4().hex
        _ACTIVE_JOBS[video_id] = job_id

    app.logger.info("lecture_id=%s job_id=%s queued_for_executor", video_id, job_id)
    _EXECUTOR.submit(process_video, video_id, original_filename, stored_filename, job_id)
    return job_id


def process_video(video_id, original_filename, stored_filename, job_id):
    processor = Processor(video_id, original_filename, stored_filename, job_id)
    try:
        processor.run()
    except ProcessingError as error:
        exact_error = str(error)
        app.logger.error(
            "lecture_id=%s job_id=%s processing_error=%s",
            video_id,
            job_id,
            exact_error,
            exc_info=True,
        )
        processor.update_video(STATUS_FAILED, "Processing failed", user_safe_error_message(exact_error))
    except Exception as error:
        app.logger.exception(
            "lecture_id=%s job_id=%s unexpected_processing_failure=%s",
            video_id,
            job_id,
            error,
        )
        processor.update_video(
            STATUS_FAILED,
            "Processing failed",
            "Processing failed unexpectedly. Please retry after checking the server logs.",
        )
    finally:
        with _ACTIVE_JOBS_LOCK:
            if _ACTIVE_JOBS.get(video_id) == job_id:
                _ACTIVE_JOBS.pop(video_id, None)


@app.context_processor
def inject_user():
    return {"current_user": get_current_user()}


@app.route("/")
def index():
    if session.get("user_id"):
        return redirect(url_for("dashboard"))
    return render_template("index.html")


@app.route("/signup", methods=["GET", "POST"])
def signup():
    if session.get("user_id"):
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        username = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not all([username, email, password]):
            flash("All fields are required.", "error")
            return render_template("signup.html", form_data={"name": username, "email": email})

        db = get_db()
        if db.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone():
            flash("An account with this email already exists.", "error")
            return render_template("signup.html", form_data={"name": username, "email": email})

        db.execute(
            "INSERT INTO users (name, email, password_hash, created_at) VALUES (?, ?, ?, ?)",
            (username, email, generate_password_hash(password), utc_now()),
        )
        db.commit()
        flash("Account created. Please log in.", "success")
        return redirect(url_for("login"))

    return render_template("signup.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if session.get("user_id"):
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = get_db().execute(
            "SELECT id, password_hash FROM users WHERE email = ?",
            (email,),
        ).fetchone()

        if user is None or not check_password_hash(user["password_hash"], password):
            flash("Invalid email or password.", "error")
            return render_template("login.html", form_data={"email": email})

        session["user_id"] = user["id"]
        return redirect(url_for("dashboard"))

    return render_template("login.html")


@app.route("/forgot-password")
def forgot_password():
    flash("Password reset is not configured yet. Contact your administrator.", "error")
    return redirect(url_for("login"))


@app.route("/logout")
@login_required
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/dashboard")
@login_required
def dashboard():
    videos = get_db().execute(
        """
        SELECT v.*, r.id AS result_id, r.pdf_filename
        FROM videos v
        LEFT JOIN results r ON r.video_id = v.id
        WHERE v.user_id = ?
        ORDER BY v.uploaded_at DESC
        LIMIT 20
        """,
        (session["user_id"],),
    ).fetchall()

    processed_count = sum(1 for video in videos if video["status"] == STATUS_PROCESSED)
    processing_count = sum(1 for video in videos if video["status"] in {STATUS_QUEUED, STATUS_PROCESSING})

    return render_template(
        "dashboard.html",
        videos=videos,
        processed_count=processed_count,
        processing_count=processing_count,
        ai_ready=is_ai_ready(),
        ai_config_message=openai_config_message(),
    )


@app.route("/upload", methods=["GET", "POST"])
@login_required
def upload():
    if request.method == "POST":
        if not is_ai_ready():
            return upload_error(openai_config_message())

        if "video" not in request.files:
            return upload_error("No video file was selected.")

        video_file = request.files["video"]
        if not video_file or video_file.filename == "":
            return upload_error("Please choose an MP4 video.")
        if not allowed_file(video_file.filename):
            return upload_error("Only MP4 videos are accepted.")

        original_filename = secure_filename(video_file.filename) or f"lecture_{uuid.uuid4().hex[:8]}.mp4"
        if not original_filename.lower().endswith(".mp4"):
            original_filename = f"{original_filename}.mp4"

        stored_filename = f"{uuid.uuid4().hex}_{original_filename}"
        video_file.save(UPLOAD_DIR / stored_filename)

        now = utc_now()
        job_id = uuid.uuid4().hex
        db = get_db()
        cursor = db.execute(
            """
            INSERT INTO videos
                (user_id, original_filename, stored_filename, job_id, status, processing_stage, uploaded_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session["user_id"],
                original_filename,
                stored_filename,
                job_id,
                STATUS_QUEUED,
                "Queued for processing",
                now,
                now,
            ),
        )
        db.commit()
        lecture_id = cursor.lastrowid
        start_processing(lecture_id, original_filename, stored_filename, job_id)

        redirect_url = url_for("processing", lecture_id=lecture_id)
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return jsonify({"ok": True, "job_id": job_id, "redirect": redirect_url}), 202
        return redirect(redirect_url)

    return redirect(url_for("dashboard"))


def upload_error(message):
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return jsonify({"ok": False, "message": message}), 400
    flash(message, "error")
    return redirect(url_for("dashboard"))


@app.route("/processing/<int:lecture_id>")
@login_required
def processing(lecture_id):
    video = get_user_video(lecture_id)
    if video is None:
        flash("Lecture video not found.", "error")
        return redirect(url_for("dashboard"))
    if video["status"] == STATUS_PROCESSED:
        return redirect(url_for("result", lecture_id=lecture_id))
    return render_template("processing.html", lecture=video, video=video)


@app.route("/lecture/<int:lecture_id>/status")
@login_required
def lecture_status(lecture_id):
    video = get_user_video(lecture_id)
    if video is None:
        return jsonify({"ok": False, "message": "Lecture video not found."}), 404

    return jsonify(build_status_payload(video))


@app.route("/jobs/<job_id>/status")
@login_required
def job_status(job_id):
    video = get_user_video_by_job(job_id)
    if video is None:
        return jsonify({"ok": False, "message": "Job not found."}), 404

    return jsonify(build_status_payload(video))


def build_status_payload(video):
    payload = {
        "ok": True,
        "lecture_id": video["id"],
        "job_id": video["job_id"],
        "status": video["status"],
        "stage": video["processing_stage"],
        "progress": progress_for(video["processing_stage"], video["status"]),
        "error_message": video["error_message"],
    }
    if video["status"] == STATUS_PROCESSED:
        payload["redirect"] = url_for("result", lecture_id=video["id"])
    return payload


@app.route("/lecture/<int:lecture_id>/retry", methods=["POST"])
@login_required
def retry_lecture(lecture_id):
    video = get_user_video(lecture_id)
    if video is None:
        flash("Lecture video not found.", "error")
        return redirect(url_for("dashboard"))
    if video["status"] in {STATUS_QUEUED, STATUS_PROCESSING}:
        flash("This lecture is already processing.", "error")
        return redirect(url_for("processing", lecture_id=lecture_id))
    if not is_ai_ready():
        flash(openai_config_message(), "error")
        return redirect(url_for("dashboard"))

    job_id = uuid.uuid4().hex
    db = get_db()
    db.execute("DELETE FROM results WHERE video_id = ?", (lecture_id,))
    db.execute(
        """
        UPDATE videos
        SET status = ?, processing_stage = ?, error_message = ?, job_id = ?, updated_at = ?
        WHERE id = ?
        """,
        (STATUS_QUEUED, "Queued for retry", None, job_id, utc_now(), lecture_id),
    )
    db.commit()
    start_processing(lecture_id, video["original_filename"], video["stored_filename"], job_id)
    return redirect(url_for("processing", lecture_id=lecture_id))


@app.route("/lecture/<int:lecture_id>/result")
@login_required
def result(lecture_id):
    video = get_user_video(lecture_id)
    if video is None:
        flash("Lecture video not found.", "error")
        return redirect(url_for("dashboard"))
    if video["status"] != STATUS_PROCESSED:
        return redirect(url_for("processing", lecture_id=lecture_id))

    result_row = get_video_result(lecture_id)
    if result_row is None:
        flash("Result is missing. Retry generation.", "error")
        return redirect(url_for("dashboard"))

    transcript_text = result_row["transcript_text"] or ""
    transcript_missing = not bool(transcript_text)
    if transcript_missing:
        transcript_text = (
            "Transcript unavailable for this lecture. Re-upload or retry processing to regenerate it."
        )

    summary_data = normalize_summary_for_view(result_row["summary_json"], result_row["concepts_json"])
    quiz_items = normalize_quiz_for_view(result_row["quiz_json"])

    return render_template(
        "result.html",
        lecture=video,
        video=video,
        result=result_row,
        transcript_text=transcript_text,
        transcript_missing=transcript_missing,
        summary_data=summary_data,
        quiz_items=quiz_items,
    )


@app.route("/lecture/<int:lecture_id>/download")
@login_required
def download_pdf(lecture_id):
    video = get_user_video(lecture_id)
    result_row = get_video_result(lecture_id) if video is not None else None
    if result_row is None:
        flash("Summary PDF is not available yet.", "error")
        return redirect(url_for("dashboard"))

    pdf_path = PDF_DIR / result_row["pdf_filename"]
    if not pdf_path.exists():
        flash("Summary PDF file is missing. Retry generation.", "error")
        return redirect(url_for("dashboard"))

    download_name = f"{Path(video['original_filename']).stem}_learning_material.pdf"
    return send_file(pdf_path, as_attachment=True, download_name=download_name)


@app.errorhandler(413)
def file_too_large(_error):
    return upload_error(f"File is too large. Maximum supported size is {MAX_UPLOAD_MB}MB.")
