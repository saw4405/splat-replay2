"""Web APIルーター群。"""

from .assets import create_assets_router, create_file_serving_router
from .decoration import create_decoration_router
from .events import create_events_router
from .history import create_history_router
from .imported_videos import create_imported_videos_router
from .legal_documents import create_legal_documents_router
from .metadata import create_metadata_router
from .notifications import create_notifications_router
from .process import create_process_router
from .recording import create_recording_router
from .remote_access import create_remote_access_router
from .settings import create_settings_router
from .setup import create_setup_router

__all__ = [
    "create_assets_router",
    "create_decoration_router",
    "create_file_serving_router",
    "create_events_router",
    "create_history_router",
    "create_imported_videos_router",
    "create_legal_documents_router",
    "create_metadata_router",
    "create_notifications_router",
    "create_recording_router",
    "create_remote_access_router",
    "create_settings_router",
    "create_setup_router",
    "create_process_router",
]
