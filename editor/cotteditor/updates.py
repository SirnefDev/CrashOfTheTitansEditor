"""Shared, non-blocking startup check for the editor and launcher."""
import json
import os
import re
from urllib.parse import quote

from PySide6.QtCore import Qt, QUrl, QTimer
from PySide6.QtGui import QDesktopServices
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

VERSION = "1.0.3"  # Set this to the numeric tag before packaging a release.
REPO = "CrashleyMODS/CrashOfTheTitansEditor"
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"


def version_number(tag):
    if not isinstance(tag, str) or not re.fullmatch(r"[vV]?[0-9]{1,9}(?:\.[0-9]{1,9}){0,3}", tag):
        return None
    parts = tuple(map(int, tag.lstrip("vV").split(".")))
    return parts + (0,) * (4 - len(parts))


def newer_release(data, current=VERSION):
    """Use a bundled ZIP when provided, otherwise GitHub's archive of the exact tag."""
    if not isinstance(data, dict) or data.get("draft") or data.get("prerelease"):
        return None
    tag = data.get("tag_name")
    remote, local = version_number(tag), version_number(current)
    if not remote or not local or remote <= local:
        return None
    base = f"https://github.com/{REPO}"
    url = f"{base}/archive/refs/tags/{tag}.zip"
    assets = data.get("assets")
    if isinstance(assets, list):
        for asset in assets:
            if not isinstance(asset, dict) or asset.get("state") != "uploaded":
                continue
            name = asset.get("name")
            if isinstance(name, str) and re.fullmatch(r"CrashOfTheTitansEditor(?:[-_. ][a-z0-9_. -]+)?\.zip", name, re.I):
                url = f"{base}/releases/download/{tag}/{quote(name)}"
                break
    return tag.lstrip("vV"), url


class UpdateDialog(QDialog):
    def __init__(self, parent, product, version, url):
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Update available")
        self.setObjectName("releaseNotice")
        self.setStyleSheet("""
            QDialog#releaseNotice { background: #ffda56; border: 2px solid #bc8814; }
            QLabel { color: #221e12; background: transparent; font-size: 15px; font-weight: 600; }
            QPushButton { color: #fff; background: #242328; border: none; border-radius: 5px;
                          padding: 9px 24px; font-size: 14px; font-weight: 600; }
            QPushButton:hover { background: #423e38; }
            QPushButton:focus { border: 2px solid white; }
            QPushButton#closeUpdate { padding: 0; background: transparent; color: #221e12; font-size: 19px; }
            QPushButton#closeUpdate:hover { background: #edbe32; }
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 10, 10, 20)
        row = QHBoxLayout()
        message = QLabel(f"Crash Of The Titans {product} version: {version} is available")
        message.setTextFormat(Qt.TextFormat.PlainText)
        message.setContentsMargins(0, 15, 8, 0)
        row.addWidget(message)
        close = QPushButton("×")
        close.setObjectName("closeUpdate")
        close.setAccessibleName("Close")
        close.setFixedSize(26, 26)
        close.setAutoDefault(False)
        close.clicked.connect(self.reject)
        row.addWidget(close, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(row)
        layout.addSpacing(10)
        download = QPushButton("Download")
        download.setDefault(True)
        download.clicked.connect(self._download)
        layout.addWidget(download, 0, Qt.AlignmentFlag.AlignHCenter)
        self.url = QUrl(url)
        self.message = message
        self.setFixedSize(self.sizeHint())

    def _download(self):
        if QDesktopServices.openUrl(self.url):
            self.accept()
        else:
            self.message.setText("Could not open your browser. Try Download again.")


def check_on_start(window, product):
    """One asynchronous request per startup. Offline or inaccessible repos stay quiet."""
    # Do not pass an optional private-repository token on to games or build tools.
    token = os.environ.pop("COTT_GITHUB_TOKEN", "").strip()
    manager = QNetworkAccessManager(window)
    request = QNetworkRequest(QUrl(LATEST))
    request.setRawHeader(b"Accept", b"application/vnd.github+json")
    request.setRawHeader(b"User-Agent", f"CrashOfTheTitansEditor/{VERSION}".encode())
    request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                         QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
    if token and token.isascii() and token.isprintable():
        request.setRawHeader(b"Authorization", b"Bearer " + token.encode())
    reply = manager.get(request)
    timeout = QTimer(reply)
    timeout.setSingleShot(True)
    timeout.timeout.connect(reply.abort)
    timeout.start(8000)

    def finished():
        timeout.stop()
        manager.deleteLater()
        if (reply.error() != QNetworkReply.NetworkError.NoError or
                reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute) != 200 or
                not window.isVisible()):
            return
        try:
            release = newer_release(json.loads(bytes(reply.readAll())))
        except (ValueError, RecursionError):
            return
        if release:
            notice = UpdateDialog(window, product, *release)
            notice.show()

    reply.finished.connect(finished)
