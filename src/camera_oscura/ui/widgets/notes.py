"""Avvisi "da prendere visione": devono sembrare AVVISI e non campi da compilare:
bordo sottile ambra, "!" ben visibile, testo,
pulsante OK piccolo. Mai il bordo arancione spesso dei campi e dei pulsanti."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QWidget


def warning_box(text: str, on_ok) -> QFrame:
    """Il riquadro dell'avviso; `box.ok` è il pulsante OK (chiama `on_ok`), `box.text` la scritta."""
    box = QFrame()
    box.setObjectName("warnBox")
    box.setAccessibleName(text)
    row = QHBoxLayout(box)
    row.setContentsMargins(8, 6, 8, 6)
    row.setSpacing(10)
    mark = QLabel("!")
    mark.setObjectName("warnMark")
    mark.setFixedSize(20, 20)
    mark.setAlignment(Qt.AlignCenter)
    row.addWidget(mark, 0, Qt.AlignTop)
    label = box.text = QLabel(text)
    label.setObjectName("warnText")
    label.setWordWrap(True)
    row.addWidget(label, 1)
    box.ok = QPushButton(QCoreApplication.translate("notes", "OK"))
    box.ok.setObjectName("smallButton")
    box.ok.clicked.connect(on_ok)
    row.addWidget(box.ok, 0, Qt.AlignVCenter)
    return box


def restart_note(text: str, on_restart) -> QFrame:
    """L'avviso del cambio di lingua: stesso riquadro ambra di `warning_box`, con
    "Restart now" (chiama `on_restart`) e "Later" (chiude l'avviso: la scelta resta salvata)."""
    box = warning_box(text, lambda: box.hide())
    box.ok.setText(QCoreApplication.translate("notes", "Later"))
    box.restart = QPushButton(QCoreApplication.translate("notes", "Restart now"))
    box.restart.setObjectName("smallButton")
    box.restart.clicked.connect(on_restart)
    box.layout().insertWidget(box.layout().indexOf(box.ok), box.restart, 0, Qt.AlignVCenter)
    return box


def step_title(number: int, text: str) -> QWidget:
    """Un passo numerato (Esporta e Importa): numero nel cerchio arancione, titolo in
    Fraunces."""
    box = QWidget()
    row = QHBoxLayout(box)
    row.setContentsMargins(0, 14, 0, 4)
    row.setSpacing(12)
    circle = QLabel(str(number))
    circle.setObjectName("stepNumber")
    circle.setFixedSize(26, 26)
    circle.setAlignment(Qt.AlignCenter)
    title = QLabel(text)
    title.setObjectName("cardTitle")
    row.addWidget(circle)
    row.addWidget(title, 1)
    box.title = title
    return box
