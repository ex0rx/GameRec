from qdrant_client import AsyncQdrantClient

from gamerec.core.config import settings


def get_qdrant_client(*, timeout: int = 10) -> AsyncQdrantClient:
    if settings.qdrant_url:
        assert settings.qdrant_api_key is not None
        return AsyncQdrantClient(
            url=settings.qdrant_url,
            api_key=settings.qdrant_api_key.get_secret_value(),
            cloud_inference=settings.query_embedding_provider == "qdrant",
            timeout=timeout,
        )
    return AsyncQdrantClient(
        host=settings.qdrant_host,
        port=settings.qdrant_port,
    )
