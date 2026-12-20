"""Size limit of the uploaded files (``IMPORT_MAX_SIZE_MB``).

FastAPI reads the whole form, files included, before it runs the dependencies
and the route: a check in the route comes too late to protect the server.
``LimitedUploadRoute`` counts the bytes while they arrive and stops reading as
soon as the limit is passed. Use it on every router that receives a file::

    router = APIRouter(prefix="/imports", route_class=LimitedUploadRoute)
"""

from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import HTTPException, Request, Response, UploadFile, status
from fastapi.routing import APIRoute
from starlette.types import Message

from app.config import IMPORT_MAX_SIZE_MB

MAX_FILE_BYTES = IMPORT_MAX_SIZE_MB * 1024 * 1024

# Room for the rest of the form: boundaries, part headers, other fields
FORM_OVERHEAD_BYTES = 64 * 1024


def file_too_large(max_size_mb: float = IMPORT_MAX_SIZE_MB) -> HTTPException:
    """Build the 413 answered for a file over the limit (``max_size_mb``)."""
    return HTTPException(
        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
        detail={
            "code": "file_too_large",
            "message": f"The file is larger than {max_size_mb:g} MB",
            "max_size_mb": max_size_mb,
        },
    )


def check_file_size(file: UploadFile) -> None:
    """Refuse a file over the limit, to the byte.

    Raises:
        HTTPException: 413 ``file_too_large``.

    """
    if (file.size or 0) > MAX_FILE_BYTES:
        raise file_too_large()


class LimitedUploadRoute(APIRoute):
    """Route that stops reading a request larger than the limit (413)."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        """Wrap the route so that the body is counted while it is read."""
        handler = super().get_route_handler()

        async def limited(request: Request) -> Response:
            limit = MAX_FILE_BYTES + FORM_OVERHEAD_BYTES
            declared = request.headers.get("content-length", "")
            if declared.isdecimal() and int(declared) > limit:
                raise file_too_large()
            received = 0

            # The declared length may be missing (chunked request)
            async def counted() -> Message:
                nonlocal received
                message = await request.receive()
                received += len(message.get("body", b""))
                if received > limit:
                    raise file_too_large()
                return message

            return await handler(Request(request.scope, counted))

        return limited
