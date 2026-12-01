"""AI chat web app: Flask backend that streams replies from the Google Gemini API."""
import json
import os

from dotenv import load_dotenv
from flask import Flask, Response, jsonify, render_template, request, stream_with_context
from google import genai
from google.genai import errors, types

load_dotenv()

app = Flask(__name__)
client = genai.Client()  # reads GEMINI_API_KEY from the environment

MODEL = os.getenv("MODEL", "gemini-3.5-flash-lite")
SYSTEM_PROMPT = os.getenv(
    "SYSTEM_PROMPT",
    "You are a helpful, concise assistant. Use Markdown only when it helps.",
)
MAX_MESSAGES = 20        # keep the last N messages to limit token use
MAX_CHARS = 4000         # per-message input limit
MAX_OUTPUT_TOKENS = 4096 # Gemini's internal "thinking" also counts toward this


def clean_messages(raw):
    """Validate and trim the chat history sent by the browser."""
    if not isinstance(raw, list) or not raw:
        return None
    messages = []
    for m in raw[-MAX_MESSAGES:]:
        if not isinstance(m, dict):
            return None
        role, content = m.get("role"), str(m.get("content", "")).strip()
        if role not in ("user", "assistant") or not content:
            return None
        messages.append({"role": role, "content": content[:MAX_CHARS]})
    # The conversation must start with a user turn.
    while messages and messages[0]["role"] != "user":
        messages.pop(0)
    return messages or None


def to_gemini(messages):
    """Convert browser messages to Gemini's format (it calls the assistant "model")."""
    return [
        types.Content(
            role="model" if m["role"] == "assistant" else "user",
            parts=[types.Part(text=m["content"])],
        )
        for m in messages
    ]


def error_message(e):
    if e.code in (401, 403) or "API key" in str(e.message):
        return "Invalid API key. Check GEMINI_API_KEY in your .env file."
    if e.code == 429:
        return "Free-tier limit reached. Wait a minute and retry."
    if e.code == 503:
        return "The model is busy right now. Try again shortly."
    return f"API error: {e.message}"


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/health")
def health():
    return jsonify(status="ok", model=MODEL)


@app.post("/api/chat")
def chat():
    data = request.get_json(silent=True) or {}
    messages = clean_messages(data.get("messages"))
    if not messages:
        return jsonify(error="Send a non-empty list of messages."), 400

    def generate():
        try:
            last = None
            for chunk in client.models.generate_content_stream(
                model=MODEL,
                contents=to_gemini(messages),
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM_PROMPT,
                    max_output_tokens=MAX_OUTPUT_TOKENS,
                ),
            ):
                last = chunk
                if chunk.text:
                    yield f"data: {json.dumps({'text': chunk.text})}\n\n"
            if last and last.candidates and last.candidates[0].finish_reason == types.FinishReason.MAX_TOKENS:
                yield f"data: {json.dumps({'truncated': True})}\n\n"
            yield "data: [DONE]\n\n"
        except errors.APIError as e:
            yield f"data: {json.dumps({'error': error_message(e)})}\n\n"

    return Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


if __name__ == "__main__":
    app.run(debug=os.getenv("FLASK_DEBUG") == "1")
