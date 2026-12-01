from dataclasses import dataclass
from os import environ


@dataclass(frozen=True)
class Settings:
    firecrawl_api_key: str | None
    gcp_project: str | None
    vertex_location: str
    gemini_model: str
    embedding_model: str
    google_application_credentials: str | None

    @classmethod
    def from_env(cls):
        firecrawl_api_key = environ.get("QT_FIRECRAWL_API_KEY", "").strip()
        gcp_project = environ.get("QT_GCP_PROJECT", "").strip()
        credentials = environ.get("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
        return cls(
            firecrawl_api_key=firecrawl_api_key or None,
            gcp_project=gcp_project or None,
            vertex_location=environ.get("QT_VERTEX_LOCATION", "").strip() or "asia-southeast1",
            gemini_model=environ.get("QT_GEMINI_MODEL", "").strip() or "gemini-2.5-flash",
            embedding_model=environ.get("QT_EMBEDDING_MODEL", "").strip() or "text-multilingual-embedding-002",
            google_application_credentials=credentials or None,
        )
