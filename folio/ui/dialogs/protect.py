"""Protect dialogs: password & permissions, find & redact, apply redactions, remove hidden information."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QDialogButtonBox, QGridLayout, QGroupBox,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
                               QProgressDialog, QPushButton, QRadioButton, QVBoxLayout)

from folio.core import protect as P
from folio.ui.dialogs.pages import PageRangeEdit, _buttons

DEFAULT_ALLOWED = {"print", "print_hq", "accessibility"}


def _pw_edit(placeholder: str) -> QLineEdit:
    e = QLineEdit()
    e.setEchoMode(QLineEdit.Password)
    e.setPlaceholderText(placeholder)
    return e


def _dim(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setWordWrap(True)
    lab.setProperty("dim", True)
    return lab


class PasswordDialog(QDialog):
    """A password to open the document and/or a permissions password that restricts printing,
    copying and editing. Applied (AES-256) when the document is saved."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Protect with password")
        self.setMinimumWidth(540)
        lay = QVBoxLayout(self)
        lay.addWidget(_dim("The document is encrypted with AES-256 when you save it. Keep the passwords "
                           "safe: they cannot be recovered."))
        box = QGroupBox("Password to open")
        g = QGridLayout(box)
        self.need_open = QCheckBox("Require a password to open the document")
        self.need_open.setChecked(True)
        self.open_pw = _pw_edit("Password")
        self.open_pw2 = _pw_edit("Repeat password")
        g.addWidget(self.need_open, 0, 0, 1, 2)
        g.addWidget(self.open_pw, 1, 0)
        g.addWidget(self.open_pw2, 1, 1)
        lay.addWidget(box)
        box2 = QGroupBox("Permissions")
        g2 = QGridLayout(box2)
        self.restrict = QCheckBox("Restrict printing, copying and editing")
        self.owner_pw = _pw_edit("Permissions password")
        self.owner_pw2 = _pw_edit("Repeat password")
        g2.addWidget(self.restrict, 0, 0, 1, 2)
        g2.addWidget(self.owner_pw, 1, 0)
        g2.addWidget(self.owner_pw2, 1, 1)
        self.perms: dict[str, QCheckBox] = {}
        for i, (key, label, _bit) in enumerate(P.PERMISSIONS):
            cb = QCheckBox(label)
            cb.setChecked(key in DEFAULT_ALLOWED)
            self.perms[key] = cb
            g2.addWidget(cb, 2 + i // 2, i % 2)
        lay.addWidget(box2)
        self.show_pw = QCheckBox("Show passwords")
        self.show_pw.toggled.connect(self._echo)
        lay.addWidget(self.show_pw)
        self.error = QLabel("")
        self.error.setStyleSheet("color: #d92d20;")
        self.error.setWordWrap(True)
        lay.addWidget(self.error)
        bb = _buttons(self, "Protect")
        bb.accepted.disconnect()
        bb.accepted.connect(self._accept)
        lay.addWidget(bb)
        self.need_open.toggled.connect(self._sync)
        self.restrict.toggled.connect(self._sync)
        self._sync()
        self.open_pw.setFocus()

    def _echo(self, on: bool) -> None:
        mode = QLineEdit.Normal if on else QLineEdit.Password
        for e in (self.open_pw, self.open_pw2, self.owner_pw, self.owner_pw2):
            e.setEchoMode(mode)

    def _sync(self) -> None:
        for e in (self.open_pw, self.open_pw2):
            e.setEnabled(self.need_open.isChecked())
        r = self.restrict.isChecked()
        for e in (self.owner_pw, self.owner_pw2, *self.perms.values()):
            e.setEnabled(r)

    def _accept(self) -> None:
        err = self.validate()
        if err:
            self.error.setText(err)
            return
        self.accept()

    def validate(self) -> str | None:
        if not self.need_open.isChecked() and not self.restrict.isChecked():
            return "Choose a password to open the document, restrictions, or both."
        if self.need_open.isChecked():
            if not self.open_pw.text():
                return "Enter the password to open the document."
            if self.open_pw.text() != self.open_pw2.text():
                return "The two passwords to open the document do not match."
        if self.restrict.isChecked():
            if not self.owner_pw.text():
                return "Enter a permissions password."
            if self.owner_pw.text() != self.owner_pw2.text():
                return "The two permissions passwords do not match."
            if self.need_open.isChecked() and self.owner_pw.text() == self.open_pw.text():
                return "The permissions password must differ from the password to open: anyone who can " \
                       "open the document could otherwise change its security."
        return None

    def settings(self) -> dict:
        user = self.open_pw.text() if self.need_open.isChecked() else ""
        if self.restrict.isChecked():
            allowed = {k for k, cb in self.perms.items() if cb.isChecked()}
            return P.security_settings(user, self.owner_pw.text(), allowed)
        return P.security_settings(user, user, None)


class FindRedactDialog(QDialog):
    """Search words, phrases or patterns (emails, phone numbers...), review the matches and mark the
    chosen ones for redaction."""

    def __init__(self, pdfdoc, current: int = 0, selected=None, parent=None):
        super().__init__(parent)
        self.pdfdoc = pdfdoc
        self.setWindowTitle("Find & redact")
        self.resize(640, 600)
        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setPlaceholderText("Words or phrase to redact")
        self.query.returnPressed.connect(self.search)
        row.addWidget(self.query, 1)
        self.find_btn = QPushButton("Search")
        self.find_btn.clicked.connect(self.search)
        row.addWidget(self.find_btn)
        lay.addLayout(row)
        opts = QHBoxLayout()
        self.case = QCheckBox("Match case")
        self.whole = QCheckBox("Whole words")
        self.regex = QCheckBox("Regular expression")
        for cb in (self.case, self.whole, self.regex):
            opts.addWidget(cb)
        opts.addStretch(1)
        lay.addLayout(opts)
        box = QGroupBox("Also find")
        g = QGridLayout(box)
        self.patterns: dict[str, QCheckBox] = {}
        for i, name in enumerate(P.PATTERNS):
            cb = QCheckBox(name)
            self.patterns[name] = cb
            g.addWidget(cb, i // 2, i % 2)
        lay.addWidget(box)
        scope = QGroupBox("Pages")
        sl = QVBoxLayout(scope)
        self.pages = PageRangeEdit(pdfdoc.page_count, current, selected)
        self.pages.edit.setText("all")
        sl.addWidget(self.pages)
        lay.addWidget(scope)
        head = QHBoxLayout()
        self.count = QLabel("Search to list the matches. Untick any you want to keep.")
        self.count.setProperty("dim", True)
        head.addWidget(self.count, 1)
        for text, state in (("Tick all", Qt.Checked), ("Untick all", Qt.Unchecked)):
            b = QPushButton(text)
            b.setFlat(True)
            b.clicked.connect(lambda _c=False, s=state: self._tick_all(s))
            head.addWidget(b)
        lay.addLayout(head)
        self.results = QListWidget()
        self.results.itemChanged.connect(lambda _i: self._update_ok())
        lay.addWidget(self.results, 1)
        bb = _buttons(self, "Mark for redaction")
        self.ok = bb.button(QDialogButtonBox.Ok)
        lay.addWidget(bb)
        self.matches: list[tuple[int, str, list, str]] = []
        self._update_ok()

    def search(self) -> None:
        if self.regex.isChecked():
            err = P.validate_regex(self.query.text())
            if err:
                self.count.setText(f"Invalid regular expression: {err}")
                return
        names = [n for n, cb in self.patterns.items() if cb.isChecked()]
        if not self.query.text().strip() and not names:
            self.count.setText("Type something to find or tick a pattern.")
            return
        try:
            pages = self.pages.pages()
        except Exception as e:
            self.count.setText(str(e))
            return
        dlg = None
        if len(pages) > 40:
            dlg = QProgressDialog("Searching…", "Stop", 0, len(pages), self)
            dlg.setWindowModality(Qt.WindowModal)
            dlg.setMinimumDuration(300)

        class _Stop(Exception):
            pass

        def progress(cur, total, _msg):
            if dlg is not None:
                dlg.setValue(cur)
                QApplication.processEvents()
                if dlg.wasCanceled():
                    raise _Stop()
        try:
            self.matches = P.search_matches(self.pdfdoc.doc, self.query.text(), names, pages,
                                            self.case.isChecked(), self.whole.isChecked(), self.regex.isChecked(),
                                            progress)
        except _Stop:
            pass
        except ValueError as e:
            self.count.setText(str(e))
            return
        finally:
            if dlg is not None:
                dlg.close()
        self.results.blockSignals(True)
        self.results.clear()
        for pno, _text, _rects, context in self.matches:
            it = QListWidgetItem(f"p. {self.pdfdoc.page_label(pno)}    {context}")
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked)
            self.results.addItem(it)
        self.results.blockSignals(False)
        n = len(self.matches)
        self.count.setText(f"{n} match{'es' if n != 1 else ''} found" if n else "No matches")
        self._update_ok()

    def _tick_all(self, state) -> None:
        self.results.blockSignals(True)
        for i in range(self.results.count()):
            self.results.item(i).setCheckState(state)
        self.results.blockSignals(False)
        self._update_ok()

    def _update_ok(self) -> None:
        self.ok.setEnabled(bool(self.chosen()))

    def chosen(self) -> dict[int, list]:
        """{page: [rects]} of the ticked matches."""
        out: dict[int, list] = {}
        for i, (pno, _t, rects, _c) in enumerate(self.matches):
            it = self.results.item(i)
            if it is not None and it.checkState() == Qt.Checked:
                out.setdefault(pno, []).extend(rects)
        return out


class ApplyRedactionsDialog(QDialog):
    def __init__(self, count: int, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Apply redactions")
        self.setMinimumWidth(460)
        lay = QVBoxLayout(self)
        head = QLabel(f"<b>Permanently remove the content under {count} redaction mark{'s' if count != 1 else ''}?</b>")
        head.setWordWrap(True)
        lay.addWidget(head)
        lay.addWidget(_dim("Text, images and drawings under the marks are deleted from the file, not just covered. "
                           "You can still undo this until you close the document."))
        box = QGroupBox("Images under the marks")
        bl = QVBoxLayout(box)
        self.pixels = QRadioButton("Blank out only the covered part of each image")
        self.remove_img = QRadioButton("Remove every image a mark touches")
        self.pixels.setChecked(True)
        bl.addWidget(self.pixels)
        bl.addWidget(self.remove_img)
        lay.addWidget(box)
        self.graphics = QCheckBox("Remove drawings (lines, shapes) that a mark touches")
        self.graphics.setChecked(True)
        lay.addWidget(self.graphics)
        self.sanitize = QCheckBox("Also remove hidden information (metadata, attachments, scripts)")
        lay.addWidget(self.sanitize)
        lay.addWidget(_buttons(self, "Apply"))

    def options(self) -> dict:
        return {"images": "pixels" if self.pixels.isChecked() else "remove", "graphics": self.graphics.isChecked()}


SANITIZE_OPTIONS = [  # key, label, default
    ("metadata", "Document properties and XMP metadata (author, title, software...)", True),
    ("javascript", "JavaScript and automatic actions", True),
    ("embedded_files", "Attached (embedded) files", True),
    ("thumbnails", "Embedded page thumbnails", True),
    ("comments", "Comments, drawings and stamps", False),
    ("links", "Links", False),
    ("forms", "Form field values (reset to empty)", False),
    ("hidden_text", "Invisible text (this also removes OCR text layers!)", False),
]


class SanitizeDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Remove hidden information")
        self.setMinimumWidth(480)
        lay = QVBoxLayout(self)
        lay.addWidget(_dim("Removes information that is not visible on the pages but travels with the file."))
        self.checks: dict[str, QCheckBox] = {}
        for key, label, default in SANITIZE_OPTIONS:
            cb = QCheckBox(label)
            cb.setChecked(default)
            self.checks[key] = cb
            lay.addWidget(cb)
        lay.addWidget(_buttons(self, "Remove"))

    def options(self) -> dict:
        return {k: cb.isChecked() for k, cb in self.checks.items()}


def ask_owner_password(parent, pdfdoc) -> bool:
    """Ask for the permissions password of a restricted document. True once it is unlocked."""
    from PySide6.QtWidgets import QInputDialog
    prompt = "This document restricts changes to its security.\nEnter its permissions password:"
    while True:
        pw, ok = QInputDialog.getText(parent, "Permissions password", prompt, QLineEdit.Password)
        if not ok:
            return False
        if pdfdoc.unlock_owner(pw):
            return True
        prompt = "Wrong password. Enter the document's permissions password:"


def confirm(parent, title: str, text: str) -> bool:
    return QMessageBox.question(parent, title, text) == QMessageBox.Yes
