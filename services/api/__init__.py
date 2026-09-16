"""Optional Flask host. Run from the repository root with flask --app services.api."""
from .app import create_app

__all__ = ["create_app"]
