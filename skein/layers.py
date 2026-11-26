"""Single source of truth for Skein P0-P4 viewport layer names."""

from __future__ import annotations

LAYER_P0 = "P0"
LAYER_P1 = "P1"
LAYER_P2 = "P2"
LAYER_P3 = "P3"
LAYER_P4 = "P4"

LAYER_ORDER: tuple[str, ...] = (LAYER_P0, LAYER_P1, LAYER_P2, LAYER_P3, LAYER_P4)
FROZEN_LAYERS: tuple[str, ...] = (LAYER_P0, LAYER_P1, LAYER_P2, LAYER_P3)
MOVING_LAYER: str = LAYER_P4
