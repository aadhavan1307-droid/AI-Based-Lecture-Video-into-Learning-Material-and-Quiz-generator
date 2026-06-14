"""
Optimized audio processing helpers for faster Whisper transcription.
"""

import asyncio
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import whisper


class AudioChunkProcessor:
    def __init__(self, model_name="tiny", max_workers=1, chunk_duration=30, ffmpeg_binary=None, ffprobe_binary=None):
        self.model_name = model_name
        self.max_workers = max_workers
        self.chunk_duration = chunk_duration
        self.ffmpeg_binary = ffmpeg_binary or shutil.which("ffmpeg") or "ffmpeg"
        self.ffprobe_binary = ffprobe_binary or shutil.which("ffprobe") or "ffprobe"
        self.model = None
        self.executor = ThreadPoolExecutor(max_workers=self.max_workers)

    def load_model(self):
        if self.model is None:
            print("Loading Whisper model:", self.model_name)
            self.model = whisper.load_model(self.model_name)
        return self.model

    def _get_audio_duration(self, audio_path):
        try:
            result = subprocess.run(
                [
                    self.ffprobe_binary,
                    "-v", "error",
                    "-show_entries", "format=duration",
                    "-of", "default=noprint_wrappers=1:nokey=1",
                    str(audio_path),
                ],
                capture_output=True,
                text=True,
                timeout=20,
            )
            return float(result.stdout.strip())
        except Exception:
            return 0

    def _split_audio(self, audio_path, output_dir):
        print("Splitting audio...")
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)

        duration = self._get_audio_duration(audio_path)
        if duration <= self.chunk_duration:
            return [(0, duration, str(audio_path))]

        chunks = []
        chunk_count = 0

        while True:
            start_time = chunk_count * self.chunk_duration
            if start_time >= duration:
                break

            output_path = output_dir / f"chunk_{chunk_count}.wav"
            cmd = [
                self.ffmpeg_binary,
                "-y",
                "-nostdin",
                "-loglevel", "error",
                "-i", str(audio_path),
                "-ss", str(start_time),
                "-t", str(self.chunk_duration),
                "-acodec", "pcm_s16le",
                "-ar", "16000",
                "-ac", "1",
                str(output_path),
            ]

            print(f"Creating chunk {chunk_count}")

            subprocess.run(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=60,
            )

            if output_path.exists():
                chunks.append((start_time, start_time + self.chunk_duration, str(output_path)))
                chunk_count += 1
            else:
                raise RuntimeError("FFmpeg failed to create chunk")

        print(f"Total chunks: {len(chunks)}")
        return chunks

    def _transcribe_chunk(self, chunk_path):
        print(f"Transcribing: {chunk_path}")
        model = self.load_model()
        result = model.transcribe(chunk_path, fp16=False)
        return result.get("text", "").strip()

    async def transcribe_audio_async(self, audio_path, output_dir=None, progress_callback=None):
        audio_path = Path(audio_path)

        if output_dir is None:
            output_dir = audio_path.parent / "chunks"

        chunks = await asyncio.to_thread(self._split_audio, audio_path, output_dir)

        transcripts = []
        loop = asyncio.get_event_loop()
        total_chunks = len(chunks)

        for index, (_start, _end, chunk_path) in enumerate(chunks, start=1):
            text = await loop.run_in_executor(self.executor, self._transcribe_chunk, chunk_path)
            transcripts.append(text)
            if progress_callback is not None:
                progress_callback(index, total_chunks)

        for _, _, chunk_path in chunks:
            try:
                Path(chunk_path).unlink()
            except Exception:
                pass

        try:
            Path(output_dir).rmdir()
        except Exception:
            pass

        final_text = " ".join(transcripts).strip()
        print("Transcription completed")
        return final_text


def transcribe_audio(audio_path):
    processor = AudioChunkProcessor()
    return asyncio.run(processor.transcribe_audio_async(audio_path))
