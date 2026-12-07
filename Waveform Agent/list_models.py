from llm.client import LLMClient

client = LLMClient()

print("Endpoint:", client.client.base_url)

try:
    models = client.client.models.list()

    print("\nAvailable models:\n")

    for model in models.data:
        print(model.id)

except Exception as exc:
    print("Error:", str(exc))
    print("Details:", getattr(exc, "body", None))