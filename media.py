"""Photo / video uploads for chat - validation and saving. Standalone (no Flask).

Files are checked by their real content (magic bytes), not just the file name, and are saved
under a random name. Change the size limits here or with MAX_IMAGE_MB / MAX_VIDEO_MB in .env.
"""
import os
import secrets

MAX_IMAGE_MB = int(os.environ.get("MAX_IMAGE_MB", "10"))
MAX_VIDEO_MB = int(os.environ.get("MAX_VIDEO_MB", "40"))
MAX_REQUEST_BYTES = (max(MAX_IMAGE_MB, MAX_VIDEO_MB) + 5) * 1024 * 1024

MIME = {"png": "image/png", "jpg": "image/jpeg", "gif": "image/gif", "webp": "image/webp",
        "mp4": "video/mp4", "mov": "video/quicktime", "webm": "video/webm"}


def sniff(head):
    """Return (kind, ext) from the first bytes of a file, or None if it isn't a supported photo/video."""
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image", "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image", "jpg"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "image", "gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image", "webp"
    if head[4:8] == b"ftyp":
        return "video", ("mov" if head[8:12] == b"qt  " else "mp4")
    if head[:4] == b"\x1a\x45\xdf\xa3":
        return "video", "webm"
    return None


def save_chat_media(file_storage, dest_dir):
    """Validate and store an uploaded photo/video. Returns (filename, 'image'|'video'). Raises ValueError."""
    head = file_storage.stream.read(32)
    file_storage.stream.seek(0)
    found = sniff(head)
    if not found:
        raise ValueError("That file type isn't supported. Send a photo (JPG, PNG, WEBP, GIF) or a video (MP4, MOV, WEBM).")
    kind, ext = found
    os.makedirs(dest_dir, exist_ok=True)
    name = f"{secrets.token_hex(12)}.{ext}"
    path = os.path.join(dest_dir, name)
    file_storage.save(path)
    limit = (MAX_IMAGE_MB if kind == "image" else MAX_VIDEO_MB) * 1024 * 1024
    if os.path.getsize(path) > limit:
        os.remove(path)
        raise ValueError(f"That {kind} is too large (max {MAX_IMAGE_MB if kind == 'image' else MAX_VIDEO_MB} MB).")
    return name, kind
