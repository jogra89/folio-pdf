"""Certificate (cryptographic) signatures: create a digital ID, sign, and check signed PDFs."""
from __future__ import annotations

import datetime as dt
import io
import logging
import os
from dataclasses import dataclass

for _name in ("pyhanko", "pyhanko_certvalidator"):     # an untrusted signer is a result, not an error
    logging.getLogger(_name).setLevel(logging.CRITICAL)


def create_id(path: str, password: str, name: str, email: str = "", organisation: str = "", years: int = 5) -> str:
    """Self-signed digital ID (.pfx). Others see it as 'not verified' until they trust it."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives.serialization import pkcs12
    from cryptography.x509.oid import NameOID
    if not name.strip():
        raise ValueError("Enter a name")
    if len(password) < 6:
        raise ValueError("The password needs at least 6 characters")
    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    parts = [x509.NameAttribute(NameOID.COMMON_NAME, name.strip())]
    if organisation.strip():
        parts.append(x509.NameAttribute(NameOID.ORGANIZATION_NAME, organisation.strip()))
    if email.strip():
        parts.append(x509.NameAttribute(NameOID.EMAIL_ADDRESS, email.strip()))
    subject = x509.Name(parts)
    now = dt.datetime.now(dt.timezone.utc)
    usage = x509.KeyUsage(True, True, False, False, False, False, False, False, False)
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(minutes=5))
            .not_valid_after(now + dt.timedelta(days=365 * years)).add_extension(usage, critical=True)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    data = pkcs12.serialize_key_and_certificates(name.strip().encode("utf-8"), key, cert, None,
                                                 serialization.BestAvailableEncryption(password.encode("utf-8")))
    with open(path, "wb") as f:
        f.write(data)
    return path


def load_signer(pfx: str, password: str):
    from pyhanko.sign import signers
    signer = signers.SimpleSigner.load_pkcs12(pfx, passphrase=password.encode("utf-8"))
    if signer is None:
        raise ValueError("Wrong password, or this file is not a digital ID (.pfx / .p12)")
    return signer


def signer_name(signer) -> str:
    try:
        return signer.signing_cert.subject.native.get("common_name", "") or signer.subject_name
    except Exception:
        return signer.subject_name


def sign(data: bytes, output: str, pfx: str, password: str, page: int, box: tuple, reason: str = "",
         location: str = "", font: str | None = None) -> str:
    """Sign a PDF (bytes) and write it. box: PDF coordinates (x0, y0, x1, y1), y up."""
    from pyhanko import stamp
    from pyhanko.pdf_utils.font.opentype import GlyphAccumulatorFactory
    from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
    from pyhanko.pdf_utils.text import TextBoxStyle
    from pyhanko.sign import fields, signers
    signer = load_signer(pfx, password)
    w = IncrementalPdfFileWriter(io.BytesIO(data), strict=False)
    existing = {n for n, _v, _r in fields.enumerate_sig_fields(w.prev)}
    i = 1
    while f"Signature{i}" in existing:
        i += 1
    field = f"Signature{i}"
    spec = fields.SigFieldSpec(field, on_page=page, box=tuple(int(round(v)) for v in box))
    lines = ["%(signer)s", "%(ts)s"] + ([reason.strip()] if reason.strip() else []) + \
        ([location.strip()] if location.strip() else [])
    kw = {}
    fontfile = font or os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "arial.ttf")
    if os.path.exists(fontfile):
        kw["text_box_style"] = TextBoxStyle(font=GlyphAccumulatorFactory(fontfile), font_size=10)
    style = stamp.TextStampStyle(stamp_text="\n".join(lines), timestamp_format="%d/%m/%Y %H:%M:%S", **kw)
    meta = signers.PdfSignatureMetadata(field_name=field, reason=reason or None, location=location or None,
                                        md_algorithm="sha256", name=signer_name(signer))
    ps = signers.PdfSigner(meta, signer=signer, stamp_style=style, new_field_spec=spec)
    tmp = output + ".folio-tmp"
    with open(tmp, "wb") as f:
        ps.sign_pdf(w, output=f, appearance_text_params={"signer": signer_name(signer)})
    from folio.core.pages import replace_file
    replace_file(tmp, output)
    return output


@dataclass
class SignatureInfo:
    field: str
    signer: str
    time: str
    intact: bool        # the signed bytes were not altered
    whole_file: bool    # nothing was added after signing
    trusted: bool       # the certificate chains to a certificate Windows trusts
    detail: str = ""

    @property
    def ok(self) -> bool:
        return self.intact


def _windows_roots() -> list:
    """Certificates Windows trusts (ROOT + CA stores)."""
    import ssl
    from asn1crypto import x509
    out = []
    for store in ("ROOT", "CA"):
        try:
            for der, enc, _trust in ssl.enum_certificates(store):
                if enc == "x509_asn":
                    try:
                        out.append(x509.Certificate.load(der))
                    except Exception:
                        pass
        except (AttributeError, OSError):
            pass
    return out


def verify(data: bytes, password: str | None = None) -> list[SignatureInfo]:
    from pyhanko.pdf_utils.reader import PdfFileReader
    from pyhanko.sign.validation import validate_pdf_signature
    from pyhanko.sign.validation.status import SignatureCoverageLevel
    from pyhanko_certvalidator import ValidationContext
    r = PdfFileReader(io.BytesIO(data), strict=False)
    if r.encrypted and password:
        r.decrypt(password)
    roots = _windows_roots()
    out = []
    for emb in r.embedded_signatures:
        try:
            name = emb.signer_cert.subject.native.get("common_name", "") or emb.signer_cert.subject.human_friendly
        except Exception:
            name = "?"
        when = ""
        try:
            if emb.self_reported_timestamp:
                when = emb.self_reported_timestamp.strftime("%d/%m/%Y %H:%M:%S")
        except Exception:
            pass
        try:
            vc = ValidationContext(trust_roots=roots or None, allow_fetching=False, revocation_mode="soft-fail",
                                   moment=None)
            st = validate_pdf_signature(emb, vc, skip_diff=False)
            whole = st.coverage in (SignatureCoverageLevel.ENTIRE_FILE, SignatureCoverageLevel.ENTIRE_REVISION) and \
                (st.coverage == SignatureCoverageLevel.ENTIRE_FILE)
            out.append(SignatureInfo(emb.field_name, name, when, bool(st.intact and st.valid), whole,
                                     bool(getattr(st, "trusted", False))))
        except Exception as e:
            out.append(SignatureInfo(emb.field_name, name, when, False, False, False, f"{type(e).__name__}: {e}"))
    return out
