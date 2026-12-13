from __future__ import annotations

from .classifier import classify_page, label_for
from .signals import Signal, gather_signals

__all__ = ["Signal", "classify_page", "gather_signals", "label_for"]
