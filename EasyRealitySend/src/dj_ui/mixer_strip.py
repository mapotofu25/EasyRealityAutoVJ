# -*- coding: utf-8 -*-
"""混音条：横推、可听 deck、权重、tempo。只读。"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QProgressBar,
                               QVBoxLayout)


class MixerStrip(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("mixerStrip")
        self.setStyleSheet(
            "#mixerStrip{background:#0b1424;border:1px solid #233247;"
            "border-radius:10px;}")
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 7, 10, 7)
        root.setSpacing(4)

        top = QHBoxLayout()
        top.setSpacing(8)
        cap = QLabel("CROSSFADER")
        cap.setStyleSheet("color:#94a3b8;font-size:9px;")
        self.cross = QProgressBar()
        self.cross.setRange(0, 1000)
        self.cross.setTextVisible(False)
        self.cross.setFixedHeight(8)
        self.cross.setStyleSheet(
            "QProgressBar{background:#1e293b;border:0;border-radius:4px;}"
            "QProgressBar::chunk{background:#e2e8f0;border-radius:4px;}")
        self.cross_value = QLabel("—")
        self.cross_value.setFixedWidth(42)
        self.cross_value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.cross_value.setStyleSheet("color:#cbd5e1;font-size:9px;")
        top.addWidget(cap)
        top.addWidget(self.cross, 1)
        top.addWidget(self.cross_value)
        root.addLayout(top)

        bottom = QHBoxLayout()
        bottom.setSpacing(10)
        self.audible_label = QLabel("—")
        self.dominant_label = QLabel("—")
        self.weights_label = QLabel("—")
        self.tempo_label = QLabel("—")
        for text, lab in (("AUDIBLE", self.audible_label),
                          ("DOMINANT", self.dominant_label),
                          ("WEIGHTS", self.weights_label),
                          ("TEMPO", self.tempo_label)):
            cap = QLabel(text)
            cap.setStyleSheet("color:#64748b;font-size:8px;")
            lab.setStyleSheet("color:#e2e8f0;font-size:9px;")
            box = QVBoxLayout()
            box.setSpacing(0)
            box.addWidget(cap)
            box.addWidget(lab)
            bottom.addLayout(box)
        bottom.addStretch(1)
        root.addLayout(bottom)

    def update_state(self, state):
        state = state or {}
        mixer = state.get("mixer") or {}
        xf = mixer.get("crossfader")
        if xf is None:
            self.cross.setValue(0)
            self.cross_value.setText("—")
        else:
            self.cross.setValue(int(round(float(xf) * 1000)))
            self.cross_value.setText("%.2f" % float(xf))
        mix = state.get("mix") or {}
        audible = mix.get("audible") or []
        self.audible_label.setText(", ".join(str(x) for x in audible) or "—")
        dom = mix.get("dominant")
        self.dominant_label.setText(str(dom) if dom is not None else "—")
        weights = mix.get("weights") or {}
        if weights:
            parts = []
            for k in sorted(weights, key=lambda x: int(x)):
                parts.append("%s:%.0f%%" % (k, float(weights[k]) * 100.0))
            self.weights_label.setText(" · ".join(parts))
        else:
            self.weights_label.setText("—")
        tempo = mix.get("tempo") or {}
        if tempo.get("bpm") is not None:
            self.tempo_label.setText(
                "%.1f%s" % (float(tempo["bpm"]),
                           " sync" if tempo.get("synced") else ""))
        else:
            self.tempo_label.setText("—")
