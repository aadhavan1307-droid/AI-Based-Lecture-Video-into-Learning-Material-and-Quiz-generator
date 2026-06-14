# Quick Start Guide - Production System

## Installation (5 minutes)

### 1. Install Dependencies
```bash
pip install -r requirements.txt
```

### 2. Install FFmpeg (Required)

**Windows** (using Chocolatey):
```bash
choco install ffmpeg
```

**Windows** (Manual):
- Download: https://ffmpeg.org/download.html
- Extract to `C:\ffmpeg`
- Add to PATH or set `FFMPEG_BINARY` in .env

**macOS**:
```bash
brew install ffmpeg
```

**Linux** (Ubuntu/Debian):
```bash
sudo apt-get update
sudo apt-get install ffmpeg
```

Verify installation:
```bash
ffmpeg -version
ffprobe -version
```

---

## Configuration (.env Setup)

### Minimal Configuration
```bash
GEMINI_API_KEY=your_api_key_here
FLASK_SECRET_KEY=generate-random-string-here
PORT=5000
```

### Performance Configuration (Recommended)
```bash
# AI Settings
GEMINI_API_KEY=your_api_key_here
GEMINI_MODEL=gemini-1.5-flash

# Audio Processing
AUDIO_CHUNK_WORKERS=4          # 4 = Good balance
AUDIO_CHUNK_SECONDS=45         # 30-120 sec chunks

# Retry Logic
RETRY_ATTEMPTS=3               # 3 attempts for API calls
REQUEST_TIMEOUT_SECONDS=120    # 2 min timeout

# Backend
LECTUREAI_WORKERS=2            # 2-4 background workers
LECTUREAI_POLL_SECONDS=2       # Client poll interval
LECTUREAI_DEMO_MODE=false      # Set true to test without AI

# File Limits
MAX_UPLOAD_MB=500              # Max upload size
WHISPER_MODEL=base             # base (fastest) to large (best)
```

---

## Running the System

### Start the Application
```bash
python app.py
```

Expected output:
```
* Running on http://127.0.0.1:5000
* Press CTRL+C to quit
```

### Access the Dashboard
1. Open browser: `http://localhost:5000`
2. Sign up for account
3. Log in
4. Upload MP4 video

---

## Testing the System

### Quick Test (Demo Mode - No API needed)

Set in .env:
```bash
LECTUREAI_DEMO_MODE=true
```

Then:
1. Upload any MP4 file
2. Should complete in <30 seconds with demo data

### Full Test (Real API - Requires GEMINI_API_KEY)

1. Set real API key in .env
2. Upload 5-10 minute MP4 lecture
3. Monitor processing:
   - Should show status updates every 2 seconds
   - Transcription: 1-3 minutes
   - AI processing: 1-2 minutes
   - Total: 3-5 minutes for 10-min video

### Monitor Logs
```bash
# Real-time log watching
tail -f logs/lectureai.log

# Search for errors
grep ERROR logs/lectureai.log

# Count by stage
grep "STEP" logs/lectureai.log | tail -20
```

---

## Performance Verification

### Check Transcription Speed

1. Upload 10-minute video
2. Watch processing page
3. Expected transcription time: **2-3 minutes**
4. If longer, check:
   - CPU usage (should be 80-100%)
   - `AUDIO_CHUNK_WORKERS` setting
   - System disk space

### Verify Parallel Processing

Expected step times:
```
[1] Extract audio: 10-20 sec
[2] Transcribe: 120-180 sec (depends on video length)
[3] Clean transcript: 15-30 sec
[4] Summary + Quiz: 40-60 sec (parallel)
[5] Save outputs: 5-10 sec
---
Total: 200-300 sec for 10-min video
```

---

## Architecture Overview

### Processing Pipeline

```
User Upload
    ↓
/upload endpoint
    ↓
Background Worker (ThreadPoolExecutor)
    ↓
Processor.run_async()
    ├─ [1] Extract Audio (FFmpeg)
    ├─ [2] Transcribe Audio (AudioChunkProcessor with 4 workers)
    ├─ [3] Clean Transcript (Gemini AI with retry)
    ├─ [4] Generate Summary & Quiz (Parallel with retry)
    └─ [5] Save Outputs (PDF + JSON)
    ↓
Status polling (/lecture/<id>/status)
    ↓
Redirect to results page
```

### Key Components

- **AudioChunkProcessor**: Splits audio into 45-sec chunks, transcribes in parallel
- **RobustExecutor**: Handles retries, timeouts, error recovery
- **CircuitBreaker**: Prevents cascading API failures
- **LectureAIService**: Calls Gemini AI with modern google.genai SDK

---

## Troubleshooting

### Problem: "FFmpeg not found"

Solution:
```bash
# Windows - Add to PATH
set FFMPEG_BINARY=C:\ffmpeg\bin\ffmpeg.exe

# Or in .env
FFMPEG_BINARY=C:\ffmpeg\bin\ffmpeg.exe
```

### Problem: "Rate limit exceeded"

Solutions:
- Reduce `AUDIO_CHUNK_WORKERS` to 2
- Increase `REQUEST_TIMEOUT_SECONDS` to 180
- Wait 5 minutes and retry
- Check Gemini API quota: https://aistudio.google.com/

### Problem: Transcription taking >10 minutes

Check:
1. CPU usage (bottom of screen)
   - If <50%: Not utilizing all cores
   - Solution: Increase `AUDIO_CHUNK_WORKERS`

2. Disk I/O
   - Solution: Move `uploads/` to SSD if possible

3. Whisper model too large
   - Current: `base` (optimal for speed)
   - Don't change to `small` or `medium`

### Problem: "Database locked" errors

Solution:
```bash
# Delete and recreate database
rm app.db
python -c "from backend.production_app import init_db; init_db()"
python app.py
```

### Problem: JavaScript errors on dashboard

Check:
1. Browser console (F12 → Console tab)
2. Clear cache: Ctrl+Shift+Delete
3. Restart Flask server
4. Check that `uploadErrorText` element exists in dashboard.html

---

## Performance Tuning

### For Faster Transcription
```bash
AUDIO_CHUNK_WORKERS=6          # Increase workers (max 8)
AUDIO_CHUNK_SECONDS=30         # Smaller chunks (faster per chunk, more overhead)
WHISPER_MODEL=tiny             # Smaller model (less accurate but faster)
```

### For Better Accuracy
```bash
AUDIO_CHUNK_WORKERS=2          # Fewer workers (more resources per)
WHISPER_MODEL=small            # Larger model (slower but more accurate)
```

### For Maximum Reliability
```bash
RETRY_ATTEMPTS=5               # More retries
REQUEST_TIMEOUT_SECONDS=180    # Longer timeout
LECTUREAI_WORKERS=4            # More background workers
```

---

## API Endpoints (For Developers)

### Upload Endpoint
```
POST /upload
Content-Type: multipart/form-data

Form Data:
  video: <binary MP4 file>

Response:
{
  "ok": true,
  "redirect": "/processing/123",
  "message": "Processing started"
}
```

### Status Endpoint
```
GET /lecture/<id>/status

Response:
{
  "ok": true,
  "status": "Processing",
  "stage": "Transcribing audio",
  "progress": 36,
  "error_message": null
}
```

### Quiz Submit Endpoint
```
POST /lecture/<id>/quiz/submit
Content-Type: application/json

Body:
{
  "score": 4,
  "total_questions": 5,
  "answers": ["A", "B", "C", "D", "A"]
}

Response:
{
  "ok": true,
  "score": 4,
  "total_questions": 5,
  "percentage": 80.0
}
```

---

## Database Schema

### tables
- `users`: User accounts
- `videos`: Uploaded lecture videos with status
- `results`: Generated transcripts, summaries, quizzes
- `quiz_attempts`: Student quiz scores and answers

### Key Queries
```sql
-- Get processing jobs
SELECT id, original_filename, status, processing_stage 
FROM videos 
WHERE user_id = ? 
ORDER BY uploaded_at DESC;

-- Get quiz attempts
SELECT score, percentage, created_at 
FROM quiz_attempts 
WHERE video_id = ? 
ORDER BY created_at DESC;
```

---

## Monitoring & Logs

### Log Files
- `logs/lectureai.log`: Main application log
- Contains: timestamps, status, errors, performance metrics

### Log Levels
```
INFO:    Normal operation ("Extracted audio", "Completed")
WARNING: Issues needing attention ("Retry transcription")
ERROR:   Failures ("Upload failed", "API error")
```

### Useful Log Commands
```bash
# Last 50 lines
tail -50 logs/lectureai.log

# Real-time streaming
tail -f logs/lectureai.log

# Search for video
grep "lecture_id=123" logs/lectureai.log

# Find errors
grep "ERROR" logs/lectureai.log | tail -20

# Count by status
grep "status=" logs/lectureai.log | grep -o "status=[^ ]*" | sort | uniq -c
```

---

## System Requirements

### Minimum
- Python 3.9+
- 4GB RAM
- 10GB disk space
- CPU: Dual-core
- OS: Windows, macOS, Linux

### Recommended
- Python 3.10+
- 8GB RAM
- 50GB disk space
- CPU: Quad-core or better
- OS: Linux (best performance)

---

## Next Steps

1. ✅ Install dependencies and FFmpeg
2. ✅ Create .env with API key
3. ✅ Run `python app.py`
4. ✅ Upload test video
5. ✅ Monitor logs
6. ✅ Check performance metrics
7. ✅ Read PRODUCTION_REBUILD.md for details

---

## Support

For issues:
1. Check logs: `logs/lectureai.log`
2. Read troubleshooting section above
3. Check requirements.txt versions
4. Verify FFmpeg installation
5. Test with demo mode first

---

**Version**: 2.0 (Production)
**Last Updated**: May 1, 2026
