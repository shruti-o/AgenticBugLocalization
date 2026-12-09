

import os
import json
import time

from pathlib import Path
from dotenv import load_dotenv
from openai import OpenAI


class LLMClient:
    """Shared LLM client using the TAMU AI API."""

    def __init__(self, model=None):

        project_root = Path(__file__).resolve().parents[1]
        load_dotenv(dotenv_path=project_root / ".env")

        api_key = os.getenv("TAMU_API_KEY")
        base_url = os.getenv("TAMU_BASE_URL")
        self.model = model or os.getenv("TAMU_MODEL")

        if not api_key:
            raise ValueError("Missing TAMU_API_KEY")

        if not base_url:
            raise ValueError("Missing TAMU_BASE_URL")

        if not self.model:
            raise ValueError("Missing TAMU_MODEL")

        self.client = OpenAI(
            api_key=api_key,
            base_url=base_url,
            max_retries=0,
            timeout=600.0
        )

    @staticmethod
    def _parse_sse_response(response):
        """Reconstruct a completion from SSE chunks."""

        text_parts = []
        usage = {}
        delta_field_names = set()
        chunk_field_names = set()
        model = None
        response_id = None
        stop_reason = None
        done_received = False

        for line in response.splitlines():

            line = line.strip()

            if not line.startswith("data:"):
                continue

            payload = line[5:].strip()

            if payload == "[DONE]":
                done_received = True
                continue

            chunk = json.loads(payload)
            chunk_field_names.update(chunk.keys())

            if chunk.get("error"):
                raise RuntimeError(
                    "Gateway returned an error during generation."
                )

            if chunk.get("usage"):
                usage = chunk["usage"]

            for choice in chunk.get("choices", []):

                if choice.get("index", 0) != 0:
                    continue

                delta = choice.get("delta") or {}

                delta_field_names.update(delta.keys())

                content = delta.get("content")
                if content:
                    text_parts.append(content)

                    if model is None:
                        model = chunk.get("model")

                    if response_id is None:
                        response_id = chunk.get("id")

                finish_reason = choice.get("finish_reason")

                if finish_reason:
                    # Preserve truncation or other non-stop reasons.
                    if stop_reason in (None, "stop"):
                        stop_reason = finish_reason

        text = "".join(text_parts)

        if not done_received or stop_reason is None:
            raise ValueError("Incomplete SSE response.")

        if not text.strip():
            raise ValueError("Gateway returned no response text.")

        return {
            "model": model,
            "response_id": response_id,
            "text": text,
            "stop_reason": stop_reason,

            "usage": {
                "input_tokens": usage.get("prompt_tokens"),
                "output_tokens": usage.get("completion_tokens"),
                "total_tokens": usage.get("total_tokens")
            },

            "raw_usage": usage,

            "sse_diagnostics": {
                "chunk_fields": sorted(chunk_field_names),
                "delta_fields": sorted(delta_field_names),
                "content_chunks": len(text_parts),
                "visible_characters": len(text)
            }
        }

    def generate(
        self,
        system_prompt,
        user_prompt,
        max_tokens=4096,
        temperature=None
    ):
        """Generate a response and record API metrics."""

        parameters = {
            "model": self.model,
            "messages": [
                {
                    "role": "system",
                    "content": system_prompt
                },
                {
                    "role": "user",
                    "content": user_prompt
                }
            ],
            "max_tokens": max_tokens,
            "stream": False
        }

        if temperature is not None:
            parameters["temperature"] = temperature

        start = time.perf_counter()

        response = self.client.chat.completions.create(
            **parameters
        )

        elapsed = time.perf_counter() - start

        # TAMU SSE response
        if isinstance(response, str):

            result = self._parse_sse_response(response)

        # Standard OpenAI-compatible response
        else:

            choice = response.choices[0]
            usage = response.usage

            result = {
                "model": response.model,
                "response_id": response.id,
                "text": choice.message.content or "",
                "stop_reason": choice.finish_reason,
                "usage": {
                    "input_tokens": (
                        usage.prompt_tokens if usage else None
                    ),
                    "output_tokens": (
                        usage.completion_tokens if usage else None
                    ),
                    "total_tokens": (
                        usage.total_tokens if usage else None
                    )
                }
            }

        if not isinstance(response, str):

            result["raw_usage"] = (
                response.usage.model_dump(mode="json")
                if response.usage is not None
                else {}
            )

        result["requested_model"] = self.model
        result["latency_seconds"] = round(elapsed, 3)

        return result

    def generate_json(
        self,
        system_prompt,
        evidence,
        max_tokens=4096,
        temperature=None
    ):
        """Generate and decode a structured JSON response."""

        result = self.generate(
            system_prompt=system_prompt,
            user_prompt=json.dumps(
                evidence,
                separators=(",", ":"),
                ensure_ascii=False
            ),
            max_tokens=max_tokens,
            temperature=temperature
        )
        print("\nLLM generation diagnostics:")

        print(json.dumps({
            "requested_model": result.get("requested_model"),
            "returned_model": result.get("model"),
            "stop_reason": result.get("stop_reason"),
            "usage": result.get("usage"),
            "raw_usage": result.get("raw_usage"),
            "sse_diagnostics": result.get("sse_diagnostics"),
            "latency_seconds": result.get("latency_seconds"),
            "response_characters": len(result.get("text", ""))
        }, indent=2))

        if result["stop_reason"] != "stop":

            debug_dir = Path(__file__).resolve().parents[1] / "outputs"
            debug_dir.mkdir(parents=True, exist_ok=True)

            debug_path = debug_dir / "llm_incomplete_response.json"

            with debug_path.open("w", encoding="utf-8") as f:
                json.dump(result, f, indent=2, ensure_ascii=False)

            print("Incomplete response saved to:", debug_path)

            raise ValueError(
                "Generation did not finish normally: "
                + str(result["stop_reason"])
            )

        text = result["text"].strip()

        if text.startswith("```json") and text.endswith("```"):
            text = text[7:-3].strip()

        elif text.startswith("```") and text.endswith("```"):
            text = text[3:-3].strip()

        try:
            result["parsed_response"] = json.loads(text)

        except json.JSONDecodeError as exc:
            raise ValueError(
                "LLM did not return valid JSON."
            ) from exc

        return result
