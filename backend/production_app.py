import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from functools import wraps
from logging.handlers import RotatingFileHandler
from pathlib import Path
from threading import Lock

from dotenv import load_dotenv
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

# Configure logging early
logging.basicConfig(
    level=logging.DEBUG,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

from backend.ai_service import AIGenerationError, LectureAIService, has_remote_generation
from backend.audio_processor import AudioChunkProcessor
from backend.pdf_builder import build_learning_pdf
from backend.error_handling import RobustExecutor, GEMINI_RETRY_CONFIG, TRANSCRIPTION_RETRY_CONFIG


logger.info("[production_app] Loading .env with relative path")
load_dotenv(dotenv_path=".env")
logger.info(f"[production_app] Current working directory: {os.getcwd()}")

ROOT_DIR = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = ROOT_DIR / "templates"
STATIC_DIR = ROOT_DIR / "static"
UPLOAD_DIR = ROOT_DIR / "uploads"
AUDIO_DIR = ROOT_DIR / "audio"
OUTPUT_DIR = ROOT_DIR / "outputs"
LOG_DIR = ROOT_DIR / "logs"
DATABASE_PATH = ROOT_DIR / "app.db"


def env_flag(name, default=False):
    raw_value = os.getenv(name)
    if raw_value is None:
        return default
    return raw_value.strip().lower() in {"1", "true", "yes", "on"}


ALLOWED_EXTENSIONS = {"mp4"}
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "500"))
WHISPER_MODEL_NAME = (os.getenv("WHISPER_MODEL", "tiny") or "tiny").strip()
DEMO_MODE = env_flag("LECTUREAI_DEMO_MODE", False)
POLL_SECONDS = max(1, int(os.getenv("LECTUREAI_POLL_SECONDS", "2")))

STATUS_QUEUED = "Queued"
STATUS_PROCESSING = "Processing"
STATUS_PROCESSED = "Processed"
STATUS_FAILED = "Failed"

PROCESSING_STAGES = {
    "queued": "Queued for processing",
    "extract": "Extracting audio",
    "transcribe": "Transcribing audio",
    "clean": "Cleaning transcript",
    "summary": "Generating summary",
    "quiz": "Generating quiz",
    "save": "Saving outputs",
    "clone": "Loading cached result",
    "failed": "Processing failed",
    "complete": "Processed",
}

PIPELINE_STEPS = [
    PROCESSING_STAGES["extract"],
    PROCESSING_STAGES["transcribe"],
    PROCESSING_STAGES["clean"],
    PROCESSING_STAGES["summary"],
    PROCESSING_STAGES["quiz"],
]

STAGE_PROGRESS = {
    PROCESSING_STAGES["queued"]: 8,
    PROCESSING_STAGES["extract"]: 18,
    PROCESSING_STAGES["transcribe"]: 36,
    PROCESSING_STAGES["clean"]: 54,
    PROCESSING_STAGES["summary"]: 72,
    PROCESSING_STAGES["quiz"]: 88,
    PROCESSING_STAGES["save"]: 96,
    PROCESSING_STAGES["clone"]: 82,
    PROCESSING_STAGES["failed"]: 100,
    PROCESSING_STAGES["complete"]: 100,
}

_WHISPER_MODEL = None
_WHISPER_LOCK = Lock()
_DB_INITIALIZED = False
_DB_INIT_LOCK = Lock()
_ACTIVE_JOBS = {}
_ACTIVE_JOBS_LOCK = Lock()
_DEPENDENCY_NOTICE = None
_DEPENDENCY_NOTICE_LOCK = Lock()
_EXECUTOR = ThreadPoolExecutor(max_workers=max(1, int(os.getenv("LECTUREAI_WORKERS", "2"))))

for directory in (UPLOAD_DIR, AUDIO_DIR, OUTPUT_DIR, LOG_DIR):
    directory.mkdir(parents=True, exist_ok=True)

app = Flask(__name__, template_folder=str(TEMPLATE_DIR), static_folder=str(STATIC_DIR))
app.config["SECRET_KEY"] = os.getenv("FLASK_SECRET_KEY", "dev-secret-change-me")
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_MB * 1024 * 1024


def configure_logging():
    app.logger.setLevel(logging.INFO)
    if any(isinstance(handler, RotatingFileHandler) for handler in app.logger.handlers):
        return

    handler = RotatingFileHandler(
        LOG_DIR / "lectureai.log",
        maxBytes=1_000_000,
        backupCount=5,
        encoding="utf-8",
    )
    handler.setLevel(logging.INFO)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s"))
    app.logger.addHandler(handler)


configure_logging()


class ProcessingError(RuntimeError):
    pass


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def normalize_space(text):
    return re.sub(r"\s+", " ", str(text or "")).strip()


def title_from_filename(filename):
    stem = Path(filename).stem
    return normalize_space(re.sub(r"[_-]+", " ", stem)).title() or "Lecture"


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def hash_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def resolve_ffmpeg_binary():
    configured = os.getenv("FFMPEG_BINARY", "").strip()
    if configured and Path(configured).exists():
        return configured
    return shutil.which("ffmpeg")


def load_whisper_model():
    global _WHISPER_MODEL
    with _WHISPER_LOCK:
        if _WHISPER_MODEL is None:
            import whisper

            _WHISPER_MODEL = whisper.load_model(WHISPER_MODEL_NAME)
    return _WHISPER_MODEL


def create_connection(db_path=DATABASE_PATH):
    connection = sqlite3.connect(db_path, timeout=30, check_same_thread=False)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout = 30000")
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def get_table_columns(db, table_name):
    return {row["name"] for row in db.execute(f"PRAGMA table_info({table_name})").fetchall()}


def ensure_column(db, table_name, column_name, column_definition):
    columns = get_table_columns(db, table_name)
    if column_name in columns:
        return
    try:
        db.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_definition}")
    except sqlite3.OperationalError as error:
        if "duplicate column name" not in str(error).lower():
            raise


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
                file_hash TEXT,
                job_id TEXT,
                cache_source_id INTEGER,
                status TEXT NOT NULL,
                processing_stage TEXT NOT NULL,
                progress_percent INTEGER DEFAULT 8,
                error_message TEXT,
                uploaded_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users (id),
                FOREIGN KEY (cache_source_id) REFERENCES videos (id)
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
                concepts_json TEXT,
                quiz_json TEXT NOT NULL,
                output_filename TEXT,
                pdf_filename TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (video_id) REFERENCES videos (id)
            )
            """
        )
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS quiz_attempts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                video_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                score INTEGER NOT NULL,
                total_questions INTEGER NOT NULL,
                percentage REAL NOT NULL,
                answers_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (video_id) REFERENCES videos (id),
                FOREIGN KEY (user_id) REFERENCES users (id)
            )
            """
        )
        ensure_column(db, "videos", "file_hash", "TEXT")
        ensure_column(db, "videos", "job_id", "TEXT")
        ensure_column(db, "videos", "cache_source_id", "INTEGER")
        ensure_column(db, "videos", "progress_percent", "INTEGER DEFAULT 8")
        ensure_column(db, "results", "transcript_text", "TEXT")
        ensure_column(db, "results", "concepts_json", "TEXT")
        ensure_column(db, "results", "output_filename", "TEXT")
        ensure_column(db, "results", "pdf_filename", "TEXT")
        db.execute("CREATE INDEX IF NOT EXISTS idx_videos_job_id ON videos (job_id)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_videos_user_status ON videos (user_id, status)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_videos_file_hash ON videos (file_hash)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_quiz_attempts_video_user ON quiz_attempts (video_id, user_id)")
        db.execute(
            """
            UPDATE videos
            SET status = ?, processing_stage = ?, error_message = ?, updated_at = ?
            WHERE status IN (?, ?)
            """,
            (
                STATUS_FAILED,
                PROCESSING_STAGES["failed"],
                "Processing was interrupted. Please retry this lecture.",
                utc_now(),
                STATUS_QUEUED,
                STATUS_PROCESSING,
            ),
        )
        db.commit()
    _DB_INITIALIZED = True


def ensure_db_initialized():
    if _DB_INITIALIZED:
        return
    with _DB_INIT_LOCK:
        if not _DB_INITIALIZED:
            init_db()


def get_db():
    if "db" not in g:
        g.db = create_connection()
    return g.db


@app.before_request
def prepare_db():
    ensure_db_initialized()


@app.teardown_appcontext
def close_db(_error=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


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
        "SELECT * FROM videos WHERE id = ? AND user_id = ?",
        (video_id, session["user_id"]),
    ).fetchone()


def get_user_video_by_job(job_id):
    return get_db().execute(
        "SELECT * FROM videos WHERE job_id = ? AND user_id = ?",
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
        if not cleaned:
            continue
        key = cleaned.lower()
        if key in seen:
            continue
        seen.add(key)
        items.append(cleaned)
    return items


def normalize_definition_items(values):
    items = []
    for value in values or []:
        if not isinstance(value, dict):
            continue
        term = normalize_space(value.get("term", ""))
        definition = normalize_space(value.get("definition", ""))
        if term and definition:
            items.append({"term": term, "definition": definition})
    return items


def normalize_summary_for_view(summary_json):
    payload = load_json_value(summary_json, default={})
    if isinstance(payload, list):
        return {
            "key_points": [],
            "explanation": normalize_string_list(payload),
            "important_terms": [],
        }
    if not isinstance(payload, dict):
        return {"key_points": [], "explanation": [], "important_terms": []}

    key_points = normalize_string_list(payload.get("key_points") or payload.get("key_concepts") or [])
    explanation = payload.get("explanation") or payload.get("short_explanation") or []
    if isinstance(explanation, str):
        explanation = [explanation]
    important_terms = normalize_definition_items(
        payload.get("important_terms") or payload.get("important_definitions") or []
    )
    return {
        "key_points": key_points,
        "explanation": normalize_string_list(explanation),
        "important_terms": important_terms,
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

    items = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        question = normalize_space(item.get("question", ""))
        raw_options = item.get("options")
        if not question or not isinstance(raw_options, list) or len(raw_options) != 4:
            continue

        options = []
        for index, raw_option in enumerate(raw_options):
            label = "ABCD"[index]
            if isinstance(raw_option, dict):
                option_id = normalize_space(raw_option.get("id", label)).upper()[:1] or label
                option_text = strip_option_prefix(raw_option.get("text", ""))
            else:
                option_id = label
                option_text = strip_option_prefix(raw_option)
            if option_id not in {"A", "B", "C", "D"} or not option_text:
                options = []
                break
            options.append({"id": option_id, "text": option_text})

        if len(options) != 4:
            continue

        answer_key = resolve_answer_key(item.get("answer", ""), options)
        if not answer_key:
            continue
        items.append(
            {
                "question": question,
                "options": options,
                "answer": answer_key,
                "answer_text": next(
                    (option["text"] for option in options if option["id"] == answer_key),
                    "",
                ),
            }
        )
    return items


def write_output_bundle(path, lecture_title, transcript_text, summary_data, quiz_items):
    lines = [
        f"Lecture Title: {lecture_title}",
        "",
        "=== CLEAN TRANSCRIPT ===",
        transcript_text,
        "",
        "=== SUMMARY ===",
        "Key Points:",
    ]
    for point in summary_data.get("key_points", []):
        lines.append(f"- {point}")

    lines.extend(["", "Explanation:"])
    for paragraph in summary_data.get("explanation", []):
        lines.extend([paragraph, ""])

    lines.append("Important Terms:")
    for item in summary_data.get("important_terms", []):
        lines.append(f"- {item['term']}: {item['definition']}")

    lines.extend(["", "=== QUIZ ==="])
    for index, item in enumerate(quiz_items, start=1):
        lines.append(f"{index}. {item['question']}")
        for option in item["options"]:
            lines.append(f"   {option['id']}. {option['text']}")
        lines.append(f"   Answer: {item['answer']}")
        lines.append("")

    path.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")


def is_ai_ready():
    return True


def generation_mode_label():
    if DEMO_MODE:
        return "Demo Mode"
    if has_remote_generation():
        return "Whisper + Gemini"
    return "Whisper + Local Fallback"


def ai_config_message():
    if DEMO_MODE:
        logger.info("[ai_config_message] DEMO_MODE enabled")
        return (
            "Demo mode is enabled. The app will generate sample transcript, summary, and quiz data "
            "without requiring FFmpeg, Whisper, or Gemini."
        )
    has_remote = has_remote_generation()
    logger.info(f"[ai_config_message] has_remote_generation={has_remote}, GEMINI_API_KEY={os.getenv('GEMINI_API_KEY', 'NOT_SET')}")
    if has_remote:
        logger.info("[ai_config_message] Gemini is configured, returning empty message")
        return ""
    logger.warning("[ai_config_message] Gemini not configured, returning warning message")
    return (
        "Gemini is not configured, so uploads still work with Whisper transcription plus local paragraph "
        "summary, bullet summary, and quiz generation. Add GEMINI_API_KEY for richer AI-generated notes."
    )


def dependency_config_message():
    global _DEPENDENCY_NOTICE
    if DEMO_MODE:
        return ""
    if _DEPENDENCY_NOTICE is not None:
        return _DEPENDENCY_NOTICE

    with _DEPENDENCY_NOTICE_LOCK:
        if _DEPENDENCY_NOTICE is not None:
            return _DEPENDENCY_NOTICE

        issues = []
        if not resolve_ffmpeg_binary():
            issues.append("FFmpeg is not installed or not available on PATH.")
        try:
            import whisper  # noqa: F401
        except Exception:
            issues.append("Whisper cannot load in this Python environment.")

        _DEPENDENCY_NOTICE = " ".join(issues)
        return _DEPENDENCY_NOTICE


def user_safe_error_message(message):
    lowered = normalize_space(message).lower()
    if "gemini api key is missing" in lowered or ("gemini" in lowered and "api key" in lowered):
        return ai_config_message()
    if "ffmpeg not installed or not in path" in lowered:
        return "FFmpeg not installed or not in PATH"
    if "audio extraction failed" in lowered or "ffmpeg" in lowered:
        return "Audio extraction failed. Check FFmpeg and make sure the MP4 file is valid."
    if "audio transcription failed" in lowered or "transcrib" in lowered or "whisper" in lowered:
        return "Whisper transcription failed. Try a clearer lecture recording with audible speech."
    if "empty transcript" in lowered:
        return "The lecture did not produce a usable transcript. Try a clearer video."
    if "summary" in lowered:
        return "Summary generation failed. Please retry in a moment."
    if "quiz" in lowered:
        return "Quiz generation failed. Please retry in a moment."
    if "transcript" in lowered:
        return "Transcript cleaning failed. Please retry in a moment."
    return "Processing failed. Please check the server logs and retry the lecture."


def progress_for(stage, status):
    if status in {STATUS_FAILED, STATUS_PROCESSED}:
        return 100
    return STAGE_PROGRESS.get(stage, 10)


def update_video_status(video_id, status, stage, error_message=None, job_id=None, progress=None):
    with create_connection() as db:
        db.execute(
            """
            UPDATE videos
            SET status = ?, processing_stage = ?, error_message = ?, progress_percent = COALESCE(?, progress_percent), job_id = COALESCE(?, job_id), updated_at = ?
            WHERE id = ?
            """,
            (status, stage, error_message, progress, job_id, utc_now(), video_id),
        )
        db.commit()


def build_status_payload(video):
    stored_progress = video["progress_percent"] if "progress_percent" in video.keys() else None
    payload = {
        "ok": True,
        "lecture_id": video["id"],
        "job_id": video["job_id"],
        "status": video["status"],
        "stage": video["processing_stage"],
        "progress": stored_progress if stored_progress is not None else progress_for(video["processing_stage"], video["status"]),
        "error_message": video["error_message"],
    }
    if video["status"] == STATUS_PROCESSED:
        payload["redirect"] = url_for("result", lecture_id=video["id"])
    return payload


def find_completed_cache(db, file_hash, exclude_video_id=None):
    query = """
        SELECT v.*, r.summary_json, r.quiz_json, r.transcript_text
        FROM videos v
        JOIN results r ON r.video_id = v.id
        WHERE v.file_hash = ? AND v.status = ?
    """
    params = [file_hash, STATUS_PROCESSED]
    if exclude_video_id is not None:
        query += " AND v.id != ?"
        params.append(exclude_video_id)
    query += " ORDER BY v.updated_at DESC LIMIT 1"
    return db.execute(query, tuple(params)).fetchone()


def find_active_cache_source(db, file_hash, exclude_video_id=None):
    query = """
        SELECT *
        FROM videos
        WHERE file_hash = ? AND status IN (?, ?)
    """
    params = [file_hash, STATUS_QUEUED, STATUS_PROCESSING]
    if exclude_video_id is not None:
        query += " AND id != ?"
        params.append(exclude_video_id)
    query += " ORDER BY updated_at DESC LIMIT 1"
    return db.execute(query, tuple(params)).fetchone()


def clone_result_to_video(source_video_id, target_video_id):
    with create_connection() as db:
        source_result = db.execute("SELECT * FROM results WHERE video_id = ?", (source_video_id,)).fetchone()
        target_video = db.execute("SELECT * FROM videos WHERE id = ?", (target_video_id,)).fetchone()
        if source_result is None or target_video is None:
            raise ProcessingError("Cached result could not be loaded.")

        lecture_title = title_from_filename(target_video["original_filename"])
        transcript_text = source_result["transcript_text"] or ""
        summary_data = normalize_summary_for_view(source_result["summary_json"])
        quiz_items = normalize_quiz_for_view(source_result["quiz_json"])
        output_filename = f"{target_video_id}.txt"
        pdf_filename = f"{target_video_id}.pdf"

        write_output_bundle(OUTPUT_DIR / output_filename, lecture_title, transcript_text, summary_data, quiz_items)
        build_learning_pdf(OUTPUT_DIR / pdf_filename, lecture_title, transcript_text, summary_data, quiz_items)

        now = utc_now()
        db.execute(
            """
            INSERT INTO results
                (video_id, transcript_text, summary_json, concepts_json, quiz_json, output_filename, pdf_filename, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(video_id) DO UPDATE SET
                transcript_text = excluded.transcript_text,
                summary_json = excluded.summary_json,
                concepts_json = excluded.concepts_json,
                quiz_json = excluded.quiz_json,
                output_filename = excluded.output_filename,
                pdf_filename = excluded.pdf_filename,
                updated_at = excluded.updated_at
            """,
            (
                target_video_id,
                transcript_text,
                source_result["summary_json"],
                source_result["concepts_json"] if "concepts_json" in source_result.keys() else json.dumps(summary_data.get("key_points", []), ensure_ascii=False),
                source_result["quiz_json"],
                output_filename,
                pdf_filename,
                now,
                now,
            ),
        )
        db.execute(
            """
            UPDATE videos
            SET status = ?, processing_stage = ?, progress_percent = ?, error_message = NULL, cache_source_id = ?, updated_at = ?
            WHERE id = ?
            """,
            (STATUS_PROCESSED, PROCESSING_STAGES["complete"], 100, source_video_id, now, target_video_id),
        )
        db.commit()


def wait_for_source_and_clone(source_video_id, target_video_id, job_id):
    try:
        while True:
            with create_connection() as db:
                source_video = db.execute("SELECT * FROM videos WHERE id = ?", (source_video_id,)).fetchone()
                if source_video is None:
                    raise ProcessingError("Cached source lecture disappeared.")
                if source_video["status"] == STATUS_PROCESSED:
                    update_video_status(target_video_id, STATUS_PROCESSING, PROCESSING_STAGES["clone"], job_id=job_id, progress=82)
                    clone_result_to_video(source_video_id, target_video_id)
                    return
                if source_video["status"] == STATUS_FAILED:
                    raise ProcessingError(source_video["error_message"] or "The matching lecture failed to process.")
            time.sleep(POLL_SECONDS)
    except ProcessingError as error:
        update_video_status(
            target_video_id,
            STATUS_FAILED,
            PROCESSING_STAGES["failed"],
            user_safe_error_message(str(error)),
            job_id=job_id,
        )
    except Exception as error:
        app.logger.exception(
            "target_video_id=%s source_video_id=%s cached_clone_failed=%s",
            target_video_id,
            source_video_id,
            error,
        )
        update_video_status(
            target_video_id,
            STATUS_FAILED,
            PROCESSING_STAGES["failed"],
            "Cached result loading failed. Please retry the upload.",
            job_id=job_id,
        )
    finally:
        with _ACTIVE_JOBS_LOCK:
            if _ACTIVE_JOBS.get(target_video_id) == job_id:
                _ACTIVE_JOBS.pop(target_video_id, None)


class Processor:
    def __init__(self, video_id, original_filename, stored_filename, job_id, db_path=DATABASE_PATH):
        self.video_id = video_id
        self.original_filename = original_filename
        self.stored_filename = stored_filename
        self.job_id = job_id
        self.db_path = db_path
        self.video_path = UPLOAD_DIR / stored_filename
        self.audio_path = AUDIO_DIR / f"{video_id}.wav"
        self.output_filename = f"{video_id}.txt"
        self.output_path = OUTPUT_DIR / self.output_filename
        self.pdf_filename = f"{video_id}.pdf"
        self.pdf_path = OUTPUT_DIR / self.pdf_filename
        self.ai_service = LectureAIService()
        self.executor = RobustExecutor(GEMINI_RETRY_CONFIG)

    def run(self):
        asyncio.run(self.run_async())

    async def run_async(self):
        lecture_title = title_from_filename(self.original_filename)
        app.logger.info("lecture_id=%s job_id=%s pipeline_started", self.video_id, self.job_id)

        try:
            self.update_video(STATUS_PROCESSING, PROCESSING_STAGES["extract"], clear_error=True)
            app.logger.info("[STEP 1] Extracting audio")
            self.extract_audio()
            app.logger.info("Step: Extracting audio done")

            self.update_video(STATUS_PROCESSING, PROCESSING_STAGES["transcribe"], clear_error=True)
            app.logger.info("[STEP 2] Transcribing (using concurrent chunking)")
            raw_transcript = await self.transcribe_async()
            if not raw_transcript:
                raise ProcessingError("Transcription produced empty result.")
            app.logger.info("Step: Transcribing audio done")

            self.update_video(STATUS_PROCESSING, PROCESSING_STAGES["clean"], clear_error=True)
            app.logger.info("[STEP 3] Cleaning transcript")
            
            # Use retry logic for AI operations
            async def clean_with_retry():
                return await self.ai_service.clean_transcript(raw_transcript, lecture_title)
            
            try:
                cleaned_transcript = await self.executor.execute_async(
                    clean_with_retry,
                    "Transcript cleaning",
                    on_retry=lambda att, err: app.logger.warning(f"Retry cleaning: {err}"),
                )
            except AIGenerationError as error:
                raise ProcessingError(str(error)) from error

            if not normalize_space(cleaned_transcript):
                raise ProcessingError("Clean transcript is empty.")

            self.update_video(STATUS_PROCESSING, PROCESSING_STAGES["summary"], clear_error=True, progress=85)
            app.logger.info("[STEP 4] Generating summary and quiz (in parallel with retry)")
            
            # Create retry-wrapped tasks for parallel execution
            async def summary_with_retry():
                return await self.ai_service.generate_summary(cleaned_transcript, lecture_title)
            
            async def quiz_with_retry():
                return await self.ai_service.generate_quiz(cleaned_transcript, lecture_title)
            
            try:
                summary_task = self.executor.execute_async(summary_with_retry, "Summary generation")
                quiz_task = self.executor.execute_async(quiz_with_retry, "Quiz generation")
                summary_data = await summary_task
                self.update_video(STATUS_PROCESSING, PROCESSING_STAGES["quiz"], clear_error=True, progress=92)
                app.logger.info("Step: Generating summary done")
                app.logger.info("Step: Generating quiz started")
                quiz_items = await quiz_task
            except AIGenerationError as error:
                raise ProcessingError(str(error)) from error

            self.update_video(STATUS_PROCESSING, PROCESSING_STAGES["save"], clear_error=True)
            app.logger.info("[STEP 5] Saving outputs")
            self.save_outputs(lecture_title, cleaned_transcript, summary_data, quiz_items)
            app.logger.info("Step: Saving outputs done")
            
            self.update_video(STATUS_PROCESSED, PROCESSING_STAGES["complete"], clear_error=True, progress=100)
            app.logger.info("lecture_id=%s job_id=%s pipeline_completed", self.video_id, self.job_id)

        except ProcessingError:
            raise
        except Exception as error:
            app.logger.exception("Unexpected error in pipeline")
            raise ProcessingError(f"Pipeline failed: {str(error)[:200]}") from error

    def update_video(self, status, stage, error_message=None, clear_error=False, progress=None):
        error_value = None if clear_error else error_message
        with create_connection(self.db_path) as db:
            db.execute(
                """
                UPDATE videos
                SET status = ?, processing_stage = ?, error_message = ?, progress_percent = COALESCE(?, progress_percent), job_id = ?, updated_at = ?
                WHERE id = ?
                """,
                (status, stage, error_value, progress if progress is not None else STAGE_PROGRESS.get(stage), self.job_id, utc_now(), self.video_id),
            )
            db.commit()

    def extract_audio(self):
        if DEMO_MODE:
            self.audio_path.write_bytes(b"")
            return

        ffmpeg_binary = resolve_ffmpeg_binary()

        print("\n===== DEBUG AUDIO EXTRACTION =====")
        print("VIDEO PATH:", self.video_path)
        print("FILE EXISTS:", self.video_path.exists())
        print("FFMPEG:", ffmpeg_binary)
        print("=================================\n")

        if not ffmpeg_binary:
            raise ProcessingError("FFmpeg not installed or not in PATH")

        if not self.video_path.exists():
            raise ProcessingError(f"Video file not found: {self.video_path}")

        startupinfo = None
        if os.name == "nt":
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW

        cmd = [
            ffmpeg_binary,
            "-y",
            "-nostdin",
            "-loglevel", "error",
            "-threads", "4",
            "-i", str(self.video_path),
            "-vn",
            "-ac", "1",
            "-ar", "16000",
            "-f", "wav",
            str(self.audio_path)
        ]
        
        print("RUNNING:", " ".join(cmd))

        try:
            completed = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                startupinfo=startupinfo,
                timeout=120
            )

            print("FFMPEG RETURN CODE:", completed.returncode)

            if completed.returncode != 0:
                print("FFMPEG ERROR:", completed.stderr)
                raise ProcessingError("Audio extraction failed")

        except subprocess.TimeoutExpired:
            raise ProcessingError("FFmpeg timeout (stuck process)")

        except Exception as e:
            raise ProcessingError(f"Audio extraction error: {str(e)}")

    async def transcribe_async(self):
        """Transcribe audio using concurrent chunking for faster processing."""
        if DEMO_MODE:
            # Simulate transcription with a brief delay
            await asyncio.sleep(0.5)
            return (
                f"This lecture introduces {title_from_filename(self.original_filename)}. "
                "It explains the core concept, key terms, examples, and revision cues for learners."
            )

        try:
            max_workers = max(2, int(os.getenv("AUDIO_CHUNK_WORKERS", "4")))
            chunk_duration = max(30, min(int(os.getenv("AUDIO_CHUNK_SECONDS", "45")), 120))
            
            processor = AudioChunkProcessor(
                model_name=WHISPER_MODEL_NAME,
                max_workers=max_workers,
                chunk_duration=chunk_duration,
            )
            
            # Run transcription in thread pool to avoid blocking
            def on_chunk_progress(chunk_index, total_chunks):
                chunk_progress = 36 + int((chunk_index / max(total_chunks, 1)) * 16)
                app.logger.info(
                    "lecture_id=%s job_id=%s transcription_chunk=%s/%s progress=%s",
                    self.video_id,
                    self.job_id,
                    chunk_index,
                    total_chunks,
                    chunk_progress,
                )
                self.update_video(
                    STATUS_PROCESSING,
                    PROCESSING_STAGES["transcribe"],
                    clear_error=True,
                    progress=min(chunk_progress, 52),
                )

            transcript = await processor.transcribe_audio_async(
                str(self.audio_path),
                output_dir=AUDIO_DIR / f"chunks_{self.video_id}",
                progress_callback=on_chunk_progress,
            )
            
            if not transcript:
                raise ProcessingError("Transcription produced empty result.")
            return transcript
            
        except FileNotFoundError as error:
            raise ProcessingError(f"Audio file not found: {str(error)}") from error
        except ProcessingError:
            raise
        except Exception as error:
            app.logger.exception("Transcription error: %s", error)
            raise ProcessingError(f"Audio transcription failed: {str(error)[:220]}") from error

    def transcribe(self):
        """Fallback synchronous transcription (for backward compatibility)."""
        if DEMO_MODE:
            return (
                f"This lecture introduces {title_from_filename(self.original_filename)}. "
                "It explains the core concept, key terms, examples, and revision cues for learners."
            )

        try:
            model = load_whisper_model()
            result = model.transcribe(str(self.audio_path), fp16=False, verbose=False)
        except ImportError as error:
            raise ProcessingError("Whisper is not installed. Run pip install openai-whisper.") from error
        except Exception as error:
            raise ProcessingError(f"Whisper transcription failed: {str(error)[:220]}") from error

        transcript = normalize_space(result.get("text", ""))
        if not transcript:
            raise ProcessingError("Whisper returned an empty transcript.")
        return transcript

    def save_outputs(self, lecture_title, transcript_text, summary_data, quiz_items):
        write_output_bundle(self.output_path, lecture_title, transcript_text, summary_data, quiz_items)
        build_learning_pdf(self.pdf_path, lecture_title, transcript_text, summary_data, quiz_items)
        now = utc_now()
        concepts_json = json.dumps(summary_data.get("key_points", []), ensure_ascii=False)
        with create_connection(self.db_path) as db:
            db.execute(
                """
                INSERT INTO results
                    (video_id, transcript_text, summary_json, concepts_json, quiz_json, output_filename, pdf_filename, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(video_id) DO UPDATE SET
                    transcript_text = excluded.transcript_text,
                    summary_json = excluded.summary_json,
                    concepts_json = excluded.concepts_json,
                    quiz_json = excluded.quiz_json,
                    output_filename = excluded.output_filename,
                    pdf_filename = excluded.pdf_filename,
                    updated_at = excluded.updated_at
                """,
                (
                    self.video_id,
                    transcript_text,
                    json.dumps(summary_data, ensure_ascii=False),
                    concepts_json,
                    json.dumps(quiz_items, ensure_ascii=False),
                    self.output_filename,
                    self.pdf_filename,
                    now,
                    now,
                ),
            )
            db.commit()


def process_video(video_id, original_filename, stored_filename, job_id):
    processor = None
    try:
        processor = Processor(video_id, original_filename, stored_filename, job_id)
        processor.run()
    except ProcessingError as error:
        exact_error = str(error)
        app.logger.error("lecture_id=%s job_id=%s processing_error=%s", video_id, job_id, exact_error, exc_info=True)
        if processor is not None:
            processor.update_video(STATUS_FAILED, PROCESSING_STAGES["failed"], user_safe_error_message(exact_error))
        else:
            update_video_status(
                video_id,
                STATUS_FAILED,
                PROCESSING_STAGES["failed"],
                user_safe_error_message(exact_error),
                job_id=job_id,
            )
    except Exception as error:
        app.logger.exception("lecture_id=%s job_id=%s unexpected_processing_failure=%s", video_id, job_id, error)
        if processor is not None:
            processor.update_video(
                STATUS_FAILED,
                PROCESSING_STAGES["failed"],
                "Processing failed unexpectedly. Please retry after checking the logs.",
            )
        else:
            update_video_status(
                video_id,
                STATUS_FAILED,
                PROCESSING_STAGES["failed"],
                "Processing failed unexpectedly. Please retry after checking the logs.",
                job_id=job_id,
            )
    finally:
        with _ACTIVE_JOBS_LOCK:
            if _ACTIVE_JOBS.get(video_id) == job_id:
                _ACTIVE_JOBS.pop(video_id, None)


def start_processing(video_id, original_filename, stored_filename, job_id=None):
    with _ACTIVE_JOBS_LOCK:
        existing_job_id = _ACTIVE_JOBS.get(video_id)
        if existing_job_id:
            return existing_job_id
        job_id = job_id or uuid.uuid4().hex
        _ACTIVE_JOBS[video_id] = job_id

    app.logger.info("lecture_id=%s job_id=%s queued_for_executor", video_id, job_id)
    _EXECUTOR.submit(process_video, video_id, original_filename, stored_filename, job_id)
    return job_id


def start_cached_clone(target_video_id, source_video_id, job_id=None):
    with _ACTIVE_JOBS_LOCK:
        existing_job_id = _ACTIVE_JOBS.get(target_video_id)
        if existing_job_id:
            return existing_job_id
        job_id = job_id or uuid.uuid4().hex
        _ACTIVE_JOBS[target_video_id] = job_id

    _EXECUTOR.submit(wait_for_source_and_clone, source_video_id, target_video_id, job_id)
    return job_id


@app.context_processor
def inject_globals():
    return {
        "current_user": get_current_user(),
        "ai_ready": is_ai_ready(),
        "ai_config_message": ai_config_message(),
        "dependency_config_message": dependency_config_message(),
        "generation_mode": generation_mode_label(),
        "status_processed": STATUS_PROCESSED,
        "status_processing": STATUS_PROCESSING,
        "status_failed": STATUS_FAILED,
        "max_upload_mb": MAX_UPLOAD_MB,
    }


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
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if not all([name, email, password]):
            flash("All fields are required.", "error")
            return render_template("signup.html", form_data={"name": name, "email": email})

        db = get_db()
        if db.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone():
            flash("An account with this email already exists.", "error")
            return render_template("signup.html", form_data={"name": name, "email": email})

        db.execute(
            "INSERT INTO users (name, email, password_hash, created_at) VALUES (?, ?, ?, ?)",
            (name, email, generate_password_hash(password), utc_now()),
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


@app.route("/logout")
@login_required
def logout():
    session.clear()
    return redirect(url_for("index"))


@app.route("/dashboard")
@login_required
def dashboard():
    videos = get_db().execute(
        """
        SELECT v.*, r.output_filename, r.pdf_filename
        FROM videos v
        LEFT JOIN results r ON r.video_id = v.id
        WHERE v.user_id = ?
        ORDER BY v.uploaded_at DESC
        LIMIT 30
        """,
        (session["user_id"],),
    ).fetchall()
    processed_count = sum(1 for video in videos if video["status"] == STATUS_PROCESSED)
    processing_count = sum(1 for video in videos if video["status"] in {STATUS_QUEUED, STATUS_PROCESSING})
    failed_count = sum(1 for video in videos if video["status"] == STATUS_FAILED)
    return render_template(
        "dashboard.html",
        videos=videos,
        processed_count=processed_count,
        processing_count=processing_count,
        failed_count=failed_count,
    )


def upload_error(message):
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return jsonify({"ok": False, "message": message}), 400
    flash(message, "error")
    return redirect(url_for("dashboard"))


@app.route("/upload", methods=["POST"])
@login_required
def upload():
    try:
        # Validate file
        if "video" not in request.files:
            return jsonify({"ok": False, "message": "No video file selected"}), 400

        video_file = request.files["video"]
        if not video_file or video_file.filename == "":
            return jsonify({"ok": False, "message": "Please select an MP4 file"}), 400

        if not allowed_file(video_file.filename):
            return jsonify({"ok": False, "message": "Only MP4 videos are supported"}), 400

        # Check dependencies
        if dependency_config_message():
            return jsonify({"ok": False, "message": dependency_config_message()}), 400

        # Save file
        original_filename = secure_filename(video_file.filename) or f"lecture_{uuid.uuid4().hex[:8]}.mp4"
        if not original_filename.lower().endswith(".mp4"):
            original_filename = f"{original_filename}.mp4"

        stored_filename = f"{uuid.uuid4().hex}_{original_filename}"
        saved_path = UPLOAD_DIR / stored_filename
        video_file.save(saved_path)
        file_hash = hash_file(saved_path)

        # Create video record
        now = utc_now()
        job_id = uuid.uuid4().hex
        db = get_db()
        cursor = db.execute(
            """
            INSERT INTO videos
                (user_id, original_filename, stored_filename, file_hash, job_id, cache_source_id, status, processing_stage, progress_percent, error_message, uploaded_at, updated_at)
            VALUES (?, ?, ?, ?, ?, NULL, ?, ?, ?, NULL, ?, ?)
            """,
            (
                session["user_id"],
                original_filename,
                stored_filename,
                file_hash,
                job_id,
                STATUS_QUEUED,
                PROCESSING_STAGES["queued"],
                8,
                now,
                now,
            ),
        )
        lecture_id = cursor.lastrowid

        # Check cache
        cached_result = find_completed_cache(db, file_hash, exclude_video_id=lecture_id)
        active_source = None if cached_result else find_active_cache_source(db, file_hash, exclude_video_id=lecture_id)

        if cached_result:
            db.commit()
            clone_result_to_video(cached_result["id"], lecture_id)
        elif active_source:
            db.execute(
                "UPDATE videos SET status = ?, processing_stage = ?, progress_percent = ?, cache_source_id = ?, updated_at = ? WHERE id = ?",
                (STATUS_PROCESSING, PROCESSING_STAGES["clone"], 82, active_source["id"], utc_now(), lecture_id),
            )
            db.commit()
            start_cached_clone(lecture_id, active_source["id"], job_id)
        else:
            db.commit()
            start_processing(lecture_id, original_filename, stored_filename, job_id)

        redirect_url = url_for("processing", lecture_id=lecture_id)
        return jsonify({"ok": True, "redirect": redirect_url})

    except Exception as error:
        app.logger.exception("Upload error: %s", error)
        return jsonify({"ok": False, "message": "Upload failed. Please try again."}), 500


@app.route("/processing/<int:lecture_id>")
@login_required
def processing(lecture_id):
    video = get_user_video(lecture_id)
    if video is None:
        flash("Lecture not found.", "error")
        return redirect(url_for("dashboard"))
    if video["status"] == STATUS_PROCESSED:
        return redirect(url_for("result", lecture_id=lecture_id))
    return render_template("processing.html", lecture=video, processing_steps=PIPELINE_STEPS)


@app.route("/lecture/<int:lecture_id>/status")
@login_required
def lecture_status(lecture_id):
    video = get_user_video(lecture_id)
    if video is None:
        return jsonify({"ok": False, "message": "Lecture not found."}), 404
    response = jsonify(build_status_payload(video))
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return response


@app.route("/jobs/<job_id>/status")
@login_required
def job_status(job_id):
    video = get_user_video_by_job(job_id)
    if video is None:
        return jsonify({"ok": False, "message": "Job not found."}), 404
    response = jsonify(build_status_payload(video))
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return response


@app.route("/lecture/<int:lecture_id>/retry", methods=["POST"])
@login_required
def retry_lecture(lecture_id):
    video = get_user_video(lecture_id)
    if video is None:
        flash("Lecture not found.", "error")
        return redirect(url_for("dashboard"))
    if video["status"] in {STATUS_QUEUED, STATUS_PROCESSING}:
        return redirect(url_for("processing", lecture_id=lecture_id))
    if not is_ai_ready():
        flash(ai_config_message(), "error")
        return redirect(url_for("dashboard"))
    if dependency_config_message():
        flash(dependency_config_message(), "error")
        return redirect(url_for("dashboard"))

    job_id = uuid.uuid4().hex
    db = get_db()
    db.execute("DELETE FROM results WHERE video_id = ?", (lecture_id,))
    db.execute(
        """
        UPDATE videos
        SET status = ?, processing_stage = ?, error_message = NULL, job_id = ?, updated_at = ?
        WHERE id = ?
        """,
        (STATUS_QUEUED, PROCESSING_STAGES["queued"], job_id, utc_now(), lecture_id),
    )
    db.commit()
    start_processing(lecture_id, video["original_filename"], video["stored_filename"], job_id)
    return redirect(url_for("processing", lecture_id=lecture_id))


@app.route("/lecture/<int:lecture_id>/result")
@login_required
def result(lecture_id):
    video = get_user_video(lecture_id)
    if video is None:
        flash("Lecture not found.", "error")
        return redirect(url_for("dashboard"))
    if video["status"] != STATUS_PROCESSED:
        return redirect(url_for("processing", lecture_id=lecture_id))

    result_row = get_video_result(lecture_id)
    if result_row is None:
        flash("Lecture output is missing. Please retry processing.", "error")
        return redirect(url_for("dashboard"))

    transcript_text = result_row["transcript_text"] or ""
    transcript_missing = not bool(transcript_text)
    if transcript_missing:
        transcript_text = "Transcript unavailable. Retry processing to regenerate this lecture."

    return render_template(
        "result.html",
        lecture=video,
        transcript_text=transcript_text,
        transcript_missing=transcript_missing,
        summary_data=normalize_summary_for_view(result_row["summary_json"]),
        quiz_items=normalize_quiz_for_view(result_row["quiz_json"]),
        result_row=result_row,
    )


@app.route("/lecture/<int:lecture_id>/download")
@login_required
def download_pdf(lecture_id):
    video = get_user_video(lecture_id)
    result_row = get_video_result(lecture_id) if video is not None else None
    if video is None or result_row is None:
        flash("PDF output is not available yet.", "error")
        return redirect(url_for("dashboard"))

    pdf_path = OUTPUT_DIR / (result_row["pdf_filename"] or "")
    if not pdf_path.exists():
        flash("PDF output is missing. Retry processing to regenerate it.", "error")
        return redirect(url_for("dashboard"))

    download_name = f"{Path(video['original_filename']).stem}_learning_material.pdf"
    return send_file(pdf_path, as_attachment=True, download_name=download_name)


@app.route("/lecture/<int:lecture_id>/quiz/submit", methods=["POST"])
@login_required
def submit_quiz(lecture_id):
    video = get_user_video(lecture_id)
    if video is None:
        return jsonify({"ok": False, "message": "Lecture not found."}), 404

    data = request.get_json() or {}
    score = data.get("score", 0)
    total_questions = data.get("total_questions", 0)
    answers = data.get("answers", [])

    if total_questions == 0:
        return jsonify({"ok": False, "message": "Invalid quiz data."}), 400

    percentage = (score / total_questions * 100) if total_questions > 0 else 0
    now = utc_now()

    db = get_db()
    db.execute(
        """
        INSERT INTO quiz_attempts
            (video_id, user_id, score, total_questions, percentage, answers_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            lecture_id,
            session["user_id"],
            score,
            total_questions,
            percentage,
            json.dumps(answers, ensure_ascii=False),
            now,
        ),
    )
    db.commit()

    return jsonify({
        "ok": True,
        "message": "Quiz attempt saved successfully.",
        "score": score,
        "total_questions": total_questions,
        "percentage": percentage,
    })


@app.route("/lecture/<int:lecture_id>/quiz/scores")
@login_required
def get_quiz_scores(lecture_id):
    video = get_user_video(lecture_id)
    if video is None:
        return jsonify({"ok": False, "message": "Lecture not found."}), 404

    db = get_db()
    attempts = db.execute(
        """
        SELECT score, total_questions, percentage, created_at
        FROM quiz_attempts
        WHERE video_id = ? AND user_id = ?
        ORDER BY created_at DESC
        """,
        (lecture_id, session["user_id"]),
    ).fetchall()

    attempts_list = [
        {
            "score": attempt["score"],
            "total_questions": attempt["total_questions"],
            "percentage": round(attempt["percentage"], 2),
            "created_at": attempt["created_at"],
        }
        for attempt in attempts
    ]

    if not attempts_list:
        return jsonify({
            "ok": True,
            "attempts": [],
            "best_score": None,
            "average_percentage": None,
            "total_attempts": 0,
        })

    best_attempt = max(attempts_list, key=lambda x: x["percentage"])
    average_percentage = sum(a["percentage"] for a in attempts_list) / len(attempts_list)

    return jsonify({
        "ok": True,
        "attempts": attempts_list,
        "best_score": best_attempt,
        "average_percentage": round(average_percentage, 2),
        "total_attempts": len(attempts_list),
    })


@app.route("/lecture/<int:lecture_id>/report")
@login_required
def view_report_card(lecture_id):
    video = get_user_video(lecture_id)
    if video is None:
        flash("Lecture not found.", "error")
        return redirect(url_for("dashboard"))

    result_row = get_video_result(lecture_id)
    if result_row is None:
        flash("Lecture output is missing.", "error")
        return redirect(url_for("dashboard"))

    db = get_db()
    attempts = db.execute(
        """
        SELECT score, total_questions, percentage, created_at
        FROM quiz_attempts
        WHERE video_id = ? AND user_id = ?
        ORDER BY created_at DESC
        """,
        (lecture_id, session["user_id"]),
    ).fetchall()

    attempts_list = [
        {
            "score": attempt["score"],
            "total_questions": attempt["total_questions"],
            "percentage": round(attempt["percentage"], 2),
            "created_at": attempt["created_at"],
        }
        for attempt in attempts
    ]

    if not attempts_list:
        flash("No quiz attempts found. Take the quiz first.", "info")
        return redirect(url_for("result", lecture_id=lecture_id))

    best_attempt = max(attempts_list, key=lambda x: x["percentage"])
    average_percentage = sum(a["percentage"] for a in attempts_list) / len(attempts_list)
    total_attempts = len(attempts_list)

    transcript_text = result_row["transcript_text"] or ""
    summary_data = normalize_summary_for_view(result_row["summary_json"])
    quiz_items = normalize_quiz_for_view(result_row["quiz_json"])

    return render_template(
        "report_card.html",
        lecture=video,
        attempts=attempts_list,
        best_attempt=best_attempt,
        average_percentage=round(average_percentage, 2),
        total_attempts=total_attempts,
        summary_data=summary_data,
        quiz_items=quiz_items,
        transcript_text=transcript_text,
    )


@app.errorhandler(413)
def file_too_large(_error):
    return upload_error(f"File is too large. Maximum supported size is {MAX_UPLOAD_MB}MB.")
