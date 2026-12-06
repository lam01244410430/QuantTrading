from collections.abc import Sequence
from typing import Protocol

from .settings import Settings

EMBEDDING_DIMENSIONS = 768
EMBEDDING_BATCH_SIZE = 16


class VertexClient(Protocol):
    def embed(self, texts: Sequence[str], task_type: str) -> list[list[float]]:
        ...

    def generate(self, system: str, prompt: str) -> str:
        ...

    def generate_json(self, system: str, prompt: str) -> str:
        ...


class GoogleVertexClient:
    def __init__(self, project: str, location: str, embedding_model: str, gemini_model: str):
        from google import genai

        self.client = genai.Client(vertexai=True, project=project, location=location)
        self.embedding_model = embedding_model
        self.gemini_model = gemini_model

    def embed(self, texts: Sequence[str], task_type: str) -> list[list[float]]:
        from google.genai.types import EmbedContentConfig

        values = []
        for offset in range(0, len(texts), EMBEDDING_BATCH_SIZE):
            response = self.client.models.embed_content(
                model=self.embedding_model,
                contents=list(texts[offset:offset + EMBEDDING_BATCH_SIZE]),
                config=EmbedContentConfig(
                    task_type=task_type,
                    output_dimensionality=EMBEDDING_DIMENSIONS,
                ),
            )
            values.extend([list(item.values) for item in response.embeddings or []])
        return values

    def generate(self, system: str, prompt: str) -> str:
        return self._generate(system, prompt)

    def generate_json(self, system: str, prompt: str) -> str:
        return self._generate(system, prompt, mime_type="application/json")

    def _generate(self, system: str, prompt: str, mime_type: str | None = None) -> str:
        from google.genai.types import GenerateContentConfig

        response = self.client.models.generate_content(
            model=self.gemini_model,
            contents=prompt,
            config=GenerateContentConfig(system_instruction=system, response_mime_type=mime_type),
        )
        if not response.text:
            raise RuntimeError("Vertex returned no text")
        return response.text


def get_vertex() -> VertexClient | None:
    settings = Settings.from_env()
    if not settings.gcp_project:
        return None
    return GoogleVertexClient(
        settings.gcp_project,
        settings.vertex_location,
        settings.embedding_model,
        settings.gemini_model,
    )
