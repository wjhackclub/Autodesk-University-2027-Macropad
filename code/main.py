from flask import Flask, request, jsonify
import re
import requests

app = Flask(__name__)

OLLAMA_URL = "http://172.18.0.1:11434/api/generate"  # docker bridge gateway, reaches ollama on the host
MODEL_NAME = "qwen2.5-coder:0.5b"  # small enough to fit on the uno q

# the 0.5b model wraps answers in fences and adds prose, so every response
# goes through extract_code() before it reaches the editor.
PROMPTS = {
    "complete": "```python\n",
    "fix": (
        "Fix this Python line. Output only the corrected code in a code block.\n\n"
        "```python\n"
    ),
    "block": (
        "Write Python code for this task. Output only code in a code block.\n\n"
        "Task: "
    ),
}

PROSE_START = re.compile(
    r"^(Certainly|Sure|Here|The |This |You |Note|Explanation|Output|Hope|Above)", re.I
)
PROSE_END = re.compile(
    r"^(This |You can|Note|Explanation|The above|Hope|In this)", re.I
)


def ask_ollama(prompt, num_predict):
    # send the prompt to ollama and return the raw text
    payload = {
        "model": MODEL_NAME,
        "prompt": prompt,
        "stream": False,
        "options": {"temperature": 0.1, "num_predict": num_predict},
    }
    response = requests.post(OLLAMA_URL, json=payload, timeout=180)
    if response.status_code != 200:
        raise RuntimeError(f"Ollama error: {response.status_code}")
    return response.json().get("response", "")


REFUSAL = re.compile(
    r"(I'm sorry|I cannot|I can't assist|How can I assist|As an AI|"
    r"Certainly!|Sure!|Here's|Here is|The provided|The given|"
    r"In Python,|This code|Explanation|breakdown)",
    re.I,
)

CODE_HINT = re.compile(
    r"(^\s*(def |class |for |while |if |elif |else|try|except|finally|with |"
    r"return|import |from |print\(|#|@)|[=+\-*/%<>!]=?|\w+\()",
    re.M,
)


def looks_like_code(text):
    # reject refusals, greetings and prose. better to return nothing than
    # paste a sentence into the file.
    if REFUSAL.search(text):
        return False
    if not CODE_HINT.search(text):
        return False
    # Prose sentences end in a period and contain several words.
    for line in text.split("\n"):
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.endswith(".") and len(stripped.split()) > 6:
            return False
    return True


def extract_code(raw, original):
    # pull the code out of whatever the model wrapped it in
    text = raw.strip()

    # grab the contents of a ``` block if there is one
    fenced = re.search(r"```[a-zA-Z0-9_+-]*\s*\n(.*?)```", text, re.S)
    if fenced:
        text = fenced.group(1)
    else:
        unterminated = re.search(r"```[a-zA-Z0-9_+-]*\s*\n(.*)$", text, re.S)
        if unterminated:
            text = unterminated.group(1)

    # drop leading prose lines like "Certainly!"
    lines = text.split("\n")
    while lines:
        stripped = lines[0].strip()
        if not stripped:
            lines.pop(0)
            continue
        if PROSE_START.match(stripped):
            lines.pop(0)
            continue
        break
    text = "\n".join(lines)

    # drop the original line if the model repeated it
    original_stripped = original.strip()
    if original_stripped:
        lines = text.split("\n")
        if lines and lines[0].strip() == original_stripped:
            lines.pop(0)
            text = "\n".join(lines)

    # drop trailing explanation lines
    lines = text.split("\n")
    while lines:
        stripped = lines[-1].strip()
        if not stripped:
            lines.pop()
            continue
        if PROSE_END.match(stripped):
            lines.pop()
            continue
        break
    text = "\n".join(lines)

    text = text.strip("\n").rstrip()

    # A bare fence or a lone backtick run is not code.
    if re.fullmatch(r"[`\s]*", text):
        return ""

    if not looks_like_code(text):
        return ""

    return text


@app.route("/process", methods=["POST"])
def process():
    # main endpoint, used by listner.py
    data = request.json or {}
    text = (data.get("text") or "").strip()
    mode = data.get("mode", "complete")

    if not text:
        return jsonify({"completion": ""})

    print(f"[process] mode={mode} text={text!r}")

    prompt = PROMPTS.get(mode, PROMPTS["complete"]) + text
    num_predict = 250 if mode == "block" else 120

    # The 0.5B model is nondeterministic: the same input sometimes yields
    # code and sometimes a refusal. Retry a few times before giving up.
    try:
        for attempt in range(3):
            raw = ask_ollama(prompt, num_predict)
            completion = extract_code(raw, text)
            print(f"[process] attempt={attempt} raw={raw!r} -> {completion!r}")
            if completion:
                return jsonify({"completion": completion})
        return jsonify({"completion": ""})
    except Exception as exc:
        print(f"[process] failed: {exc}")
        return jsonify({"completion": ""})


@app.route("/complete", methods=["POST"])
def complete_code():
    # simpler single-shot endpoint
    data = request.json or {}
    line = (data.get("line") or "").strip()
    if not line:
        return jsonify({"completion": ""})
    try:
        raw = ask_ollama(PROMPTS["complete"] + line, 120)
        return jsonify({"completion": extract_code(raw, line)})
    except Exception as exc:
        print(f"[complete] failed: {exc}")
        return jsonify({"completion": ""})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, threaded=True)
