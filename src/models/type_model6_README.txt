ERLIB 9-class phrase-type model (runtime data)
================================================

File: type_model6.npz

Classes (9):
  intro, outro, groove, build, drop, breakdown, break, verse, chorus

Architecture:
  56 audio features -> 256 hidden (ReLU) -> 9 class probabilities
  + Viterbi smoothing with the learned 9x9 transition matrix.
  Inference is numpy-only; no sklearn at runtime. See src/type_model.py.

Training (local research, 2026-12-05):
  - 64 reference-UI-labelled tracks / 1,363 ERLIB sections
  - labels are local UI section boxes, not external metadata
  - repeated GroupKFold-by-track:
      independent accuracy 64.61% (+/-0.92)
      HMM accuracy         65.10% (+/-0.54)
      macro F1 (HMM)       0.513
      tracks >50% (HMM)    50.3 / 64
      drop recall          67%
  - previous metadata-trained model on the same reference labels:
      48.6% accuracy, 190/211 drops predicted as build, drop recall 3.3%

Known limits:
  - Verse (0/32) and Chorus (~2%) are effectively unsupported.
  - UI box edges are approximate (+/-0.5 s).
  - About 1/5 of tracks score below 50% agreement.

Runtime:
  - type_model.py loads this file from src/models/ or _MEIPASS/models/.
  - If missing, callers fall back to the heuristic grammar (lower quality).

Licensing / distribution:
  - The weights are a separate data artifact trained from local UI-label
    research data; the MIT source contains only our own inference/feature code.
  - The user accepted distribution responsibility when this model was shipped.
  - If you redistribute the MIT project, either include this notice and accept
    that responsibility, or remove type_model6.npz and let the heuristic
    fallback handle phrase types.
