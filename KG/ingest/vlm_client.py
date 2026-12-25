import os
import base64
import json
import pathlib
import requests

MODEL = os.environ.get('VLM_MODEL', 'claude-opus-4.1')
ENDPOINT = os.environ.get('VLM_BASE_URL', 'https://chat-api.tamu.ai')
API_KEY = os.environ.get('VLM_API_KEY')
MEDIA = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}

def list_models():
    url = f"{ENDPOINT}/api/models"
    headers = {"Authorization": f"Bearer {API_KEY}"}
    r = requests.get(url, headers=headers)
    return [m["id"] for m in r.json()]

def ask(prompt, image_path=None, max_tokens=4000):
    headers = {
        "Authorization": f"Bearer {API_KEY}",
        "Content-Type": "application/json"
    }
    content = []
    if image_path:
        p = pathlib.Path(image_path)
        ext = p.suffix.lower()
        if ext not in MEDIA:
            raise ValueError(f"Unsupported image format: {ext}")
        b64 = base64.b64encode(p.read_bytes()).decode()
        content.append({
            "type": "image_url",
            "image_url": {"url": f"data:{MEDIA[ext]};base64,{b64}"}
        })
    content.append({"type": "text", "text": prompt})

    data = {
        "model": MODEL,
        "messages": [{"role": "user", "content": content}],
        "max_tokens": max_tokens,
        "stream": False
    }
    r = requests.post(f"{ENDPOINT}/api/chat/completions", headers=headers, data=json.dumps(data))
    try:
        resp = r.json()
    except Exception:
        raise RuntimeError(f"HTTP {r.status_code}, not JSON: {r.text[:600]}")
    try:
        # TAMU's API might return a different structure
        return resp["choices"][0]["message"]["content"]
    except Exception:
        raise RuntimeError(f"HTTP {r.status_code}, unexpected reply: {str(resp)[:600]}")

if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        print("Usage: python script.py [--list-models|image_file]")
        exit(1)
    if sys.argv[1] == "--list-models":
        print("\n".join(list_models()))
    else:
        print(f"model: {MODEL}")
        result = ask(
            "List only the state names written in the circles of this diagram. "
            "Do not guess; say UNCLEAR if you cannot read one.",
            sys.argv[1]
        )
        print(result)
