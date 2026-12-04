"""Django storage backend for a private Vercel Blob store.

Used for receipts when the app runs on Vercel, where the function filesystem
isn't kept between requests. Files are never served by URL: the receipt view
checks WG membership and then reads the file through this storage.

Credentials come from the environment (BLOB_READ_WRITE_TOKEN, or the OIDC
token Vercel provides to connected projects); the SDK picks them up itself.
"""

from django.core.files.base import ContentFile
from django.core.files.storage import Storage
from django.utils.deconstruct import deconstructible
from vercel.blob import sync as blob

ACCESS = "private"


@deconstructible
class VercelBlobStorage(Storage):
    def _save(self, name, content):
        content.seek(0)
        data = content.read()
        result = blob.put_blob(
            name,
            data,
            access=ACCESS,
            content_type=getattr(content, "content_type", None),
            # Names already contain a random uuid (expenses.models.receipt_path);
            # never silently replace another file.
            allow_overwrite=False,
        )
        return result.pathname

    def _open(self, name, mode="rb"):
        if "w" in mode or "a" in mode:
            raise ValueError("VercelBlobStorage files are read-only once saved.")
        try:
            result = blob.get_blob(name, access=ACCESS)
        except blob.BlobNotFoundError as exc:
            raise FileNotFoundError(name) from exc
        return ContentFile(result.body, name=name)

    def exists(self, name):
        try:
            blob.head_blob(name)
        except blob.BlobNotFoundError:
            return False
        return True

    def delete(self, name):
        try:
            blob.delete_blob(name)
        except blob.BlobNotFoundError:
            pass

    def size(self, name):
        try:
            return blob.head_blob(name).size
        except blob.BlobNotFoundError as exc:
            raise FileNotFoundError(name) from exc

    def url(self, name):
        # Private files have no public URL; use the receipt view instead.
        raise NotImplementedError("Private blobs are served through the receipt view.")
