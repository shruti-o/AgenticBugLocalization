import requests
import os
import json

# Set your API key and endpoint here or use environment variables
API_KEY = os.getenv("TAMUS_AI_CHAT_API_KEY", "sk-450d7fca88f646388cea52084487844f")
ENDPOINT = os.getenv("TAMUS_AI_CHAT_API_ENDPOINT", "https://chat-api.tamu.ai")

headers = {
    "Authorization": f"Bearer {API_KEY}"
}

# 1. Get available models
print("Fetching model list...")
models_url = f"{ENDPOINT}/api/models"
models_response = requests.get(models_url, headers=headers)
print("Models:\n", json.dumps(models_response.json(), indent=2))

# 2. Test chat completion
print("\nTesting chat completion...")
chat_url = f"{ENDPOINT}/api/chat/completions"
chat_payload = {
    "model": "protected.gemini-2.5-flash-lite",
    "stream": False,
    "messages": [
        {"role": "user", "content": "Why is the sky blue?"}
    ]
}
chat_headers = {
    **headers,
    "Content-Type": "application/json"
}
chat_response = requests.post(chat_url, headers=chat_headers, json=chat_payload)
print("Chat Response:\n", json.dumps(chat_response.json(), indent=2))
