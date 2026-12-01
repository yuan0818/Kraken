"""Shared iOS transport. No platform database or execution-engine dependency."""

from .client import AppiumDevice, IOSUnavailable

__all__ = ["AppiumDevice", "IOSUnavailable"]
