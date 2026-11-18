"""Document model around a PyMuPDF document.

* Small/medium files are read into RAM so the file on disk is never locked.
* Every edit goes through ``PdfDocument.edit()``, which snapshots the document first.
  Snapshots give reliable undo/redo (PyMuPDF's own journal does not cover all operations)
  and automatic rollback when an edit raises.
* Snapshots beyond a RAM budget are spilled to temp files.
"""
from __future__ import annotations

import itertools
import os
import shutil
import tempfile
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import pymupdf as fitz

MEMORY_OPEN_LIMIT = 256 * 1024 * 1024
UNDO_RAM_BUDGET = 768 * 1024 * 1024
UNDO_MAX_DEPTH = 40

_FILETYPES = {
    "jpe": "jpg", "jfif": "jpg", "jpeg": "jpg", "tif": "tiff", "oxps": "xps", "htm": "html",
}

Listener = Callable[[str, "list[int] | None"], None]
_state_ids = itertools.count(1)


class DocumentError(Exception):
    pass


class PasswordRequired(DocumentError):
    def __init__(self, path: str, wrong: bool = False):
        super().__init__(("Wrong password for " if wrong else "Password required for ") + os.path.basename(path))
        self.path = path
        self.wrong = wrong


def _undo_dir() -> Path:
    d = Path(tempfile.gettempdir()) / "folio-undo" / str(os.getpid())
    d.mkdir(parents=True, exist_ok=True)
    return d


@dataclass
class Snapshot:
    label: str
    state_id: int
    data: bytes | None
    file: str | None = None
    size: int = 0

    def load(self) -> bytes:
        if self.data is not None:
            return self.data
        return Path(self.file).read_bytes()

    def spill(self) -> None:
        if self.data is None:
            return
        f = _undo_dir() / f"{uuid.uuid4().hex}.pdf"
        f.write_bytes(self.data)
        self.file, self.data = str(f), None

    def discard(self) -> None:
        self.data = None
        if self.file:
            try:
                os.remove(self.file)
            except OSError:
                pass
            self.file = None


class History:
    def __init__(self, ram_budget: int = UNDO_RAM_BUDGET, max_depth: int = UNDO_MAX_DEPTH):
        self.undo: list[Snapshot] = []
        self.redo: list[Snapshot] = []
        self.ram_budget = ram_budget
        self.max_depth = max_depth

    def push(self, snap: Snapshot, clear_redo: bool = True) -> None:
        self.undo.append(snap)
        if clear_redo:
            for s in self.redo:
                s.discard()
            self.redo.clear()
        self._enforce()

    def _enforce(self) -> None:
        while len(self.undo) > self.max_depth:
            self.undo.pop(0).discard()
        in_ram = [s for s in self.undo + self.redo if s.data is not None]
        total = sum(s.size for s in in_ram)
        for s in in_ram:  # oldest first
            if total <= self.ram_budget:
                break
            total -= s.size
            s.spill()

    def clear(self) -> None:
        for s in self.undo + self.redo:
            s.discard()
        self.undo.clear()
        self.redo.clear()


class PdfDocument:
    """A document open in Folio (any MuPDF-supported format; converted to PDF on first edit)."""

    def __init__(self, doc: fitz.Document, path: str | None = None, password: str | None = None,
                 file_backed: bool = False, display_name: str | None = None):
        self.doc = doc
        self.path = os.path.abspath(path) if path else None
        self.password = password
        self.file_backed = file_backed
        self.display_name = display_name or (os.path.basename(path) if path else "Untitled.pdf")
        self.history = History()
        self.state_id = next(_state_ids)
        self.saved_state_id = self.state_id if path and doc.is_pdf else -1
        self.converted_from = None if doc.is_pdf else (Path(path).suffix.lstrip(".").upper() if path else "?")
        self.security: dict | None = None  # pending encryption settings applied on save
        self.owner_password: str | None = None  # permissions password, once the user unlocked it
        self._listeners: list[Listener] = []

    # ------------------------------------------------------------------ open
    @classmethod
    def open(cls, path: str, password: str | None = None) -> "PdfDocument":
        path = os.path.abspath(path)
        if not os.path.isfile(path):
            raise DocumentError(f"File not found: {path}")
        ext = Path(path).suffix.lower().lstrip(".")
        filetype = _FILETYPES.get(ext, ext or "pdf")
        try:
            if os.path.getsize(path) <= MEMORY_OPEN_LIMIT:
                doc = fitz.open(stream=Path(path).read_bytes(), filetype=filetype)
                file_backed = False
            else:
                doc = fitz.open(path, filetype=filetype)
                file_backed = True
        except Exception as e:  # MuPDF raises plain RuntimeError/FileDataError
            raise DocumentError(f"Cannot open {os.path.basename(path)}: {e}") from e
        if doc.needs_pass:
            if password is None:
                doc.close()
                raise PasswordRequired(path)
            if not doc.authenticate(password):
                doc.close()
                raise PasswordRequired(path, wrong=True)
        if doc.page_count == 0 and not doc.is_pdf:
            doc.close()
            raise DocumentError(f"{os.path.basename(path)} contains no pages")
        return cls(doc, path, password, file_backed)

    @classmethod
    def from_bytes(cls, data: bytes, display_name: str = "Untitled.pdf", filetype: str = "pdf") -> "PdfDocument":
        return cls(fitz.open(stream=data, filetype=filetype), None, None, False, display_name)

    @classmethod
    def new_blank(cls, pages: int = 1, width: float = 595.0, height: float = 842.0) -> "PdfDocument":
        doc = fitz.open()
        for _ in range(max(1, pages)):
            doc.new_page(width=width, height=height)
        return cls(doc, None, None, False, "Untitled.pdf")

    # ------------------------------------------------------------ listeners
    def add_listener(self, fn: Listener) -> None:
        if fn not in self._listeners:
            self._listeners.append(fn)

    def remove_listener(self, fn: Listener) -> None:
        if fn in self._listeners:
            self._listeners.remove(fn)

    def _notify(self, kind: str, pages: list[int] | None = None) -> None:
        for fn in list(self._listeners):
            fn(kind, pages)

    # ----------------------------------------------------------- properties
    @property
    def page_count(self) -> int:
        # widgets of a just-closed tab may still be polished/painted before they are deleted
        return 0 if self.doc.is_closed else self.doc.page_count

    @property
    def modified(self) -> bool:
        return self.state_id != self.saved_state_id

    @property
    def is_pdf(self) -> bool:
        return self.doc.is_pdf

    @property
    def can_undo(self) -> bool:
        return bool(self.history.undo)

    @property
    def can_redo(self) -> bool:
        return bool(self.history.redo)

    @property
    def undo_label(self) -> str:
        return self.history.undo[-1].label if self.history.undo else ""

    @property
    def redo_label(self) -> str:
        return self.history.redo[-1].label if self.history.redo else ""

    @property
    def encrypted_file(self) -> bool:
        return bool(self.doc.is_pdf and (self.doc.metadata or {}).get("encryption"))

    @property
    def restricted(self) -> bool:
        """The file restricts printing/copying/editing and was not unlocked with its permissions
        (owner) password. Changing or removing its security needs that password first."""
        from folio.core.protect import ALL_PERMS
        return self.encrypted_file and (self.doc.permissions & ALL_PERMS) != ALL_PERMS

    def unlock_owner(self, password: str) -> bool:
        """Authenticate with the permissions password; True if it is correct."""
        if bool(self.doc.authenticate(password) & 4):
            self.owner_password = password
            return True
        return False

    def set_security(self, settings: dict | None) -> None:
        """Encryption to apply when saving (see core.protect.security_settings / remove_security)."""
        self.security = settings
        self.state_id = next(_state_ids)
        self._notify("meta")

    def _authenticate(self, doc: fitz.Document) -> None:
        if doc.needs_pass and self.password:
            doc.authenticate(self.password)
        if self.owner_password:
            doc.authenticate(self.owner_password)

    def page_sizes(self) -> list[tuple[float, float]]:
        """Displayed (rotation-aware) page sizes in points."""
        sizes = []
        for i in range(self.doc.page_count):
            r = self.doc.load_page(i).rect
            sizes.append((r.width, r.height))
        return sizes

    def page_label(self, pno: int) -> str:
        try:
            label = self.doc[pno].get_label() if self.doc.is_pdf else ""
        except Exception:
            label = ""
        return label or str(pno + 1)

    def has_page_labels(self) -> bool:
        try:
            return bool(self.doc.is_pdf and self.doc.get_page_labels())
        except Exception:
            return False

    # ---------------------------------------------------------------- edits
    def _snapshot_bytes(self) -> bytes:
        # NB: PyMuPDF's default is PDF_ENCRYPT_NONE (it would silently decrypt) - always KEEP.
        return self.doc.tobytes(garbage=0, deflate=False, encryption=fitz.PDF_ENCRYPT_KEEP)

    def _replace_doc(self, data: bytes) -> None:
        new = fitz.open(stream=data, filetype="pdf")
        self._authenticate(new)
        old, self.doc = self.doc, new
        try:
            old.close()
        except Exception:
            pass
        self.file_backed = False

    def ensure_pdf(self) -> None:
        """Convert a non-PDF document (XPS, EPUB, image...) to PDF in memory."""
        if self.doc.is_pdf:
            return
        toc = self.doc.get_toc()
        data = self.doc.convert_to_pdf()
        new = fitz.open(stream=data, filetype="pdf")
        if toc:
            try:
                new.set_toc(toc)
            except Exception:
                pass
        old, self.doc = self.doc, new
        old.close()
        self.file_backed = False
        if self.path:
            self.display_name = Path(self.path).with_suffix(".pdf").name
        self.state_id = next(_state_ids)
        self._notify("reload")

    @contextmanager
    def edit(self, label: str, kind: str = "content", pages: list[int] | None = None):
        """Wrap a modification: snapshot first, roll back on error, notify listeners after.

        kind: "content" (pages changed in place), "structure" (count/order/size/rotation),
        "meta" (metadata, outline...).
        """
        self.ensure_pdf()
        before = self._snapshot_bytes()
        try:
            yield self.doc
        except BaseException:
            self._replace_doc(before)
            self._notify("reload")
            raise
        self.history.push(Snapshot(label, self.state_id, before, size=len(before)))
        self.state_id = next(_state_ids)
        self._notify(kind, pages)

    def replace_with(self, data: bytes, label: str) -> None:
        """Replace the whole document (e.g. with the result of a background job), undoable.

        Background jobs work on decrypted copies; if this document was encrypted, the same
        password protection is re-applied on the next save.
        """
        was_encrypted = bool((self.doc.metadata or {}).get("encryption"))
        permissions = self.doc.permissions if self.doc.is_pdf else -1
        before = self._snapshot_bytes() if self.doc.is_pdf else None
        if before is not None:
            self.history.push(Snapshot(label, self.state_id, before, size=len(before)))
        self._replace_doc(data)
        if was_encrypted and self.security is None and self.password and not self.doc.needs_pass:
            self.security = {"encryption": fitz.PDF_ENCRYPT_AES_256, "user_pw": self.password,
                             "owner_pw": self.password, "permissions": permissions}
        self.state_id = next(_state_ids)
        self._notify("reload")

    def undo(self) -> str | None:
        if not self.history.undo:
            return None
        snap = self.history.undo.pop()
        current = self._snapshot_bytes()
        self.history.redo.append(Snapshot(snap.label, self.state_id, current, size=len(current)))
        self._replace_doc(snap.load())
        self.state_id = snap.state_id
        snap.discard()
        self.history._enforce()
        self._notify("reload")
        return snap.label

    def redo(self) -> str | None:
        if not self.history.redo:
            return None
        snap = self.history.redo.pop()
        current = self._snapshot_bytes()
        self.history.undo.append(Snapshot(snap.label, self.state_id, current, size=len(current)))
        self._replace_doc(snap.load())
        self.state_id = snap.state_id
        snap.discard()
        self.history._enforce()
        self._notify("reload")
        return snap.label

    # ----------------------------------------------------------------- save
    def save(self, path: str | None = None, *, garbage: int = 1, deflate: bool = True,
             clean: bool = False, object_streams: bool = True, incremental: bool | None = None) -> str:
        """Save to ``path`` (default: the current file). Returns the absolute path written."""
        self.ensure_pdf()
        target = os.path.abspath(path or self.path or "")
        if not path and not self.path:
            raise DocumentError("This document has no file name yet - use Save As")
        same = self.path is not None and os.path.normcase(target) == os.path.normcase(self.path)
        enc = self._encryption_kwargs()
        reopened = False
        # file_backed is cleared whenever the fitz document is replaced (undo, rollback...),
        # so incremental saves only ever append to the file the document was opened from.
        can_incr = (incremental is not False and same and self.file_backed and not self.security
                    and self.doc.can_save_incrementally())
        if can_incr:
            self.doc.save(target, incremental=True, encryption=fitz.PDF_ENCRYPT_KEEP)
        else:
            os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
            tmp = f"{target}.folio-{uuid.uuid4().hex[:8]}.tmp"
            try:
                self.doc.save(tmp, garbage=garbage, deflate=deflate, clean=clean,
                              use_objstms=1 if object_streams else 0, **enc)
                if same and self.file_backed:
                    # The open file handle prevents replacing it on Windows: close, swap, reopen.
                    self.doc.close()
                    try:
                        os.replace(tmp, target)
                    finally:
                        self.doc = fitz.open(target)
                        if enc.get("encryption") not in (None, fitz.PDF_ENCRYPT_KEEP):
                            self.password = enc.get("user_pw")
                            self.owner_password = enc.get("owner_pw")
                        self._authenticate(self.doc)
                        reopened = True
                else:
                    os.replace(tmp, target)
            finally:
                if os.path.exists(tmp):
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass
        self.path = target
        self.display_name = os.path.basename(target)
        self.converted_from = None
        self.saved_state_id = self.state_id
        if enc.get("encryption") not in (None, fitz.PDF_ENCRYPT_KEEP):
            # the file on disk now has exactly these passwords (or none)
            self.password = enc.get("user_pw")
            self.owner_password = enc.get("owner_pw")
        self._notify("reload" if reopened else "saved")
        return target

    def save_copy(self, path: str, **kwargs) -> str:
        """Write a copy without changing this document's path or modified state."""
        target = os.path.abspath(path)
        tmp = f"{target}.folio-{uuid.uuid4().hex[:8]}.tmp"
        try:
            self.doc.save(tmp, garbage=kwargs.get("garbage", 1), deflate=True, use_objstms=1,
                          **self._encryption_kwargs())
            os.replace(tmp, target)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
        return target

    def _encryption_kwargs(self) -> dict:
        """Encryption arguments for save(): explicit new settings, else keep what the file has.

        (PyMuPDF defaults to PDF_ENCRYPT_NONE, which would strip password protection.)
        """
        if not self.security:
            return {"encryption": fitz.PDF_ENCRYPT_KEEP}
        s = dict(self.security)
        return {k: v for k, v in s.items() if v is not None}

    def write_temp_copy(self) -> str:
        """Write the current state to a temp file for background jobs; caller deletes it."""
        fd, tmp = tempfile.mkstemp(prefix="folio-job-", suffix=".pdf")
        os.close(fd)
        if self.doc.is_pdf:
            self.doc.save(tmp, garbage=0)
        else:
            Path(tmp).write_bytes(self.doc.convert_to_pdf())
        return tmp

    def close(self) -> None:
        self._listeners.clear()
        self.history.clear()
        try:
            self.doc.close()
        except Exception:
            pass


def cleanup_undo_dir() -> None:
    shutil.rmtree(_undo_dir(), ignore_errors=True)
