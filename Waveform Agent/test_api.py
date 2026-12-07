from llm.client import LLMClient

client = LLMClient()

print("Model:", client.model)
print("Endpoint:", client.client.base_url)

try:
    response = client.generate_text(
        "You are a helpful assistant.",
        "Respond with exactly: Hello"
    )

    print("Response:", response)

except Exception as exc:
    print("Error type:", type(exc).__name__)
    print("Error details:", repr(exc))
    print("API response body:", getattr(exc, "body", None))