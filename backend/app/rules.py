"""Every number the OTOCO strategy depends on.

The example site gives the one-minute trigger window and the 51-cent target. It does not
give the other values, so those defaults are starting assumptions to test and adjust.
"""

from decimal import Decimal
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

Money = Annotated[Decimal, Field(max_digits=12, decimal_places=4)]


class Rules(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    starting_cash: Money = Field(Decimal("100000"), ge=1000)
    # Leg 1: buy when the price rises this far above the day's opening price.
    trigger_offset: Money = Field(Decimal("0.05"), gt=0)
    # Leg 2: sell at this profit per share.
    take_profit: Money = Field(Decimal("0.51"), gt=0)
    # Leg 3: after this many minutes, sell as soon as the entry price is available.
    breakeven_after_minutes: int = Field(5, ge=1, le=120)
    # Safety exits that the example site does not mention.
    max_loss: Money = Field(Decimal("0.50"), gt=0)
    # At most three hours, so every trade ends before a half-day close at 13:00.
    max_hold_minutes: int = Field(30, ge=2, le=180)
    # Portfolio limits.
    max_position_pct: Money = Field(Decimal("10"), gt=0, le=100)
    max_daily_loss_pct: Money = Field(Decimal("2"), gt=0, le=100)
    # How many of the best-scored symbols count as the AI's picks. Orders do not depend on it.
    ai_picks: int = Field(3, ge=1, le=20)
    # Estimated cost, per share, of every fill that is not a limit order.
    slippage: Money = Field(Decimal("0.02"), ge=0)

    @model_validator(mode="after")
    def check_exit_order(self) -> Self:
        if self.max_hold_minutes <= self.breakeven_after_minutes:
            raise ValueError("The longest hold must be longer than the wait for break-even")
        return self
