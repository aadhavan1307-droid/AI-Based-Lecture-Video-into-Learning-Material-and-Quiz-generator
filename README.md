AI Lecture Learning System
==========================

A Flask web application that converts lecture videos into learnable materials.
Users can sign up, log in, upload an MP4 lecture, and receive:

- a cleaned transcript
- a bullet summary
- a paragraph summary
- important terms and definitions
- an MCQ quiz
- a downloadable PDF

Tech Stack
----------

- Python
- Flask
- SQLite
- FFmpeg
- Whisper
- HTML, CSS, JavaScript
- Gemini API when configured, with local fallback summary and quiz generation

Pages
-----

- `/` index page
- `/login` login page
- `/signup` signup page
- `/dashboard` dashboard page
- `/processing/<lecture_id>` live processing tracker
- `/lecture/<lecture_id>/result` transcript, summary, and quiz output

How It Works
------------

1. A user creates an account or logs in.
2. The dashboard accepts an MP4 lecture upload.
3. FFmpeg extracts audio from the video.
4. Whisper converts the audio to transcript text.
5. The transcript is cleaned into readable paragraphs.
6. The app generates:
   - bullet summary
   - paragraph summary
   - important terms
   - quiz questions
7. Outputs are stored in SQLite and exported as PDF.

Processing Modes
----------------

- `Whisper + Gemini`: Whisper handles transcription and Gemini improves transcript cleanup, summary generation, and quiz generation.
- `Whisper + Local Fallback`: If Gemini is not configured, the app still works by generating summaries and quiz questions locally from the transcript.
- `Demo Mode`: If `LECTUREAI_DEMO_MODE=1`, the app skips the heavy processing stack and creates sample output for UI/demo purposes.

Project Structure
-----------------

```text
/backend
  ai_service.py
  pdf_builder.py
  production_app.py
/templates
  base.html
  index.html
  login.html
  signup.html
  dashboard.html
  processing.html
  result.html
/static
  /js/app.js
/uploads
/audio
/outputs
app.py
app.db
requirements.txt
```

Setup
-----

1. Create and activate a virtual environment.

2. Install the dependencies.

```powershell
pip install -r requirements.txt
```

3. Install FFmpeg and make sure `ffmpeg` is available on `PATH`, or set
   `FFMPEG_BINARY` in `.env`.

4. Copy `.env.example` to `.env` and update values as needed.

5. Start the app.

```powershell
python app.py
```

6. Open [http://127.0.0.1:5000](http://127.0.0.1:5000).

Environment Variables
---------------------

```text
GEMINI_API_KEY=
GEMINI_MODEL=gemini-1.5-flash
WHISPER_MODEL=base
FFMPEG_BINARY=
FLASK_SECRET_KEY=replace_with_a_random_secret
PORT=5000
MAX_UPLOAD_MB=500
FLASK_DEBUG=0
LECTUREAI_DEMO_MODE=0
LECTUREAI_WORKERS=2
REQUEST_TIMEOUT_SECONDS=120
RETRY_ATTEMPTS=3
```

Database Design
---------------

`users`
- `id`
- `name`
- `email`
- `password_hash`
- `created_at`

`videos`
- `id`
- `user_id`
- `original_filename`
- `stored_filename`
- `file_hash`
- `job_id`
- `cache_source_id`
- `status`
- `processing_stage`
- `error_message`
- `uploaded_at`
- `updated_at`

`results`
- `id`
- `video_id`
- `transcript_text`
- `summary_json`
- `quiz_json`
- `output_filename`
- `pdf_filename`
- `created_at`
- `updated_at`
