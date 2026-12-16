
import os
import json
from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()


class LLMClient:

    def __init__(self):
        api_key = os.getenv("TAMUS_AI_CHAT_API_KEY")
        endpoint = os.getenv("TAMUS_AI_CHAT_API_ENDPOINT")
        self.model = os.getenv("TAMUS_AI_CHAT_MODEL")

        if not api_key:
            raise ValueError("TAMUS_AI_CHAT_API_KEY is missing")

        if not endpoint:
            raise ValueError("TAMUS_AI_CHAT_API_ENDPOINT is missing")

        if not self.model:
            raise ValueError("TAMUS_AI_CHAT_MODEL is missing")

        self.client = OpenAI(
            api_key=api_key,
            base_url=f"{endpoint.rstrip('/')}/api",
            timeout=120.0,
            max_retries=0
        )

    def extract_content(self, response):
        """
        Extract text from either:
        1. Standard OpenAI-compatible response
        2. SSE streaming response returned as a string
        """

        # Standard OpenAI response object
        if not isinstance(response, str):
            return response.choices[0].message.content

        # Handle a regular JSON response represented as a string
        try:
            data = json.loads(response)

            if "choices" in data:
                return data["choices"][0]["message"]["content"]

        except json.JSONDecodeError:
            pass

        # Handle Server-Sent Events (SSE)
        content_parts = []

        for line in response.splitlines():

            line = line.strip()

            if not line.startswith("data:"):
                continue

            data = line[len("data:"):].strip()

            if data == "[DONE]":
                break

            try:
                chunk = json.loads(data)

                choices = chunk.get("choices", [])

                if not choices:
                    continue

                delta = choices[0].get("delta", {})
                content = delta.get("content")

                if content:
                    content_parts.append(content)

            except json.JSONDecodeError:
                continue

        if content_parts:
            return "".join(content_parts)

        raise RuntimeError(
            "Could not extract content from TAMU API response:\n"
            + response[:2000]
        )

    def generate_text(self, system_prompt, user_prompt):

        response = self.client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt}
            ],
            stream=False
        )

        return self.extract_content(response)

    def generate_structured(
        self,
        system_prompt,
        user_prompt,
        output_schema
    ):

        schema = output_schema.model_json_schema()

        structured_prompt = f"""
{user_prompt}

Return ONLY valid JSON matching this schema:

{json.dumps(schema, indent=2)}

Do not include markdown code fences or additional text.
"""

        response = self.client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": structured_prompt}
            ],
            stream=False
        )

        content = self.extract_content(response)

        try:
            return output_schema.model_validate_json(content)

        except Exception as error:
            raise RuntimeError(
                f"Could not parse structured response: {error}\n"
                f"Raw response:\n{content}"
            ) from error
