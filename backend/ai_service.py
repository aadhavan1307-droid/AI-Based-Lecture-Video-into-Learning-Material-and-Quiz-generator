import asyncio
import json
import logging
import os
import re
from collections import Counter
from pathlib import Path

from dotenv import load_dotenv

logger = logging.getLogger(__name__)

ROOT_DIR = Path(__file__).resolve().parent.parent
env_path = ROOT_DIR / ".env"
logger.info(f"[ai_service] Loading .env from: {env_path}")
logger.info(f"[ai_service] .env exists: {env_path.exists()}")
load_dotenv(env_path)

try:
    from google import genai

    GENAI_AVAILABLE = True
except ImportError:
    GENAI_AVAILABLE = False
    genai = None

logger.info(f"[ai_service] GENAI_AVAILABLE: {GENAI_AVAILABLE}")


class AIGenerationError(Exception):
    """Custom exception for AI generation errors."""


def has_remote_generation():
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    result = GENAI_AVAILABLE and bool(api_key)
    logger.warning(f"[ai_service] has_remote_generation: API_KEY={repr(api_key)}, GENAI_AVAILABLE={GENAI_AVAILABLE}, result={result}")
    return result


STOP_WORDS = {
    "a",
    "about",
    "above",
    "after",
    "again",
    "against",
    "all",
    "also",
    "am",
    "an",
    "and",
    "any",
    "are",
    "as",
    "at",
    "be",
    "because",
    "been",
    "before",
    "being",
    "below",
    "between",
    "both",
    "but",
    "by",
    "can",
    "could",
    "did",
    "do",
    "does",
    "doing",
    "down",
    "during",
    "each",
    "few",
    "for",
    "from",
    "further",
    "had",
    "has",
    "have",
    "having",
    "he",
    "her",
    "here",
    "hers",
    "herself",
    "him",
    "himself",
    "his",
    "how",
    "i",
    "if",
    "in",
    "into",
    "introduction",
    "is",
    "it",
    "its",
    "itself",
    "just",
    "let",
    "me",
    "more",
    "most",
    "my",
    "myself",
    "no",
    "nor",
    "not",
    "now",
    "of",
    "off",
    "on",
    "once",
    "only",
    "or",
    "other",
    "our",
    "ours",
    "ourselves",
    "out",
    "overview",
    "over",
    "own",
    "same",
    "she",
    "should",
    "so",
    "some",
    "such",
    "than",
    "that",
    "the",
    "their",
    "theirs",
    "them",
    "themselves",
    "then",
    "there",
    "these",
    "they",
    "this",
    "those",
    "through",
    "to",
    "too",
    "topic",
    "under",
    "until",
    "up",
    "very",
    "was",
    "we",
    "were",
    "what",
    "when",
    "where",
    "which",
    "while",
    "who",
    "whom",
    "why",
    "with",
    "would",
    "you",
    "your",
    "yours",
    "yourself",
    "yourselves",
}

SHORT_ACRONYMS = {"ai", "ml", "nlp", "cnn", "rnn", "llm", "api"}
GENERIC_TERM_WORDS = {"branch", "content", "example", "examples", "information", "lecture", "subject", "system", "topic"}
VERBISH_WORDS = {
    "allows",
    "build",
    "builds",
    "called",
    "creates",
    "describes",
    "explains",
    "helps",
    "improve",
    "improves",
    "learn",
    "means",
    "measure",
    "measures",
    "perform",
    "performs",
    "predict",
    "predicts",
    "represent",
    "represents",
    "shows",
    "used",
    "uses",
    "using",
    "works",
}


def normalize_space(text):
    return re.sub(r"\s+", " ", str(text or "")).strip()


def remove_filler_phrases(text):
    fillers = [
        "welcome to my channel",
        "hello guys",
        "hi guys",
        "like and subscribe",
        "thanks for watching",
        "don't forget to subscribe",
        "see you in the next video",
        "let's get started",
        "okay guys",
        "in this video",
        "today we are going to",
    ]
    result = text
    for phrase in fillers:
        result = re.sub(phrase, "", result, flags=re.IGNORECASE)
    return result


def keep_english_only(text):
    return re.sub(r"[^\x00-\x7F]+", " ", text)


def safe_json_parse(text):
    try:
        payload = normalize_space(text)
        if not payload:
            return None
        payload = re.sub(r"^```(?:json)?\s*", "", payload, flags=re.IGNORECASE)
        payload = re.sub(r"\s*```$", "", payload)
        return json.loads(payload)
    except Exception as error:
        print("JSON parse error:", error)
        return None


def split_sentences(text):
    normalized = normalize_space(text)
    if not normalized:
        return []

    parts = re.split(r"(?<=[.!?])\s+|\n+", normalized)
    sentences = []
    seen = set()
    for part in parts:
        sentence = normalize_space(part)
        if not sentence:
            continue
        lowered = sentence.lower()
        if lowered in seen:
            continue
        seen.add(lowered)
        sentences.append(sentence)
    return sentences


def trim_text(text, limit=220):
    value = normalize_space(text)
    if len(value) <= limit:
        return value
    shortened = value[: limit - 3].rsplit(" ", 1)[0].strip()
    return f"{shortened or value[: limit - 3]}..."


def source_to_text(source):
    if isinstance(source, dict):
        parts = []
        for key in ("key_points", "explanation", "important_terms", "important_definitions"):
            value = source.get(key)
            if isinstance(value, list):
                for item in value:
                    if isinstance(item, dict):
                        parts.append(" ".join(str(piece) for piece in item.values()))
                    else:
                        parts.append(str(item))
            elif value:
                parts.append(str(value))
        return normalize_space(" ".join(parts))
    if isinstance(source, list):
        return normalize_space(" ".join(str(item) for item in source))
    return normalize_space(source)


def extract_term_candidates(text, lecture_title="", limit=8):
    transcript_text = source_to_text(text)
    tokens = re.findall(r"\b[a-zA-Z][a-zA-Z0-9+-]*\b", transcript_text)
    word_counts = Counter()
    phrase_counts = Counter()
    display = {}

    title_tokens = [
        token.lower()
        for token in re.findall(r"\b[a-zA-Z][a-zA-Z0-9+-]*\b", normalize_space(lecture_title))
        if token
    ]
    filtered_tokens = []

    for token in tokens:
        lowered = token.lower()
        if lowered in STOP_WORDS:
            continue
        if len(lowered) < 4 and lowered not in SHORT_ACRONYMS:
            continue
        filtered_tokens.append(lowered)
        word_counts[lowered] += 2 if lowered in title_tokens else 1
        display.setdefault(lowered, token)

    for sentence in split_sentences(transcript_text):
        sentence_tokens = [
            token.lower()
            for token in re.findall(r"\b[a-zA-Z][a-zA-Z0-9+-]*\b", sentence)
            if token.lower() not in STOP_WORDS and (len(token) >= 4 or token.lower() in SHORT_ACRONYMS)
        ]
        for first, second in zip(sentence_tokens, sentence_tokens[1:]):
            if first == second:
                continue
            if first in VERBISH_WORDS or second in VERBISH_WORDS:
                continue
            if first in GENERIC_TERM_WORDS or second in GENERIC_TERM_WORDS:
                continue
            if second in SHORT_ACRONYMS:
                continue
            phrase_counts[f"{first} {second}"] += 1

    ranked_sources = []
    for phrase, count in phrase_counts.most_common(limit * 3):
        ranked_sources.append((phrase, count + 2))
    for term, count in word_counts.most_common(limit * 4):
        ranked_sources.append((term, count))

    ranked_terms = []
    selected_normalized = []
    for term, _count in ranked_sources:
        if " " in term:
            formatted = " ".join(
                word.upper() if word in SHORT_ACRONYMS else display.get(word, word).title()
                for word in term.split()
            )
        elif term in SHORT_ACRONYMS:
            formatted = term.upper()
        else:
            formatted = display[term].title()

        normalized = formatted.lower()
        if normalized in selected_normalized:
            continue
        if any(normalized in existing or existing in normalized for existing in selected_normalized):
            continue

        ranked_terms.append(formatted)
        selected_normalized.append(normalized)
        if len(ranked_terms) >= limit:
            break

    if len(ranked_terms) < limit:
        for term in title_tokens:
            if term in STOP_WORDS:
                continue
            if len(term) < 4 and term not in SHORT_ACRONYMS:
                continue
            formatted = term.upper() if term in SHORT_ACRONYMS else term.title()
            normalized = formatted.lower()
            if normalized in selected_normalized:
                continue
            ranked_terms.append(formatted)
            selected_normalized.append(normalized)
            if len(ranked_terms) >= limit:
                break

    return ranked_terms


def find_supporting_sentence(term, sentences):
    lowered_words = term.lower().split()
    for sentence in sentences:
        sentence_lower = sentence.lower()
        if all(word in sentence_lower for word in lowered_words):
            return sentence
    return ""


def build_local_summary(text, lecture_title):
    transcript_text = source_to_text(text)
    sentences = split_sentences(transcript_text)
    meaningful_sentences = [sentence for sentence in sentences if len(sentence.split()) >= 6] or sentences

    key_points = [trim_text(sentence, 180) for sentence in meaningful_sentences[:5]]
    explanation_sentences = meaningful_sentences[:5]
    explanation = [" ".join(explanation_sentences)] if explanation_sentences else [
        f"{lecture_title or 'This lecture'} discusses the main concepts found in the transcript."
    ]

    important_terms = []
    for term in extract_term_candidates(transcript_text, lecture_title, limit=5):
        supporting_sentence = find_supporting_sentence(term, sentences)
        definition = supporting_sentence or f"{term} is an important concept discussed in this lecture."
        important_terms.append({"term": term, "definition": trim_text(definition, 180)})

    if not key_points and explanation:
        key_points = [trim_text(explanation[0], 180)]

    return {
        "key_points": key_points,
        "explanation": explanation,
        "important_terms": important_terms,
    }


def clean_string_list(values):
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, list):
        return []

    items = []
    seen = set()
    for value in values:
        cleaned = normalize_space(value)
        if not cleaned:
            continue
        lowered = cleaned.lower()
        if lowered in seen:
            continue
        seen.add(lowered)
        items.append(trim_text(cleaned, 220))
    return items


def clean_term_items(values):
    if not isinstance(values, list):
        return []

    items = []
    seen = set()
    for value in values:
        if not isinstance(value, dict):
            continue
        term = normalize_space(value.get("term", ""))
        definition = normalize_space(value.get("definition", ""))
        if not term or not definition:
            continue
        lowered = term.lower()
        if lowered in seen:
            continue
        seen.add(lowered)
        items.append({"term": trim_text(term, 80), "definition": trim_text(definition, 180)})
    return items


def merge_summary_with_fallback(ai_data, fallback_summary):
    if not isinstance(ai_data, dict):
        return fallback_summary

    key_points = clean_string_list(ai_data.get("key_points"))
    explanation = clean_string_list(ai_data.get("explanation"))
    important_terms = clean_term_items(ai_data.get("important_terms"))

    return {
        "key_points": key_points or fallback_summary["key_points"],
        "explanation": explanation or fallback_summary["explanation"],
        "important_terms": important_terms or fallback_summary["important_terms"],
    }


def build_local_quiz(source, lecture_title):
    transcript_text = source_to_text(source)
    sentences = split_sentences(transcript_text)
    fallback_summary = build_local_summary(transcript_text, lecture_title)
    terms = [item["term"] for item in fallback_summary["important_terms"]]
    option_pool = terms + [
        term for term in extract_term_candidates(transcript_text, lecture_title, limit=8)
        if term not in terms
    ]
    generic_options = ["Data", "Model", "System", "Training", "Output", "Algorithm"]

    questions = []
    for index, term in enumerate(terms[:5]):
        supporting_sentence = find_supporting_sentence(term, sentences)
        if supporting_sentence:
            masked_sentence = re.sub(re.escape(term), "____", supporting_sentence, count=1, flags=re.IGNORECASE)
            question_text = f"Which term best completes this lecture statement: {trim_text(masked_sentence, 160)}"
        else:
            question_text = f"Which topic is explicitly discussed in the lecture about {lecture_title or 'this subject'}?"

        distractors = []
        for candidate in option_pool + generic_options:
            if candidate.lower() == term.lower():
                continue
            if candidate in distractors:
                continue
            distractors.append(candidate)
            if len(distractors) == 3:
                break

        while len(distractors) < 3:
            filler = generic_options[len(distractors) % len(generic_options)]
            if filler.lower() != term.lower() and filler not in distractors:
                distractors.append(filler)

        option_texts = [term] + distractors[:3]
        rotation = index % 4
        option_texts = option_texts[rotation:] + option_texts[:rotation]
        answer_id = "ABCD"[option_texts.index(term)]

        questions.append(
            {
                "question": question_text,
                "options": [
                    {"id": "A", "text": option_texts[0]},
                    {"id": "B", "text": option_texts[1]},
                    {"id": "C", "text": option_texts[2]},
                    {"id": "D", "text": option_texts[3]},
                ],
                "answer": answer_id,
            }
        )

    if not questions:
        key_points = fallback_summary["key_points"][:5]
        for index, key_point in enumerate(key_points):
            correct_text = trim_text(key_point, 80)
            distractors = []
            for candidate in generic_options:
                if candidate not in distractors and candidate.lower() not in correct_text.lower():
                    distractors.append(candidate)
                if len(distractors) == 3:
                    break

            option_texts = [correct_text] + distractors
            answer_id = "ABCD"[index % 4]
            option_texts.insert(index % 4, option_texts.pop(0))

            questions.append(
                {
                    "question": f"Which statement best matches the lecture content about {lecture_title or 'this topic'}?",
                    "options": [
                        {"id": "A", "text": option_texts[0]},
                        {"id": "B", "text": option_texts[1]},
                        {"id": "C", "text": option_texts[2]},
                        {"id": "D", "text": option_texts[3]},
                    ],
                    "answer": answer_id,
                }
            )

    return questions[:5]


def normalize_quiz_items(values, fallback_quiz):
    if not isinstance(values, list):
        return fallback_quiz

    normalized_items = []
    for raw_item in values:
        if not isinstance(raw_item, dict):
            continue

        question = normalize_space(raw_item.get("question", ""))
        raw_options = raw_item.get("options")
        answer = normalize_space(raw_item.get("answer", "")).upper()[:1]

        if not question or not isinstance(raw_options, list) or len(raw_options) < 4:
            continue

        options = []
        for index, raw_option in enumerate(raw_options[:4]):
            option_id = "ABCD"[index]
            if isinstance(raw_option, dict):
                option_text = normalize_space(raw_option.get("text", ""))
                option_id = normalize_space(raw_option.get("id", option_id)).upper()[:1] or option_id
            else:
                option_text = normalize_space(raw_option)

            if not option_text:
                options = []
                break

            if option_id not in {"A", "B", "C", "D"}:
                option_id = "ABCD"[index]
            options.append({"id": option_id, "text": trim_text(option_text, 120)})

        if len(options) != 4:
            continue

        if answer not in {"A", "B", "C", "D"}:
            matched_answer = None
            for option in options:
                if normalize_space(raw_item.get("answer", "")).lower() == option["text"].lower():
                    matched_answer = option["id"]
                    break
            answer = matched_answer or "A"

        normalized_items.append({"question": trim_text(question, 180), "options": options, "answer": answer})

    return normalized_items or fallback_quiz


CLEAN_TRANSCRIPT_PROMPT = (
    "You are an expert teacher.\n\n"
    "Convert the transcript into structured STUDY NOTES in ENGLISH ONLY.\n\n"
    "Rules:\n"
    "- Translate non-English to English\n"
    "- Remove greetings and YouTube phrases\n"
    "- Remove repeated and useless content\n"
    "- Fix grammar and clarity\n"
    "- Convert into structured paragraphs\n"
    "- Highlight important concepts\n"
    "- Make it suitable for exam preparation\n\n"
    "Return clean academic notes."
)

SUMMARY_PROMPT = (
    "You are a professional educator creating study notes from a lecture transcript.\n"
    "Always produce a useful summary, even if the transcript is noisy, incomplete, or repetitive.\n\n"
    "Requirements:\n"
    "- Write exactly 5 concise and meaningful key points.\n"
    "- Write 1 to 3 explanation paragraphs in simple academic English.\n"
    "- Write 3 to 5 important terms with short definitions based on the lecture.\n"
    "- Never return empty arrays, blank text, or placeholder content.\n"
    "- If the transcript is unclear, infer the best possible summary from the available content.\n\n"
    "Return a JSON object with this exact structure:\n"
    "{\n"
    '  "key_points": ["..."],\n'
    '  "explanation": ["..."],\n'
    '  "important_terms": [{"term":"...", "definition":"..."}]\n'
    "}"
)

QUIZ_PROMPT = (
    "Create 5 useful multiple-choice questions from the lecture content.\n"
    "The questions should test core concepts, definitions, and understanding of the main topic.\n\n"
    "Requirements:\n"
    "- Create exactly 5 questions.\n"
    "- Each question must have 4 answer options.\n"
    "- Only one option is correct.\n"
    "- Keep the wording clear and student-friendly.\n"
    "- Never return an empty list or incomplete items.\n"
    "- If the transcript is noisy, still create the best possible questions from the main ideas.\n\n"
    "Return a JSON array with this exact structure:\n"
    '[{"question":"...", "options":["...","...","...","..."], "answer":"A"}]'
)


class LectureAIService:
    def __init__(self):
        self.api_key = os.getenv("GEMINI_API_KEY", "").strip()
        self.model_name = "gemini-1.5-flash"

        if GENAI_AVAILABLE and self.api_key:
            self.client = genai.Client(api_key=self.api_key)
        else:
            self.client = None

    async def clean_transcript(self, transcript, lecture_title):
        normalized = re.sub(r"\s+", " ", transcript).strip()
        normalized = remove_filler_phrases(normalized)
        normalized = keep_english_only(normalized)

        if not self.client:
            return normalized

        prompt = f"{CLEAN_TRANSCRIPT_PROMPT}\n\nLecture title: {lecture_title}\n\nTranscript:\n{normalized[:8000]}"

        try:
            response = await asyncio.to_thread(
                self.client.models.generate_content,
                model=self.model_name,
                contents=prompt,
            )
            return normalize_space(response.text)
        except Exception as error:
            print("Clean transcript error:", error)
            return normalized

    async def generate_summary(self, text, lecture_title):
        fallback_summary = build_local_summary(text, lecture_title)
        if not self.client:
            return fallback_summary

        transcript_text = source_to_text(text)[:8000]
        prompt = f"{SUMMARY_PROMPT}\n\nLecture title: {lecture_title}\n\nTranscript:\n{transcript_text}"

        try:
            response = await asyncio.to_thread(
                self.client.models.generate_content,
                model=self.model_name,
                contents=prompt,
            )

            data = safe_json_parse(response.text)
            return merge_summary_with_fallback(data, fallback_summary)

        except Exception as error:
            print("Summary error:", error)
            return fallback_summary

    async def generate_quiz(self, summary_data, lecture_title):
        fallback_quiz = build_local_quiz(summary_data, lecture_title)
        if not self.client:
            return fallback_quiz

        source_text = source_to_text(summary_data)[:8000]
        prompt = f"{QUIZ_PROMPT}\n\nLecture title: {lecture_title}\n\nLecture content:\n{source_text}"

        try:
            response = await asyncio.to_thread(
                self.client.models.generate_content,
                model=self.model_name,
                contents=prompt,
            )

            data = safe_json_parse(response.text)
            return normalize_quiz_items(data, fallback_quiz)

        except Exception as error:
            print("Quiz error:", error)
            return fallback_quiz


async def process_lecture(transcript, lecture_title):
    ai = LectureAIService()

    cleaned = await ai.clean_transcript(transcript, lecture_title)
    summary = await ai.generate_summary(cleaned, lecture_title)
    quiz = await ai.generate_quiz(summary, lecture_title)

    return {
        "cleaned_text": cleaned,
        "summary": summary,
        "quiz": quiz,
    }
