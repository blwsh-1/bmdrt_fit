# -*- coding: utf-8 -*-
"""Independent state-admittance modelling toolkit.

This package does NOT depend on panel/ or tools/.  It never registers models
into LS fit_engine and never changes LS fitting behaviour.

Public API:
    from models import MODEL_REGISTRY, L0OnlyE, L1Capacitive, L1Inductive, L2Coupled, LnUncoupled
    from fit import fit, fit_all
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

try:
    from .models import MODEL_REGISTRY
    from .fit import fit, fit_all
except ImportError:  # imported as a plain directory script
    from models import MODEL_REGISTRY
    from fit import fit, fit_all

__all__ = ['MODEL_REGISTRY', 'fit', 'fit_all']
