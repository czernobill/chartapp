"""Fehler, die über Schichtgrenzen hinweg verstanden werden."""


class ChartAppError(Exception):
    """Basis aller erwarteten Fehler der App."""


class SymbolNotFound(ChartAppError):
    def __init__(self, symbol: str) -> None:
        super().__init__(f"Symbol nicht gefunden: {symbol}")
        self.symbol = symbol


class ProviderError(ChartAppError):
    """Eine Datenquelle hat unerwartet geantwortet oder ist nicht erreichbar."""


class RateLimited(ProviderError):
    """Die Datenquelle drosselt; später erneut versuchen."""
