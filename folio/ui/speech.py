"""Read Aloud with the voices built into Windows (a Greek voice for Greek text)."""
from __future__ import annotations

import os
import re
import tempfile
import threading

from PySide6.QtCore import QObject, QTimer, Signal


def is_greek(text: str) -> bool:
    g = sum(1 for c in text if "Ͱ" <= c <= "Ͽ" or "ἀ" <= c <= "῿")
    return g * 2 > sum(1 for c in text if c.isalpha())


def sentences(text: str) -> list[tuple[int, int]]:
    """(start, end) of every sentence in a page's text. A dot inside "3.5" does not end one."""
    out, a = [], 0
    for m in re.finditer(r"[.!?;·;]+(?=\s|$)", text):
        out.append((a, m.end()))
        a = m.end()
    out.append((a, len(text)))
    return [(x, y) for x, y in out if text[x:y].strip()]


def synthesize(text: str, rate: float = 1.0) -> bytes:
    """Spoken text as WAV data."""
    import asyncio

    from winrt.windows.media.speechsynthesis import SpeechSynthesizer
    from winrt.windows.storage.streams import Buffer, DataReader, InputStreamOptions

    async def go() -> bytes:
        syn = SpeechSynthesizer()
        want = "el" if is_greek(text) else "en"
        match = [v for v in SpeechSynthesizer.all_voices if v.language.lower().startswith(want)]
        if match:
            syn.voice = match[0]
        elif want == "el":
            raise LookupError("Windows has no Greek voice. Add one in Windows Settings > Time & language > Speech")
        syn.options.speaking_rate = rate
        stream = await syn.synthesize_text_to_stream_async(text)
        size = int(stream.size)
        buf = await stream.read_async(Buffer(size), size, InputStreamOptions.NONE)
        data = bytearray(int(buf.length))
        DataReader.from_buffer(buf).read_bytes(data)
        return bytes(data)
    return asyncio.run(go())


class Reader(QObject):
    """Reads a document from a page on, marking the sentence being read."""
    finished = Signal()
    _made = Signal(int, bytes)
    _failed = Signal(str)

    def __init__(self, view, rate: float = 1.0):
        super().__init__(view)
        self.view, self.rate = view, rate
        self._queue: list[tuple[int, int, int]] = []
        self._i = -1
        self._audio: dict[int, bytes] = {}
        self._busy: set[int] = set()
        self._made.connect(self._ready)
        self._failed.connect(self._give_up)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._next)
        self._file = os.path.join(tempfile.gettempdir(), f"folio-speech-{os.getpid()}.wav")
        self._page = 0
        self.active = False

    def start(self, page: int, ranges: dict | None = None) -> bool:
        self.active = True
        self._page = page
        if ranges:
            for pno, (a, b) in sorted(ranges.items()):
                self._queue += [(pno, a + x, a + y) for x, y in sentences(self.view.page_text(pno).text[a:b])]
            self._page = self.view.page_count
        else:
            self._load()
        if not self._queue:
            self.stop()
            return False
        self._next()
        return True

    def _load(self) -> None:
        while not self._queue[self._i + 1:] and self._page < self.view.page_count:
            t = self.view.page_text(self._page)
            self._queue += [(self._page, a, b) for a, b in sentences(t.text)]
            self._page += 1

    def _prepare(self, k: int) -> None:
        if k in self._audio or k in self._busy or k >= len(self._queue):
            return
        pno, a, b = self._queue[k]
        self._busy.add(k)
        text = " ".join(self.view.page_text(pno).text[a:b].split())

        def work() -> None:         # a plain thread: closing the tab never has to wait for it
            try:
                data = synthesize(text, self.rate)
            except Exception as e:
                send, args = self._failed, (str(e),)
            else:
                send, args = self._made, (k, data)
            try:
                send.emit(*args)
            except RuntimeError:    # the tab is gone
                pass
        threading.Thread(target=work, daemon=True).start()

    def _give_up(self, why: str) -> None:
        if self.active:
            self.view.message.emit(f"Read aloud failed: {why}")
            self.stop()

    def _ready(self, k: int, data: bytes) -> None:
        self._busy.discard(k)
        if not self.active:
            return
        self._audio[k] = data
        if k == self._i:
            self._play()

    def _next(self) -> None:
        if not self.active:
            return
        self._audio.pop(self._i, None)
        self._i += 1
        try:
            self._load()
            if self._i >= len(self._queue):
                self.stop()
                return
            self._prepare(self._i)
            self._prepare(self._i + 1)
        except (IndexError, ValueError, RuntimeError):      # the document was changed meanwhile
            self.stop()
            return
        if self._i in self._audio:
            self._play()

    def _play(self) -> None:
        import winsound
        data = self._audio[self._i]
        try:
            winsound.PlaySound(None, winsound.SND_PURGE)
            with open(self._file, "wb") as f:
                f.write(data)
            winsound.PlaySound(self._file, winsound.SND_FILENAME | winsound.SND_ASYNC)
        except (OSError, RuntimeError) as e:
            self.view.message.emit(f"Read aloud failed: {e}")
            self.stop()
            return
        pno, a, b = self._queue[self._i]
        try:
            self.view.set_text_selection({pno: (a, b)})
            rects = self.view.selection_rects().get(pno)
            if rects:
                self.view.scroll_to_view_rect(pno, rects[0], center=False)
        except Exception:
            pass
        per_second = int.from_bytes(data[28:32], "little") or 32000
        self._timer.start(int(1000 * max(0.2, (len(data) - 44) / per_second)) + 60)

    def stop(self) -> None:
        if not self.active:
            return
        self.active = False
        self._timer.stop()
        try:
            import winsound
            winsound.PlaySound(None, winsound.SND_PURGE)
            if os.path.exists(self._file):
                os.remove(self._file)
        except (OSError, RuntimeError, ImportError):
            pass
        self._audio.clear()
        self.finished.emit()
