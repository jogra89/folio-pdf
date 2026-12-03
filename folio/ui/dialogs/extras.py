"""Dialogs: sign with certificate, create a digital ID, signature report, Action Wizard, paragraph editor."""
from __future__ import annotations

import os

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGroupBox,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget, QMessageBox, QPlainTextEdit, QPushButton,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout)

from folio.core import batch, certsign
from folio.ui.dialogs.pages import _buttons
from folio.ui.i18n import tr


def _note(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setWordWrap(True)
    lab.setProperty("dim", True)
    return lab


def _ok_calls(dialog, text: str, slot) -> QDialogButtonBox:
    bb = _buttons(dialog, text)
    bb.accepted.disconnect()
    bb.accepted.connect(slot)
    return bb


def _password() -> QLineEdit:
    e = QLineEdit()
    e.setEchoMode(QLineEdit.Password)
    return e


class NewIdDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Create a Digital ID")
        self.setMinimumWidth(440)
        self.path: str | None = None
        lay = QVBoxLayout(self)
        lay.addWidget(_note("A digital ID made here proves that a file was not changed after you signed it. Others see "
                            "the signer as not verified. For legal signatures use a certificate from a provider."))
        f = QFormLayout()
        self.name, self.org, self.mail = QLineEdit(), QLineEdit(), QLineEdit()
        self.pw, self.pw2 = _password(), _password()
        for label, w in (("Name:", self.name), ("Organisation:", self.org), ("E-mail:", self.mail),
                         ("Password:", self.pw), ("Repeat password:", self.pw2)):
            f.addRow(label, w)
        lay.addLayout(f)
        lay.addWidget(_ok_calls(self, "Create", self._make))

    def _make(self) -> None:
        if self.pw.text() != self.pw2.text():
            QMessageBox.warning(self, "Create a Digital ID", "The two passwords do not match.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save digital ID", f"{self.name.text() or 'My ID'}.pfx",
                                              "Digital ID (*.pfx)")
        if not path:
            return
        try:
            self.path = certsign.create_id(path, self.pw.text(), self.name.text(), self.mail.text(), self.org.text())
        except (ValueError, OSError) as e:
            QMessageBox.warning(self, "Create a Digital ID", str(e))
            return
        self.accept()


class CertSignDialog(QDialog):
    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("Sign with Certificate")
        self.setMinimumWidth(460)
        lay = QVBoxLayout(self)
        f = QFormLayout()
        row = QHBoxLayout()
        self.pfx = QLineEdit(settings.get("cert/pfx", "") or "")
        self.pfx.setPlaceholderText(".pfx / .p12")
        b = QPushButton("Browse…")
        b.clicked.connect(self._browse)
        new = QPushButton("New…")
        new.clicked.connect(self._new)
        row.addWidget(self.pfx, 1)
        row.addWidget(b)
        row.addWidget(new)
        f.addRow("Digital ID:", row)
        self.pw = _password()
        f.addRow("Password:", self.pw)
        self.reason, self.place = QLineEdit(), QLineEdit(settings.get("cert/place", "") or "")
        f.addRow("Reason (optional):", self.reason)
        f.addRow("Place (optional):", self.place)
        lay.addLayout(f)
        lay.addWidget(_note("Next, drag a box on the page where the signature should appear. The signed file is saved as "
                            "a new PDF."))
        lay.addWidget(_ok_calls(self, "Continue", self._check))

    def _browse(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "Choose a digital ID", "", "Digital ID (*.pfx *.p12)")
        if p:
            self.pfx.setText(p)

    def _new(self) -> None:
        d = NewIdDialog(self)
        if d.exec() and d.path:
            self.pfx.setText(d.path)
            self.pw.setText(d.pw.text())

    def _check(self) -> None:
        try:
            certsign.load_signer(self.pfx.text(), self.pw.text())
        except Exception as e:
            QMessageBox.warning(self, "Sign with Certificate", str(e))
            return
        self.settings.set("cert/pfx", self.pfx.text())
        self.settings.set("cert/place", self.place.text())
        self.accept()


class SignaturesDialog(QDialog):
    def __init__(self, infos, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Signatures")
        self.resize(620, 320)
        lay = QVBoxLayout(self)
        tree = QTreeWidget()
        tree.setHeaderLabels([tr("Signature"), tr("Result")])
        for s in infos:
            it = QTreeWidgetItem([s.signer, {
                "valid": "✔ " + tr("Valid"), "unknown": "? " + tr("Not changed, but the signer is not confirmed"),
                "changed": "⚠ " + tr("The document was changed after signing"),
                "invalid": "✘ " + tr("Not valid")}[s.state]])
            tree.addTopLevelItem(it)
            rows = [("Signed on", s.time or "—"),
                    ("The signed content", tr("was not changed") if s.intact else tr("was changed or is damaged")),
                    ("After signing", tr("nothing was added") if s.whole_file else tr("something was added")
                     if s.changed else tr("only signatures or filled-in fields were added")),
                    ("Signer's identity", tr("confirmed by an authority Windows trusts") if s.trusted
                     else tr("not confirmed (unknown or self-made certificate)"))]
            if s.detail:
                rows.append(("Details", s.detail))
            for k, v in rows:
                QTreeWidgetItem(it, [tr(k), v])
            it.setExpanded(True)
        tree.resizeColumnToContents(0)
        lay.addWidget(tree)
        lay.addWidget(_note("Folio does not ask online whether a certificate was cancelled."))
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


class ParagraphDialog(QDialog):
    def __init__(self, text: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit Paragraph")
        self.resize(620, 300)
        lay = QVBoxLayout(self)
        self.edit = QPlainTextEdit(text)
        lay.addWidget(self.edit)
        lay.addWidget(_note("The text re-flows inside the same width, with the same size, colour and a matching font."))
        lay.addWidget(_buttons(self, "Apply"))


class BatchDialog(QDialog):
    """Action Wizard."""

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Action Wizard")
        self.resize(640, 600)
        lay = QVBoxLayout(self)
        box = QGroupBox("Files")
        bl = QHBoxLayout(box)
        self.files = QListWidget()
        bl.addWidget(self.files, 1)
        col = QVBoxLayout()
        for text, fn in (("Add files…", self._add), ("Add folder…", self._folder), ("Remove", self._remove)):
            b = QPushButton(text)
            b.clicked.connect(lambda _c=False, f=fn: f())
            col.addWidget(b)
        col.addStretch(1)
        bl.addLayout(col)
        lay.addWidget(box, 1)
        st = QGroupBox("Steps")
        f = QFormLayout(st)
        self.steps: dict[str, QCheckBox] = {}
        self.mark = QLineEdit("CONFIDENTIAL")
        self.pw = _password()
        self.pw.setPlaceholderText("Password")
        self.langs, self.preset = QComboBox(), QComboBox()
        for label, v in (("Greek + English", "ell+eng"), ("English", "eng"), ("Greek", "ell")):
            self.langs.addItem(label, v)
        for label, v in (("Balanced", "ebook"), ("Smallest", "screen"), ("Print quality", "printer")):
            self.preset.addItem(label, v)
        extra = {"watermark": self.mark, "protect": self.pw, "ocr": self.langs, "compress": self.preset}
        for key, label in batch.STEPS:
            cb = QCheckBox(label)
            self.steps[key] = cb
            f.addRow(cb, extra.get(key) or QLabel(""))
        lay.addWidget(st)
        row = QHBoxLayout()
        default = os.path.join(os.path.expanduser("~"), "Documents", "Folio")
        self.out = QLineEdit(win.settings.get("batch/dir", "") or default)
        b = QPushButton("Browse…")
        b.clicked.connect(self._out)
        row.addWidget(QLabel("Output folder:"))
        row.addWidget(self.out, 1)
        row.addWidget(b)
        lay.addLayout(row)
        lay.addWidget(_ok_calls(self, "Start", self._start))

    def _add(self) -> None:
        kinds = "PDF, images, Office (*.pdf *.png *.jpg *.jpeg *.tif *.tiff *.docx *.xlsx *.pptx);;All files (*)"
        self.files.addItems(QFileDialog.getOpenFileNames(self, "Add files", "", kinds)[0])

    def _folder(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Add folder")
        if d:
            self.files.addItems(sorted(os.path.join(d, n) for n in os.listdir(d) if n.lower().endswith(".pdf")))

    def _remove(self) -> None:
        for it in self.files.selectedItems():
            self.files.takeItem(self.files.row(it))

    def _out(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Output folder", self.out.text())
        if d:
            self.out.setText(d)

    def _start(self) -> None:
        files = [self.files.item(i).text() for i in range(self.files.count())]
        steps = [k for k, cb in self.steps.items() if cb.isChecked()]
        if not files or not steps:
            QMessageBox.information(self, "Action Wizard", "Add at least one file and tick at least one step.")
            return
        if "protect" in steps and not self.pw.text():
            QMessageBox.information(self, "Action Wizard", "Enter a password for the protection step.")
            return
        self.win.settings.set("batch/dir", self.out.text())
        from folio.ui.jobs import run_with_progress
        run_with_progress(self.win, self.win.jobs, "folio.core.batch:run", "Action Wizard", on_success=self._done,
                          pool="heavy", files=files, output_dir=self.out.text(), steps=steps,
                          options={"langs": self.langs.currentData().split("+"), "watermark": self.mark.text(),
                                   "password": self.pw.text(), "preset": self.preset.currentData()})
        self.accept()

    def _done(self, res: dict) -> None:
        msg = f"{len(res['files'])} → {res['dir']}"
        if res["errors"]:
            msg += "\n\n" + "\n".join(res["errors"][:12])
        box = QMessageBox(QMessageBox.Information, tr("Action Wizard"), msg, QMessageBox.Close, self.win)
        b = box.addButton(tr("Open folder"), QMessageBox.AcceptRole)
        box.exec()
        if box.clickedButton() is b:
            os.startfile(res["dir"])
