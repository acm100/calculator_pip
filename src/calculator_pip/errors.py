"""Errors raised when a trade idea cannot be sized or placed."""

from __future__ import annotations


class CalculatorError(Exception):
    """Base class for every error this package raises."""


class NotAnOpenSignalError(CalculatorError):
    """The parsed result is not an opening trade setup."""


class InvalidSignalError(CalculatorError):
    """The parsed result is an opening setup but cannot be traded as given."""


class StopLossRequiredError(CalculatorError):
    """The signal has no Stop Loss; ask the user for one and call again with it."""

    def __init__(self, signal_text: str | None = None) -> None:
        self.signal_text = signal_text
        self.question = "This signal has no Stop Loss. Which Stop Loss price should be used?"
        super().__init__(self.question)


class VolumeTooSmallError(CalculatorError):
    """Each Leg's Volume would be below the broker's minimum Volume."""


class NettingAccountError(CalculatorError):
    """A netting account cannot hold one Leg per Take Profit."""
